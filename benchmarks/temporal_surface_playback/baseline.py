"""Locate the costs of playing back a fixed-mesh temporal VTKHDF file.

Generate deterministic datasets and run every scenario in a fresh process::

    python benchmarks/temporal/hdf_bottlenecks.py --data-dir /scratch/hdf-bench \
        --sizes small medium large --repeats 3 --output results.json

The datasets are tetrahedral ``UnstructuredGrid`` meshes whose points and cells
are stored once, with a point scalar, a point vector and a cell scalar that
change on every step. They are written by ``vtkHDFWriter``, the class wrapped by
:class:`pyvista.HDFWriter`, because that wrapper has no temporal mode.

Scenarios
---------
``read``
    First read, consecutive frames, revisits, a repeated selection and random
    access, with VTK's reader cache on or off and all or one array enabled.
``raw``
    The same array slices read with h5py, a lower bound for HDF5 I/O and
    decoding without VTK or PyVista.
``display``
    Frame transitions in an off-screen plotter that replace the actor, copy
    attributes into a retained mesh, share the new attribute arrays with a
    retained mesh, or update a surface extracted once.

Caching
-------
The operating-system page cache is warmed before each worker by reading the
whole file, so every reported latency is an OS-warm latency. "Cold" means a
fresh process and reader (no VTK cache, no PyVista state), not a cold disk.
``--purge`` runs ``purge`` (macOS, needs root) before each worker for OS-cold
measurements instead. The VTK cache is ``vtkHDFReader``'s application-level
cache, controlled per scenario.

Memory
------
Peak RSS is the process high-water mark and includes Python, VTK, HDF5 and
graphics allocations. ``tracemalloc`` sees only Python and NumPy allocations,
not VTK or HDF5 buffers, so native allocations are measured from malloc's
in-use byte count (``malloc_zone_statistics`` on macOS, ``mallinfo2`` on
glibc). GPU memory is not measured.
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.util
import json
from pathlib import Path
import platform
import resource
import subprocess
import sys
import tempfile
import time
import tracemalloc
import warnings

import h5py
import numpy as np
import psutil
from typing_extensions import override

import pyvista as pv
from pyvista import _vtk

SIZES = {'small': 20, 'medium': 50, 'large': 100}
FRAMES = 12
DISPLAYED = 'temperature'
POINT_ARRAYS = ('temperature', 'velocity')
CELL_ARRAYS = ('pressure',)
CLIM = (-1.0, 1.0)
DISPLAY_MODES = ('replace', 'inplace_copy', 'inplace_shallow', 'surface_inplace')
MANIFEST_VERSION = 1


def times(frames: int) -> np.ndarray:
    """Return nonuniform times that survive vtkHDFWriter's float32 storage."""
    return ((np.arange(frames) / (frames - 1)) ** 2).astype(np.float32).astype(float)


def build_mesh(n: int) -> pv.UnstructuredGrid:
    """Return a unit-cube tetrahedral mesh with ``n`` points per axis."""
    grid = pv.ImageData(dimensions=(n, n, n), spacing=(1 / (n - 1),) * 3)
    return grid.cast_to_unstructured_grid().triangulate()


def attributes(points: np.ndarray, centers: np.ndarray, time: float) -> dict[str, np.ndarray]:
    """Evaluate the time-varying fields at points and cell centers."""
    x, y, z = points.T
    phase = 2 * np.pi * (x + time)
    vector = np.column_stack((-np.sin(2 * np.pi * (y + time)), np.cos(phase), z * time))
    cx, _, cz = centers.T
    return {
        'temperature': (np.sin(phase) * np.cos(2 * np.pi * y)).astype(np.float32),
        'velocity': vector.astype(np.float32),
        'pressure': (np.cos(2 * np.pi * (cx - time)) * cz).astype(np.float32),
    }


class _FixedMeshSource(_vtk.VTKPythonAlgorithmBase):
    """Temporal source that reuses one mesh object so the writer stores it once."""

    def __init__(self, mesh: pv.UnstructuredGrid, values: np.ndarray) -> None:
        super().__init__(nInputPorts=0, nOutputPorts=1, outputType='vtkUnstructuredGrid')
        self.mesh = mesh
        self.values = values
        self.centers = mesh.cell_centers().points

    @override
    def RequestInformation(self, _request, _inputs, outputs):
        """Publish the physical time values."""
        info = outputs.GetInformationObject(0)
        pipeline = _vtk.vtkStreamingDemandDrivenPipeline
        info.Set(pipeline.TIME_STEPS(), self.values, len(self.values))
        info.Set(pipeline.TIME_RANGE(), [self.values[0], self.values[-1]], 2)
        return 1

    @override
    def RequestData(self, _request, _inputs, outputs):
        """Attach the requested step's fields to a shallow copy of the mesh."""
        info = outputs.GetInformationObject(0)
        requested = info.Get(_vtk.vtkStreamingDemandDrivenPipeline.UPDATE_TIME_STEP())
        time = self.values[int(np.argmin(np.abs(self.values - requested)))]
        frame = self.mesh.copy(deep=False)
        fields = attributes(self.mesh.points, self.centers, time)
        for name in POINT_ARRAYS:
            frame.point_data[name] = fields[name]
        for name in CELL_ARRAYS:
            frame.cell_data[name] = fields[name]
        self.GetOutputData(outputs, 0).ShallowCopy(frame)
        return 1


def generate(path: Path, n: int, frames: int) -> dict:
    """Write a temporal VTKHDF file and return its manifest, reusing a matching file."""
    manifest_path = path.with_suffix('.json')
    expected = {'version': MANIFEST_VERSION, 'n': n, 'frames': frames}
    if path.exists() and manifest_path.exists():
        manifest = json.loads(manifest_path.read_text())
        if {key: manifest.get(key) for key in expected} == expected:
            return manifest
    if pv.vtk_version_info < (9, 4):
        msg = 'Generating datasets needs vtkHDFWriter from VTK 9.4 or newer.'
        raise RuntimeError(msg)
    mesh = build_mesh(n)
    source = _FixedMeshSource(mesh, times(frames))
    start = time.perf_counter()
    writer = _vtk.vtkHDFWriter()
    writer.SetFileName(str(path))
    writer.SetInputConnection(source.GetOutputPort())
    writer.SetWriteAllTimeSteps(True)
    with pv.VtkErrorCatcher(raise_errors=True):
        writer.Write()
    write_seconds = time.perf_counter() - start
    with h5py.File(path, 'r') as file:
        root = file['VTKHDF']
        if root['Points'].shape[0] != mesh.n_points or np.any(root['Steps/PointOffsets'][:]):
            msg = 'vtkHDFWriter stored the geometry more than once.'
            raise RuntimeError(msg)
        datasets = {}
        root.visititems(
            lambda name, obj: (
                datasets.update(
                    {name: {'shape': obj.shape, 'dtype': str(obj.dtype), 'chunks': obj.chunks}}
                )
                if isinstance(obj, h5py.Dataset)
                else None
            )
        )
        geometry = sum(
            root[name].nbytes for name in ['Points', 'Connectivity', 'Offsets', 'Types']
        )
        point = {name: root[f'PointData/{name}'].nbytes // frames for name in POINT_ARRAYS}
        cell = {name: root[f'CellData/{name}'].nbytes // frames for name in CELL_ARRAYS}
    manifest = {
        **expected,
        'n_points': mesh.n_points,
        'n_cells': mesh.n_cells,
        'file_bytes': path.stat().st_size,
        'geometry_bytes': int(geometry),
        'attribute_bytes_per_frame': int(sum(point.values()) + sum(cell.values())),
        'displayed_bytes_per_frame': int(point[DISPLAYED]),
        'datasets': datasets,
        'writer_vtk': str(pv.vtk_version_info),
        'write_seconds': write_seconds,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2))
    return manifest


class _MallocStatistics(ctypes.Structure):
    _fields_ = [
        ('blocks_in_use', ctypes.c_uint),
        ('size_in_use', ctypes.c_size_t),
        ('max_size_in_use', ctypes.c_size_t),
        ('size_allocated', ctypes.c_size_t),
    ]


class _MallInfo2(ctypes.Structure):
    _fields_ = [
        (name, ctypes.c_size_t)
        for name in [
            'arena',
            'ordblks',
            'smblks',
            'hblks',
            'hblkhd',
            'usmblks',
            'fsmblks',
            'uordblks',
            'fordblks',
            'keepcost',
        ]
    ]


_LIBC = ctypes.CDLL(ctypes.util.find_library('c'))


def native_in_use() -> int | None:
    """Return malloc's in-use bytes, which include VTK and HDF5 buffers."""
    if sys.platform == 'darwin':
        stats = _MallocStatistics()
        _LIBC.malloc_zone_statistics(None, ctypes.byref(stats))
        return int(stats.size_in_use)
    if hasattr(_LIBC, 'mallinfo2'):
        _LIBC.mallinfo2.restype = _MallInfo2
        info = _LIBC.mallinfo2()
        return int(info.uordblks + info.hblkhd)
    return None


def peak_rss_mib() -> float:
    """Return the process high-water resident set size in MiB."""
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (1024**2 if sys.platform == 'darwin' else 1024)


def warm_os_cache(path: Path) -> None:
    """Read the whole file so later reads hit the OS page cache."""
    with path.open('rb') as file:
        while file.read(64 * 1024**2):
            pass


def _ms(start: float) -> float:
    """Return milliseconds elapsed since ``start``."""
    return (time.perf_counter() - start) * 1000


def _orders(frames: int, seed: int) -> dict[str, list[int]]:
    """Return the access patterns shared by the read and raw workers."""
    rng = np.random.default_rng(seed)
    random = []
    while len(random) < 2 * frames:
        candidate = int(rng.integers(frames))
        # Selecting the frame already shown executes nothing, so never repeat one;
        # the revisit pattern ends on the last frame.
        if candidate != (random[-1] if random else frames - 1):
            random.append(candidate)
    return {
        'sequential': list(range(1, frames)),
        'revisit': list(range(frames)),
        'random': random,
    }


def _open_reader(path: Path, *, cache: str, selection: str) -> pv.HDFReader:
    """Open a reader with the requested VTK cache and array selection."""
    reader = pv.get_reader(path)
    if cache != 'default':
        with warnings.catch_warnings():
            # SetUseCache is deprecated in VTK 9.7, where the cache is on by default
            warnings.filterwarnings('ignore', category=DeprecationWarning)
            reader.reader.SetUseCache(cache == 'on')
    if selection == 'displayed':
        reader.disable_all_point_arrays()
        reader.disable_all_cell_arrays()
        reader.enable_point_array(DISPLAYED)
    return reader


def _cache_state(reader: pv.HDFReader) -> bool:
    """Return whether vtkHDFReader's cache is on."""
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore', category=DeprecationWarning)
        return bool(reader.reader.GetUseCache())


def _geometry_ids(mesh: pv.UnstructuredGrid) -> tuple[str, str]:
    """Identify the VTK arrays holding a mesh's points and connectivity."""
    return (
        mesh.GetPoints().GetData().GetAddressAsString(''),
        mesh.GetCells().GetConnectivityArray().GetAddressAsString(''),
    )


def _check(frame: pv.DataSet, reader: pv.HDFReader, *, index: int, sample: np.ndarray) -> None:
    """Verify sampled displayed values against the generating formula."""
    expected = attributes(frame.points[sample], np.zeros((1, 3)), reader.time_values[index])
    if not np.allclose(frame.point_data[DISPLAYED][sample], expected[DISPLAYED], atol=1e-6):
        msg = f'Frame {index} does not contain time step {index}.'
        raise AssertionError(msg)


def _timed_read(reader: pv.HDFReader, index: int) -> tuple[pv.UnstructuredGrid, dict]:
    """Select and read one frame, timing selection, VTK update and wrapping."""
    start = time.perf_counter()
    reader.set_active_time_point(index)
    select_ms = _ms(start)
    start = time.perf_counter()
    reader.reader.Update()
    update_ms = _ms(start)
    start = time.perf_counter()
    frame = reader.read()
    wrap_ms = _ms(start)
    return frame, {
        'index': index,
        'select_ms': select_ms,
        'update_ms': update_ms,
        'wrap_ms': wrap_ms,
        'total_ms': select_ms + update_ms + wrap_ms,
    }


def read_worker(path: Path, *, cache: str, selection: str, seed: int) -> dict:
    """Measure frame reads for every access pattern, then a memory pass."""
    process = psutil.Process()
    start = time.perf_counter()
    reader = _open_reader(path, cache=cache, selection=selection)
    open_ms = _ms(start)
    frames = reader.number_time_points
    frame, first = _timed_read(reader, 0)
    first['open_ms'] = open_ms
    sample = np.linspace(0, frame.n_points - 1, 64, dtype=int)
    _check(frame, reader, index=0, sample=sample)
    results: dict = {'first': first}
    geometry_reads = 1
    for name, order in _orders(frames, seed).items():
        rows = []
        for index in order:
            previous = frame
            frame, row = _timed_read(reader, index)
            row['geometry_reused'] = _geometry_ids(frame) == _geometry_ids(previous)
            geometry_reads += not row['geometry_reused']
            _check(frame, reader, index=index, sample=sample)
            rows.append(row)
        results[name] = rows
    repeat = []
    for _ in range(5):
        frame, row = _timed_read(reader, reader.reader.GetStep())
        repeat.append(row)
    results['repeat'] = repeat

    memory = []
    tracemalloc.start()
    for index in range(frames):
        previous = frame
        before_native = native_in_use()
        tracemalloc.reset_peak()
        before_python = tracemalloc.get_traced_memory()[0]
        reader.set_active_time_point(index)
        frame = reader.read()
        after_native = native_in_use()
        peak_python = tracemalloc.get_traced_memory()[1] - before_python
        memory.append(
            {
                'index': index,
                'native_delta_bytes': None
                if before_native is None
                else after_native - before_native,
                'python_peak_bytes': peak_python,
                'rss_mib': process.memory_info().rss / 1024**2,
                'geometry_reused': _geometry_ids(frame) == _geometry_ids(previous),
            }
        )
        del previous
    tracemalloc.stop()
    results['memory'] = memory
    results['geometry_reads'] = geometry_reads
    results['vtk_cache'] = _cache_state(reader)
    results['peak_rss_mib'] = peak_rss_mib()
    return results


def raw_worker(path: Path, *, selection: str, seed: int) -> dict:
    """Read the same slices with h5py to bound HDF5 I/O and decoding cost."""
    with h5py.File(path, 'r') as file:
        root = file['VTKHDF']
        frames = int(root['Steps'].attrs['NSteps'])
        n_points = int(root['NumberOfPoints'][0])
        n_cells = int(root['NumberOfCells'][0])
        names = [(f'PointData/{DISPLAYED}', n_points)]
        if selection == 'all':
            names = [(f'PointData/{name}', n_points) for name in POINT_ARRAYS]
            names += [(f'CellData/{name}', n_cells) for name in CELL_ARRAYS]
        geometry = []
        for _ in range(3):
            start = time.perf_counter()
            for name in ['Points', 'Connectivity', 'Offsets', 'Types']:
                root[name][:]
            geometry.append(_ms(start))
        results: dict = {'geometry_ms': geometry}
        for order_name, order in _orders(frames, seed).items():
            rows = []
            for index in order:
                start = time.perf_counter()
                for name, size in names:
                    root[name][index * size : (index + 1) * size]
                rows.append({'index': index, 'attributes_ms': _ms(start)})
            results[order_name] = rows
    results['peak_rss_mib'] = peak_rss_mib()
    return results


def _render(pl: pv.Plotter) -> float:
    """Render and wait for the GPU, returning milliseconds."""
    start = time.perf_counter()
    pl.render()
    # Reading back one depth value waits for queued GPU work to finish.
    pl.render_window.GetZbufferDataAtPoint(0, 0)
    return _ms(start)


class _Display:
    """One way of showing successive frames in a plotter."""

    def __init__(self, pl: pv.Plotter, mode: str, first: pv.UnstructuredGrid) -> None:
        self.pl = pl
        self.mode = mode
        kwargs = {'scalars': DISPLAYED, 'clim': CLIM, 'show_scalar_bar': False}
        self.kwargs = kwargs
        if mode == 'replace':
            self.mesh = first
        elif mode in ('inplace_copy', 'inplace_shallow'):
            self.mesh = first.copy()
        else:
            self.mesh = first.extract_surface(algorithm='geometry')
            self.point_ids = self.mesh.point_data.pop('vtkOriginalPointIds')
            self.cell_ids = self.mesh.cell_data.pop('vtkOriginalCellIds')
        self.actor = pl.add_mesh(self.mesh, name='frame', **kwargs)

    def update(self, frame: pv.UnstructuredGrid) -> None:
        """Show ``frame``."""
        if self.mode == 'replace':
            self.actor = self.pl.add_mesh(frame, name='frame', render=False, **self.kwargs)
            self.mesh = frame
        elif self.mode == 'inplace_shallow':
            self.mesh.copy_attributes(frame)
        elif self.mode == 'inplace_copy':
            for name in self.mesh.point_data:
                self.mesh.point_data[name][:] = frame.point_data[name]
            for name in self.mesh.cell_data:
                self.mesh.cell_data[name][:] = frame.cell_data[name]
        else:
            for name in self.mesh.point_data:
                self.mesh.point_data[name][:] = frame.point_data[name][self.point_ids]
            for name in self.mesh.cell_data:
                self.mesh.cell_data[name][:] = frame.cell_data[name][self.cell_ids]

    def shown(self) -> pv.DataSet:
        """Return the dataset the actor is drawing."""
        return self.actor.mapper.dataset


def display_worker(path: Path, *, mode: str, seed: int, screenshot: Path | None) -> dict:
    """Measure frame transitions in an off-screen plotter."""
    pv.OFF_SCREEN = True
    start = time.perf_counter()
    reader = pv.get_reader(path)
    reader.set_active_time_point(0)
    first = reader.read()
    pl = pv.Plotter(window_size=(800, 600))
    display = _Display(pl, mode, first)
    pl.show(auto_close=False, interactive=False)
    _render(pl)
    first_frame_ms = _ms(start)
    frames = reader.number_time_points
    static = [_render(pl) for _ in range(5)]
    filters: dict[str, list[float]] = {'geometry': [], 'dataset_surface': []}
    for algorithm, values in filters.items():
        for _ in range(3):
            start = time.perf_counter()
            first.extract_surface(pass_pointid=False, pass_cellid=False, algorithm=algorithm)
            values.append(_ms(start))
    orders = _orders(frames, seed)
    results: dict = {
        'first_frame_ms': first_frame_ms,
        'static_render_ms': static,
        # vtkDataSetMapper reruns vtkGeometryFilter whenever its input changes
        'geometry_filter_ms': filters['geometry'],
        'dataset_surface_filter_ms': filters['dataset_surface'],
        'gpu': pv.GPUInfo().renderer,
        'vtk_cache': _cache_state(reader),
    }
    sample = np.linspace(0, display.shown().n_points - 1, 64, dtype=int)
    for name in ['sequential', 'random']:
        rows = []
        for index in orders[name]:
            start = time.perf_counter()
            reader.set_active_time_point(index)
            select_ms = _ms(start)
            start = time.perf_counter()
            frame = reader.read()
            read_ms = _ms(start)
            start = time.perf_counter()
            display.update(frame)
            update_ms = _ms(start)
            render_ms = _render(pl)
            _check(display.shown(), reader, index=index, sample=sample)
            rows.append(
                {
                    'index': index,
                    'select_ms': select_ms,
                    'read_ms': read_ms,
                    'update_ms': update_ms,
                    'render_ms': render_ms,
                    'total_ms': select_ms + read_ms + update_ms + render_ms,
                }
            )
        results[name] = rows
    if screenshot is not None:
        reader.set_active_time_point(frames // 2)
        display.update(reader.read())
        np.save(screenshot, pl.screenshot(return_img=True))
    pl.close()
    results['peak_rss_mib'] = peak_rss_mib()
    return results


def _run_worker(config: dict, *, purge: bool) -> dict:
    """Run one scenario in a fresh interpreter and return its JSON result."""
    path = Path(config['path'])
    if purge:
        subprocess.run(['/usr/sbin/purge'], check=True)
    else:
        warm_os_cache(path)
    command = [sys.executable, __file__, '--worker', json.dumps(config)]
    result = subprocess.run(command, check=True, stdout=subprocess.PIPE, text=True)
    return {**config, 'os_cache': 'purged' if purge else 'warm', **json.loads(result.stdout)}


def environment() -> dict:
    """Describe the interpreter, libraries and machine."""
    return {
        'python': platform.python_version(),
        'platform': platform.platform(),
        'machine': platform.machine(),
        'cpu_count': psutil.cpu_count(),
        'memory_gib': psutil.virtual_memory().total / 1024**3,
        'pyvista': pv.__version__,
        'pyvista_file': pv.__file__,
        'vtk': str(pv.vtk_version_info),
        'numpy': np.__version__,
        'h5py': h5py.__version__,
        'hdf5': h5py.version.hdf5_version,
    }


def _median(values) -> float | None:
    """Return the median, or None for no values."""
    values = [value for value in values if value is not None]
    return float(np.median(values)) if values else None


def _p95(values) -> float | None:
    """Return the 95th percentile, or None for no values."""
    values = [value for value in values if value is not None]
    return float(np.percentile(values, 95)) if values else None


def summarize(runs: list[dict]) -> str:
    """Return Markdown tables pooled over repeats."""
    lines = []
    reads = [run for run in runs if run['scenario'] == 'read']
    keys = sorted({(run['size'], run['cache'], run['selection']) for run in reads})
    lines += [
        (
            '| Size | VTK cache | Arrays | Open | First read | Sequential | Revisit | Random '
            '| Repeat | Update / wrap (seq) | Geometry reads | New native MiB/frame '
            '| Python peak KiB/frame | Peak RSS MiB |'
        ),
        '|' + ' --- |' * 3 + ' ---: |' * 11,
    ]
    for size, cache, selection in keys:
        group = [
            run
            for run in reads
            if (run['size'], run['cache'], run['selection']) == (size, cache, selection)
        ]

        def pooled(pattern, field, group=group):
            return [row[field] for run in group for row in run[pattern]]

        def cell(pattern, group=group, pooled=pooled):
            if pattern == 'first':
                return f'{_median(run["first"]["total_ms"] for run in group):.2f}'
            values = pooled(pattern, 'total_ms')
            return f'{_median(values):.2f} / {_p95(values):.2f}'

        memory = [row for run in group for row in run['memory'][1:]]
        native = _median(row['native_delta_bytes'] for row in memory)
        lines.append(
            f'| {size} | {cache} ({"on" if group[0]["vtk_cache"] else "off"}) | {selection} '
            f'| {_median(run["first"]["open_ms"] for run in group):.2f} | {cell("first")} '
            f'| {cell("sequential")} | {cell("revisit")} | {cell("random")} '
            f'| {_median(pooled("repeat", "total_ms")):.3f} '
            f'| {_median(pooled("sequential", "update_ms")):.2f} / '
            f'{_median(pooled("sequential", "wrap_ms")):.2f} '
            f'| {_median(run["geometry_reads"] for run in group):.0f} '
            f'| {"n/a" if native is None else f"{native / 1024**2:.2f}"} '
            f'| {_median(row["python_peak_bytes"] for row in memory) / 1024:.1f} '
            f'| {max(run["peak_rss_mib"] for run in group):.0f} |'
        )
    raws = [run for run in runs if run['scenario'] == 'raw']
    if raws:
        lines += [
            '',
            '| Size | Arrays | h5py geometry read | h5py attribute read (seq) | (random) |',
            '| --- | --- | ---: | ---: | ---: |',
        ]
        for size, selection in sorted({(run['size'], run['selection']) for run in raws}):
            group = [run for run in raws if (run['size'], run['selection']) == (size, selection)]
            seq = [row['attributes_ms'] for run in group for row in run['sequential']]
            rnd = [row['attributes_ms'] for run in group for row in run['random']]
            geo = [value for run in group for value in run['geometry_ms']]
            lines.append(
                f'| {size} | {selection} | {_median(geo):.2f} | {_median(seq):.2f} '
                f'| {_median(rnd):.2f} |'
            )
    displays = [run for run in runs if run['scenario'] == 'display']
    if displays:
        lines += [
            '',
            (
                '| Size | Mode | Order | Select | Read | Update | Render | Total (median / p95) '
                '| Static render | Geometry filter | First frame | Peak RSS MiB |'
            ),
            '| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |',
        ]
        for size in SIZES:
            for mode in DISPLAY_MODES:
                group = [run for run in displays if (run['size'], run['mode']) == (size, mode)]
                if not group:
                    continue
                for order in ['sequential', 'random']:
                    rows = [row for run in group for row in run[order]]
                    phase = {
                        field: _median(row[field] for row in rows)
                        for field in ['select_ms', 'read_ms', 'update_ms', 'render_ms']
                    }
                    totals = [row['total_ms'] for row in rows]
                    static = _median(v for run in group for v in run['static_render_ms'])
                    surface = _median(v for run in group for v in run['geometry_filter_ms'])
                    lines.append(
                        f'| {size} | {mode} | {order} | {phase["select_ms"]:.3f} '
                        f'| {phase["read_ms"]:.2f} | {phase["update_ms"]:.2f} '
                        f'| {phase["render_ms"]:.2f} '
                        f'| {_median(totals):.2f} / {_p95(totals):.2f} | {static:.2f} '
                        f'| {surface:.2f} '
                        f'| {_median(run["first_frame_ms"] for run in group):.0f} '
                        f'| {max(run["peak_rss_mib"] for run in group):.0f} |'
                    )
    return '\n'.join(lines) + '\n'


def compare_screenshots(directory: Path, sizes: list[str]) -> dict:
    """Compare each display mode's final image with actor replacement."""
    comparison = {}
    for size in sizes:
        reference = directory / f'{size}-replace.npy'
        if not reference.exists():
            continue
        expected = np.load(reference).astype(int)
        for mode in DISPLAY_MODES[1:]:
            candidate = directory / f'{size}-{mode}.npy'
            if candidate.exists():
                difference = np.abs(np.load(candidate).astype(int) - expected)
                comparison[f'{size}/{mode}'] = {
                    'max_abs_difference': int(difference.max()),
                    'differing_pixel_fraction': float(np.any(difference, axis=-1).mean()),
                }
    return comparison


def main() -> None:
    """Generate datasets and run each scenario in its own process."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument('--data-dir', type=Path, default=Path(tempfile.gettempdir()))
    parser.add_argument('--sizes', nargs='+', choices=list(SIZES), default=list(SIZES))
    parser.add_argument('--frames', type=int, default=FRAMES)
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument(
        '--scenarios',
        nargs='+',
        choices=['read', 'raw', 'display'],
        default=['read', 'raw', 'display'],
    )
    parser.add_argument(
        '--caches', nargs='+', choices=['default', 'on', 'off'], default=['on', 'off']
    )
    parser.add_argument('--modes', nargs='+', choices=DISPLAY_MODES, default=list(DISPLAY_MODES))
    parser.add_argument('--purge', action='store_true', help='run purge before each worker')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--summarize', type=Path, help='print the tables of a saved result file')
    parser.add_argument('--worker', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        config = json.loads(args.worker)
        path = Path(config['path'])
        if config['scenario'] == 'read':
            result = read_worker(
                path, cache=config['cache'], selection=config['selection'], seed=config['seed']
            )
        elif config['scenario'] == 'raw':
            result = raw_worker(path, selection=config['selection'], seed=config['seed'])
        else:
            screenshot = config.get('screenshot')
            result = display_worker(
                path,
                mode=config['mode'],
                seed=config['seed'],
                screenshot=None if screenshot is None else Path(screenshot),
            )
        sys.stdout.write(json.dumps(result))
        return
    if args.summarize:
        sys.stdout.write(summarize(json.loads(args.summarize.read_text())['runs']))
        return
    if args.frames < 3:
        parser.error('Use at least three frames.')
    args.data_dir.mkdir(parents=True, exist_ok=True)
    manifests = {}
    configs = []
    with tempfile.TemporaryDirectory() as images:
        for size in args.sizes:
            path = args.data_dir / f'fixed-mesh-{size}-{args.frames}.vtkhdf'
            manifests[size] = generate(path, SIZES[size], args.frames)
            for repeat in range(args.repeats):
                common = {'path': str(path), 'size': size, 'repeat': repeat, 'seed': repeat}
                if 'read' in args.scenarios:
                    configs += [
                        {**common, 'scenario': 'read', 'cache': cache, 'selection': selection}
                        for cache in args.caches
                        for selection in ['all', 'displayed']
                    ]
                if 'raw' in args.scenarios:
                    configs += [
                        {**common, 'scenario': 'raw', 'selection': selection}
                        for selection in ['all', 'displayed']
                    ]
                if 'display' in args.scenarios:
                    configs += [
                        {
                            **common,
                            'scenario': 'display',
                            'mode': mode,
                            'screenshot': str(Path(images) / f'{size}-{mode}.npy')
                            if repeat == 0
                            else None,
                        }
                        for mode in args.modes
                    ]
        runs = []
        for number, config in enumerate(configs, 1):
            label = {k: v for k, v in config.items() if k not in ('path', 'screenshot')}
            sys.stderr.write(f'[{number}/{len(configs)}] {label}\n')
            runs.append(_run_worker(config, purge=args.purge))
        screenshots = compare_screenshots(Path(images), args.sizes)
    report = {
        'environment': environment(),
        'datasets': manifests,
        'screenshots_vs_replace': screenshots,
        'runs': runs,
    }
    if args.output:
        args.output.write_text(json.dumps(report, indent=1) + '\n')
    sys.stdout.write(summarize(runs))
    sys.stdout.write(json.dumps(screenshots, indent=2) + '\n')


if __name__ == '__main__':
    main()
