"""Summarize all measured phases without mixing render-only and full-frame times."""
from pathlib import Path
import hashlib
import json

import numpy as np


ROOT = Path(__file__).resolve().parent
report = json.loads((ROOT / 'benchmark/results.json').read_text())
runs = report['runs']
assert len(runs) == 54, f'Incomplete batch: {len(runs)}/54'
assert report['screenshot_validation'].startswith('pixel-identical')
assert all(r['vtk_cache'] for r in runs)
assert len({r['environment']['vtk'] for r in runs}) == 1
for name, expected in report['runner_sha256'].items():
    assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == expected


def selected(size, selection, mode):
    """Return all three independent workers for one configuration."""
    found = [r for r in runs if (r['config']['size'], r['config']['selection'], r['config']['mode']) == (size, selection, mode)]
    assert len(found) == 3
    return found


def stats(size, selection, mode, order='sequential'):
    """Pool frame observations, reporting median and p95 for the named order."""
    rows = [row for r in selected(size, selection, mode) for row in r['rows'][order]]
    assert not any(r['same_time'] for r in rows)
    values = {k: float(np.median([r[k] for r in rows])) for k in ['select_ms','read_ms','update_ms','render_ms','total_ms']}
    values['p95_ms'] = float(np.percentile([r['total_ms'] for r in rows],95))
    values['samples'] = len(rows)
    return values


def startup(size, selection, mode, key):
    """Summarize one startup phase across the three fresh processes."""
    return float(np.median([r['startup'][key] for r in selected(size, selection, mode)]))


def memory(size, selection, mode):
    """Return median/max process peaks and median settled RSS."""
    group = selected(size, selection, mode)
    peaks = [r['memory']['peak_rss_mib'] for r in group]
    return dict(peak_median_mib=float(np.median(peaks)),peak_max_mib=max(peaks),
                after_playback_mib=float(np.median([r['memory']['rss_after_playback_mib'] for r in group])))


for size in report['datasets']:
    images = [r['screenshot_sha256'] for r in runs if r['config']['size']==size and r['config']['repeat']==0]
    assert all(images[0] == img for img in images), 'Selected/all-array screenshots differ'

summary = {'environment':report['environment'],'cpu':report['cpu'], 'selected_sequential':{},
           'validation':{'numeric_frames':sum(sum(len(rows) for rows in r['rows'].values()) for r in runs),
                         'screenshot_frames':sum(len(r['screenshot_sha256']) for r in runs),
                         'pixel_identical_across_modes_and_array_selections':True}}
lines = ['# Fixed-mesh playback benchmark — 2026-12-12','',
         'All 54 configurations completed: 3 sizes × 2 array selections × 3 display methods × 3 fresh-process repeats. '
         'Configuration order was randomized; workers ran serially after documentation/tests and the Linux VM had stopped. '
         'Ordinary background desktop activity was not controlled.','',
         f"Machine: {report['cpu']}, {report['environment']['memory_gib']:.1f} GiB RAM. "
         f"OS: {report['environment']['platform']}. Python {report['environment']['python']}; "
         f"VTK {report['environment']['vtk']}; PyVista {report['environment']['pyvista']}; "
         f"NumPy {report['environment']['numpy']}; h5py {report['environment']['h5py']}; HDF5 {report['environment']['hdf5']}.",
         f"Renderer: {runs[0]['gpu']}. Source revision: `{report['source_revision']}` (all PyVista sources match upstream/main).",'',
         '## Measurement scope','',
         '- The entire uncompressed file was read before each worker: OS-warm cache, fresh reader/process, default VTK geometry cache enabled. No cold-disk claim.',
         '- Window: 800 × 600 off screen. Temperature is the displayed point scalar. `displayed` reads temperature only; `all` also reads point velocity and cell pressure.',
         '- Each frame records selection, read, attribute/actor update, GPU-synchronized render, and the measured wall total. Numerical validation runs outside those timers.',
         '- Render time includes a depth-value readback to wait for GPU work. File reading is included in total time, not render time.',
         '- Startup runs from reader construction through the first completed draw, excluding imports. It includes small RSS-query overhead. Surface preparation is one-time extraction; full-grid in-place preparation is its deep copy.',
         '- RSS includes Python, VTK, HDF5 and graphics allocations. Peaks are recorded before screenshot validation. GPU memory is not separately measured.',
         '- Frame statistics pool the 3 runs: 33 consecutive, 36 revisit and 72 randomized observations per configuration. p95 uses NumPy’s linear percentile. Startup and RSS columns report medians over 3 processes; peak maximum is also supplied.','',
         '## Dataset sizes','',
         '| Size | Points | Tetrahedra | File MiB | Geometry MiB | All fields MiB/frame | Temperature MiB/frame |',
         '|---|---:|---:|---:|---:|---:|---:|']
for size,d in report['datasets'].items():
    lines.append(f"| {size} | {d['n_points']:,} | {d['n_cells']:,} | {d['file_bytes']/1024**2:.2f} | {d['geometry_bytes']/1024**2:.2f} | {d['attribute_bytes_per_frame']/1024**2:.2f} | {d['displayed_bytes_per_frame']/1024**2:.2f} |")
lines += ['', 'Twelve physical time values per file. The writer’s output was checked for exactly one copy of the points and zero geometry offsets at every step; manifests and file hashes are in `benchmark/results.json`.','',
          '## Selected-field headline comparison','',
          '| Size | Full-grid in-place median / p95 ms | Surface reuse median / p95 ms | Full-frame speedup | Render-only speedup | Peak RSS full / surface MiB |',
          '|---|---:|---:|---:|---:|---:|']
for size in report['datasets']:
    a=stats(size,'displayed','inplace_copy'); b=stats(size,'displayed','surface_inplace')
    ma=memory(size,'displayed','inplace_copy'); mb=memory(size,'displayed','surface_inplace')
    summary['selected_sequential'][size]={'full_grid':a,'surface':b,'full_grid_memory':ma,'surface_memory':mb,
                                          'total_speedup':a['total_ms']/b['total_ms'], 'render_speedup':a['render_ms']/b['render_ms']}
    lines.append(f"| {size} | {a['total_ms']:.3f} / {a['p95_ms']:.3f} | {b['total_ms']:.3f} / {b['p95_ms']:.3f} | {a['total_ms']/b['total_ms']:.1f}× | {a['render_ms']/b['render_ms']:.1f}× | {ma['peak_median_mib']:.1f} / {mb['peak_median_mib']:.1f} |")
lines += ['', '![Full-frame, startup and process memory comparisons](comparison.png)', '', '## All frame phases','',
          '| Size | Arrays | Method | Order | Select ms | Read ms | Update ms | Render ms | Total median / p95 ms |',
          '|---|---|---|---|---:|---:|---:|---:|---:|']
for size in report['datasets']:
    for selection in ['displayed','all']:
        for mode in ['replace','inplace_copy','surface_inplace']:
            for order in ['sequential','revisit','random']:
                s=stats(size,selection,mode,order)
                lines.append(f"| {size} | {selection} | {mode} | {order} | {s['select_ms']:.3f} | {s['read_ms']:.3f} | {s['update_ms']:.3f} | {s['render_ms']:.3f} | {s['total_ms']:.3f} / {s['p95_ms']:.3f} |")
lines += ['', '## Startup and memory','',
          '| Size | Arrays | Method | Open ms | First read ms | Mesh preparation ms | Plotter ms | Actor ms | First render ms | Total to first frame ms | Peak RSS median / max MiB | Settled RSS MiB |',
          '|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
for size in report['datasets']:
    for selection in ['displayed','all']:
        for mode in ['replace','inplace_copy','surface_inplace']:
            fields=[startup(size,selection,mode,k) for k in ['open_ms','first_read_ms','mesh_preparation_ms','plotter_ms','actor_ms','first_render_ms','total_to_first_frame_ms']]
            m=memory(size,selection,mode)
            lines.append(f"| {size} | {selection} | {mode} | "+' | '.join(f'{x:.3f}' for x in fields)+f" | {m['peak_median_mib']:.1f} / {m['peak_max_mib']:.1f} | {m['after_playback_mib']:.1f} |")
lines += ['', '## Correctness and limitations','',
          f"All {summary['validation']['numeric_frames']:,} timed frames passed sampled temperature checks against the generating formula. "
          f"All {summary['validation']['screenshot_frames']} validation captures were pixel-identical across display methods and array selections for each size, including the revisited first frame.",
          '', 'The optimization changes display preparation, not the reader or file format. It assumes linear cells, fixed coordinates/connectivity/point ordering, and compatible fields. It is not valid for moving/adaptive meshes or volume rendering. These results are one hardware/software workload, not a universal speedup. Scalar fields are periodic, so the last physical time has the same scalar values as the first.',
          '', 'The documentation uses small VTKHDF file-series snapshots to avoid a custom temporal writer. This benchmark uses a single temporal VTKHDF file generated by the accompanying low-level writer fixture. Both apply the same surface extraction and ID-mapped value updates. GIF encoding is not included in the benchmark timings.',
          '', '## Reproduction','',
          'Use Python 3.12 with the current checkout installed, VTK 9.7.2, h5py, psutil and imageio. `environment-freeze.txt` records the exact installed packages. On matching hardware:',
          '', '```bash',
          'PYVISTA_OFF_SCREEN=true python benchmarks/temporal_surface_playback/runner.py \\',
          '  --data-dir /tmp/fixed-mesh-benchmark \\',
          '  --output-dir benchmarks/temporal_surface_playback/benchmark',
          'python benchmarks/temporal_surface_playback/analyze.py',
          'python benchmarks/temporal_surface_playback/plot.py',
          '```','',
          'The default batch uses three repeats, twelve frames, all three sizes and both array selections. The raw JSON records every sample, startup phase, RSS observation, renderer, source/file hashes and screenshot checksums.']
(ROOT/'REPORT.md').write_text('\n'.join(lines)+'\n')
(ROOT/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
print(json.dumps(summary,indent=2))
