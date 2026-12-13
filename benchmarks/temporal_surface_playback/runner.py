"""Measure selected-array temporal playback in isolated, OS-warm processes."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import sys
import time

import baseline as b
import numpy as np
import psutil
import pyvista as pv


def rss():
    """Return current process RSS in MiB."""
    return psutil.Process().memory_info().rss / 1024**2


def worker(config):
    """Measure startup and frame phases, then validate sampled screenshots."""
    pv.OFF_SCREEN = True
    pv.set_plot_theme('document_build')
    startup = {'rss_import_mib': rss()}
    start = time.perf_counter()
    reader = b._open_reader(Path(config['path']), cache='default', selection=config['selection'])
    startup['open_ms'] = b._ms(start)
    stamp = time.perf_counter()
    reader.set_active_time_point(0)
    first = reader.read()
    startup['first_read_ms'] = b._ms(stamp)
    startup['rss_after_first_read_mib'] = rss()
    stamp = time.perf_counter()
    mesh = first
    if config['mode'] == 'inplace_copy':
        mesh = first.copy()
    elif config['mode'] == 'surface_inplace':
        mesh = first.extract_surface(algorithm='geometry')
    startup['mesh_preparation_ms'] = b._ms(stamp)
    ids = mesh.point_data.pop('vtkOriginalPointIds', None)
    cell_ids = mesh.cell_data.pop('vtkOriginalCellIds', None)
    stamp = time.perf_counter()
    pl = pv.Plotter(window_size=(800, 600))
    startup['plotter_ms'] = b._ms(stamp)
    kwargs = dict(name='frame', scalars=b.DISPLAYED, clim=b.CLIM, cmap='viridis', show_scalar_bar=False)
    stamp = time.perf_counter()
    actor = pl.add_mesh(mesh, **kwargs)
    pl.view_isometric()
    startup['actor_ms'] = b._ms(stamp)
    startup['rss_after_actor_mib'] = rss()
    stamp = time.perf_counter()
    pl.show(auto_close=False, interactive=False)
    pl.render_window.GetZbufferDataAtPoint(0, 0)
    startup['first_render_ms'] = b._ms(stamp)
    startup['total_to_first_frame_ms'] = b._ms(start)
    startup['rss_after_first_frame_mib'] = rss()
    static = [b._render(pl) for _ in range(5)]
    point_names = first.point_data.keys()
    cell_names = first.cell_data.keys()
    assert (point_names, cell_names) == (['temperature'], []) if config['selection'] == 'displayed' else (point_names, cell_names) == (['temperature', 'velocity'], ['pressure'])

    def update(frame):
        nonlocal actor, mesh
        if config['mode'] == 'replace':
            actor = pl.add_mesh(frame, render=False, **kwargs)
            mesh = frame
        else:
            for name in point_names:
                mesh.point_data[name][:] = frame.point_data[name][ids] if ids is not None else frame.point_data[name]
            for name in cell_names:
                mesh.cell_data[name][:] = frame.cell_data[name][cell_ids] if cell_ids is not None else frame.cell_data[name]

    orders = b._orders(reader.number_time_points, config['repeat'])
    rows = {}
    sample = np.linspace(0, mesh.n_points - 1, 64, dtype=int)
    for order_name in ('sequential', 'revisit', 'random'):
        rows[order_name] = []
        for index in orders[order_name]:
            same_time = reader.active_time_value == reader.time_values[index]
            total_start = time.perf_counter()
            stamp = time.perf_counter()
            reader.set_active_time_point(index)
            select_ms = b._ms(stamp)
            stamp = time.perf_counter()
            frame = reader.read()
            read_ms = b._ms(stamp)
            stamp = time.perf_counter()
            update(frame)
            update_ms = b._ms(stamp)
            render_ms = b._render(pl)
            total_ms = b._ms(total_start)
            b._check(mesh, reader, index=index, sample=sample)
            rows[order_name].append(dict(index=index, same_time=same_time, select_ms=select_ms,
                                        read_ms=read_ms, update_ms=update_ms, render_ms=render_ms,
                                        total_ms=total_ms))
    memory = dict(peak_rss_mib=b.peak_rss_mib(), rss_after_playback_mib=rss(), native_bytes=b.native_in_use())
    checks = {}
    if config['repeat'] == 0:
        for position, index in enumerate((0, reader.number_time_points // 2, reader.number_time_points - 1, 0)):
            reader.set_active_time_point(index)
            update(reader.read())
            b._render(pl)
            image = pl.screenshot(return_img=True)
            checks[f'{position}:{index}'] = hashlib.sha256(image.tobytes()).hexdigest()
            if config['size'] == 'large' and config['selection'] == 'displayed':
                pl.screenshot(Path(config['output_dir']) / f"{config['mode']}-frame-{position}-{index}.png")
    result = dict(config=config, startup=startup, rows=rows, memory=memory,
                  screenshot_sha256=checks, static_render_ms=static, vtk_cache=b._cache_state(reader),
                  surface_points=mesh.n_points, surface_cells=mesh.n_cells,
                  gpu=pv.GPUInfo().renderer, environment=b.environment())
    pl.close()
    return result


def main():
    """Generate shared datasets and run randomized configurations serially."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir', type=Path)
    parser.add_argument('--output-dir', type=Path)
    parser.add_argument('--sizes', nargs='+', default=['small', 'medium', 'large'])
    parser.add_argument('--selections', nargs='+', default=['displayed', 'all'])
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--frames', type=int, default=12)
    parser.add_argument('--worker')
    args = parser.parse_args()
    if args.worker:
        with pv.VtkErrorCatcher(raise_errors=True):
            result = worker(json.loads(args.worker))
        print(json.dumps(result))
        return
    args.data_dir.mkdir(parents=True, exist_ok=True)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    report = {'environment': b.environment(), 'datasets': {}, 'runs': [], 'method': {
        'os_cache': 'warm: full file read immediately before every fresh worker process',
        'vtk_cache': 'default', 'window': [800, 600], 'frames': args.frames,
        'warmup': 'first render followed by five static renders',
        'render_sync': 'render plus depth-value readback; screenshot validation outside timing',
        'memory': 'RSS includes interpreter/VTK/HDF5/graphics; peak recorded before screenshot validation',
        'cold_disk': False, 'gpu_memory_separately_measured': False}}
    source_root = Path(pv.__file__).resolve().parent.parent
    report['source_revision'] = subprocess.check_output(['git', '-C', str(source_root), 'rev-parse', 'HEAD'], text=True).strip()
    report['source_sha256'] = {str(p.relative_to(source_root)): hashlib.sha256(p.read_bytes()).hexdigest()
                               for p in [source_root / 'pyvista/core/utilities/reader.py', source_root / 'pyvista/core/filters/data_set.py']}
    report['runner_sha256'] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                               for p in [Path(__file__), Path(b.__file__)]}
    try:
        report['cpu'] = subprocess.check_output(['sysctl', '-n', 'machdep.cpu.brand_string'], text=True).strip()
    except (FileNotFoundError, subprocess.CalledProcessError):
        report['cpu'] = platform.processor()
    configs = []
    for size in args.sizes:
        path = args.data_dir / f'fixed-mesh-{size}-{args.frames}.vtkhdf'
        report['datasets'][size] = b.generate(path, b.SIZES[size], args.frames)
        with path.open('rb') as stream:
            report['datasets'][size]['sha256'] = hashlib.file_digest(stream, 'sha256').hexdigest()
        for repeat in range(args.repeats):
            for selection in args.selections:
                for mode in ('replace', 'inplace_copy', 'surface_inplace'):
                    configs.append(dict(path=str(path), size=size, repeat=repeat, selection=selection,
                                        mode=mode, output_dir=str(args.output_dir)))
    np.random.default_rng(20261212).shuffle(configs)
    for number, config in enumerate(configs, 1):
        print(f'[{number}/{len(configs)}] {config["size"]} {config["selection"]} {config["mode"]} repeat{config["repeat"]}', flush=True)
        b.warm_os_cache(Path(config['path']))
        output = subprocess.check_output([sys.executable, __file__, '--worker', json.dumps(config)], text=True)
        report['runs'].append(json.loads(output))
        (args.output_dir / 'results.json').write_text(json.dumps(report, indent=2) + '\n')
    for size in args.sizes:
        for selection in args.selections:
            runs = [r for r in report['runs'] if r['config']['size'] == size and r['config']['selection'] == selection and r['config']['repeat'] == 0]
            reference = next(r for r in runs if r['config']['mode'] == 'replace')['screenshot_sha256']
            assert all(r['screenshot_sha256'] == reference for r in runs), (size, selection, 'screenshot mismatch')
    report['screenshot_validation'] = 'pixel-identical for every tested size/selection/mode at first/middle/last/revisited frame'
    (args.output_dir / 'results.json').write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
