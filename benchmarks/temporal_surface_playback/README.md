# Evidence for PyVista PR #9544

This branch holds the reproducible benchmark and validation evidence for [pyvista/pyvista#9544](https://github.com/pyvista/pyvista/pull/9544). The PR source branch, `doc/hdf-temporal-surface-playback`, contains the documentation and image baselines. These evidence files are separate from that upstream diff.

[Full measured report](REPORT.md) · [raw samples](benchmark/results.json) · [summary](summary.json) · [runner](runner.py) · [dataset generator and helpers](baseline.py) · [validation](validation.json).

![Full-frame, startup and memory comparison](comparison.png)

## Reproduce

Use Python 3.12 on matching Apple M3/macOS hardware for direct timing comparisons. The source checkout is part of this branch. The exact original environment is listed in `environment-freeze.txt`; the important measured versions are VTK9.7.2, NumPy2.5.5, h5py3.16.0/HDF5 2.0.0, matplotlib3.11.2, and psutil7.2.2.

```bash
python3.12 -m venv /tmp/pv-surface-bench
/tmp/pv-surface-bench/bin/pip install -e . 'vtk==9.7.2' 'numpy==2.5.5' 'h5py==3.16.0' 'matplotlib==3.11.2' 'psutil==7.2.2' 'imageio==2.38.2'
PYVISTA_OFF_SCREEN=true /tmp/pv-surface-bench/bin/python benchmarks/temporal_surface_playback/runner.py --data-dir /tmp/fixed-mesh-benchmark --output-dir benchmarks/temporal_surface_playback/benchmark
/tmp/pv-surface-bench/bin/python benchmarks/temporal_surface_playback/analyze.py
/tmp/pv-surface-bench/bin/python benchmarks/temporal_surface_playback/plot.py
```

The default batch runs54isolated workers serially; files are warmed in the OS page cache. It generates deterministic uncompressed temporal VTKHDF datasets with shared geometry. All methods use default VTK geometry caching. Ordinary desktop background activity was not controlled. Close heavy test/render jobs before repeating.

The key comparison reads only temperature and compares a retained full grid with a retained extracted surface. Both retain their actor. Full-frame timings include selecting, reading, updating, and a GPU-synchronized redraw. They exclude correctness checks and GIF encoding. One-time surface extraction is included in time to first frame. RSS is process memory; GPU memory is not separately measured. See REPORT.md for all three methods, both selections, three sizes, every access order, and p95 as well as medians.

## Executable documentation output

The documentation uses small VTKHDF snapshots with a SeriesReader; the benchmark uses a single temporal VTKHDF file. Both use the same surface-ID update pattern. The docs include independent analytic temperature assertions for forward/backward/revisited steps and confirm that volume values remain unchanged.

![Generated example animation](example-animation.gif)

![Final reused surface](example-final.png)

The canonical documentation images were generated and compared on Linux with VTK9.7.2 and Sphinx9.1.0. The GIF, final static image, interactive scene and scene-size checks pass. The example also runs on VTK9.4.2. A deliberately reversed mapping fails its assertions. Final independent review found no blocking issue.
