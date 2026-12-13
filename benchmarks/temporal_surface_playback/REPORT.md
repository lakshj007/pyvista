# Fixed-mesh playback benchmark — 2026-12-12

All 54 configurations completed: 3 sizes × 2 array selections × 3 display methods × 3 fresh-process repeats. Configuration order was randomized; workers ran serially after documentation/tests and the Linux VM had stopped. Ordinary background desktop activity was not controlled.

Machine: Apple M3, 24.0 GiB RAM. OS: macOS-27.0.1-arm64-arm-64bit. Python 3.12.15; VTK (9, 7, 2); PyVista 0.50.dev0; NumPy 2.5.5; h5py 3.16.0; HDF5 2.0.0.
Renderer: Apple M3. Source revision: `ef5f3a38ebc8563fa744e73b5815b246005d2bb5` (all PyVista sources match upstream/main).

## Measurement scope

- The entire uncompressed file was read before each worker: OS-warm cache, fresh reader/process, default VTK geometry cache enabled. No cold-disk claim.
- Window: 800 × 600 off screen. Temperature is the displayed point scalar. `displayed` reads temperature only; `all` also reads point velocity and cell pressure.
- Each frame records selection, read, attribute/actor update, GPU-synchronized render, and the measured wall total. Numerical validation runs outside those timers.
- Render time includes a depth-value readback to wait for GPU work. File reading is included in total time, not render time.
- Startup runs from reader construction through the first completed draw, excluding imports. It includes small RSS-query overhead. Surface preparation is one-time extraction; full-grid in-place preparation is its deep copy.
- RSS includes Python, VTK, HDF5 and graphics allocations. Peaks are recorded before screenshot validation. GPU memory is not separately measured.
- Frame statistics pool the 3 runs: 33 consecutive, 36 revisit and 72 randomized observations per configuration. p95 uses NumPy’s linear percentile. Startup and RSS columns report medians over 3 processes; peak maximum is also supplied.

## Dataset sizes

| Size | Points | Tetrahedra | File MiB | Geometry MiB | All fields MiB/frame | Temperature MiB/frame |
|---|---:|---:|---:|---:|---:|---:|
| small | 8,000 | 41,154 | 6.40 | 1.79 | 0.28 | 0.03 |
| medium | 125,000 | 705,894 | 86.50 | 30.46 | 4.60 | 0.48 |
| large | 1,000,000 | 5,821,794 | 701.12 | 250.52 | 37.47 | 3.81 |

Twelve physical time values per file. The writer’s output was checked for exactly one copy of the points and zero geometry offsets at every step; manifests and file hashes are in `benchmark/results.json`.

## Selected-field headline comparison

| Size | Full-grid in-place median / p95 ms | Surface reuse median / p95 ms | Full-frame speedup | Render-only speedup | Peak RSS full / surface MiB |
|---|---:|---:|---:|---:|---:|
| small | 5.796 / 9.197 | 2.080 / 4.855 | 2.8× | 3.6× | 253.3 / 252.5 |
| medium | 65.903 / 67.995 | 2.278 / 4.753 | 28.9× | 39.6× | 342.7 / 312.8 |
| large | 499.813 / 507.015 | 3.344 / 5.014 | 149.5× | 254.3× | 1022.2 / 758.8 |

![Full-frame, startup and process memory comparisons](comparison.png)

## All frame phases

| Size | Arrays | Method | Order | Select ms | Read ms | Update ms | Render ms | Total median / p95 ms |
|---|---|---|---|---:|---:|---:|---:|---:|
| small | displayed | replace | sequential | 0.020 | 0.516 | 0.491 | 5.479 | 6.705 / 9.167 |
| small | displayed | replace | revisit | 0.019 | 0.434 | 0.398 | 5.213 | 6.100 / 8.130 |
| small | displayed | replace | random | 0.020 | 0.476 | 0.422 | 5.366 | 6.300 / 8.152 |
| small | displayed | inplace_copy | sequential | 0.021 | 0.566 | 0.027 | 5.145 | 5.796 / 9.197 |
| small | displayed | inplace_copy | revisit | 0.019 | 0.437 | 0.021 | 4.958 | 5.443 / 6.473 |
| small | displayed | inplace_copy | random | 0.019 | 0.439 | 0.021 | 4.933 | 5.442 / 6.312 |
| small | displayed | surface_inplace | sequential | 0.020 | 0.501 | 0.029 | 1.434 | 2.080 / 4.855 |
| small | displayed | surface_inplace | revisit | 0.019 | 0.427 | 0.024 | 1.313 | 1.809 / 2.844 |
| small | displayed | surface_inplace | random | 0.019 | 0.414 | 0.023 | 1.264 | 1.732 / 3.120 |
| small | all | replace | sequential | 0.020 | 0.706 | 0.546 | 5.382 | 6.749 / 10.663 |
| small | all | replace | revisit | 0.019 | 0.620 | 0.418 | 5.349 | 6.521 / 8.452 |
| small | all | replace | random | 0.020 | 0.705 | 0.510 | 5.382 | 6.744 / 9.141 |
| small | all | inplace_copy | sequential | 0.020 | 0.674 | 0.064 | 5.107 | 5.981 / 9.399 |
| small | all | inplace_copy | revisit | 0.019 | 0.624 | 0.058 | 5.027 | 5.701 / 7.228 |
| small | all | inplace_copy | random | 0.019 | 0.654 | 0.060 | 5.019 | 5.834 / 7.957 |
| small | all | surface_inplace | sequential | 0.020 | 0.622 | 0.084 | 1.598 | 2.384 / 4.206 |
| small | all | surface_inplace | revisit | 0.019 | 0.555 | 0.077 | 1.292 | 1.989 / 3.599 |
| small | all | surface_inplace | random | 0.019 | 0.559 | 0.076 | 1.265 | 1.925 / 3.566 |
| medium | displayed | replace | sequential | 0.022 | 0.809 | 0.731 | 64.803 | 66.401 / 67.765 |
| medium | displayed | replace | revisit | 0.022 | 0.805 | 0.706 | 64.940 | 66.584 / 67.834 |
| medium | displayed | replace | random | 0.021 | 0.779 | 0.687 | 64.712 | 66.237 / 67.730 |
| medium | displayed | inplace_copy | sequential | 0.022 | 0.830 | 0.045 | 64.861 | 65.903 / 67.995 |
| medium | displayed | inplace_copy | revisit | 0.021 | 0.832 | 0.042 | 65.530 | 66.423 / 68.197 |
| medium | displayed | inplace_copy | random | 0.021 | 0.840 | 0.044 | 65.178 | 66.253 / 67.001 |
| medium | displayed | surface_inplace | sequential | 0.019 | 0.510 | 0.034 | 1.640 | 2.278 / 4.753 |
| medium | displayed | surface_inplace | revisit | 0.019 | 0.486 | 0.033 | 1.403 | 2.015 / 3.680 |
| medium | displayed | surface_inplace | random | 0.019 | 0.481 | 0.033 | 1.353 | 1.901 / 3.736 |
| medium | all | replace | sequential | 0.022 | 1.556 | 0.763 | 65.174 | 67.586 / 82.170 |
| medium | all | replace | revisit | 0.022 | 1.492 | 0.789 | 65.829 | 68.079 / 81.686 |
| medium | all | replace | random | 0.022 | 1.448 | 0.725 | 65.976 | 68.147 / 79.368 |
| medium | all | inplace_copy | sequential | 0.022 | 1.500 | 0.204 | 64.342 | 66.193 / 67.355 |
| medium | all | inplace_copy | revisit | 0.021 | 1.430 | 0.198 | 64.658 | 66.336 / 66.802 |
| medium | all | inplace_copy | random | 0.022 | 1.458 | 0.193 | 64.493 | 66.270 / 67.011 |
| medium | all | surface_inplace | sequential | 0.020 | 1.225 | 0.258 | 1.556 | 3.155 / 5.872 |
| medium | all | surface_inplace | revisit | 0.020 | 1.192 | 0.254 | 1.442 | 2.998 / 4.648 |
| medium | all | surface_inplace | random | 0.020 | 1.200 | 0.256 | 1.435 | 2.971 / 4.752 |
| large | displayed | replace | sequential | 0.022 | 1.410 | 0.926 | 507.799 | 510.205 / 517.578 |
| large | displayed | replace | revisit | 0.022 | 1.393 | 0.932 | 507.925 | 510.339 / 520.517 |
| large | displayed | replace | random | 0.022 | 1.411 | 0.928 | 506.343 | 508.760 / 527.553 |
| large | displayed | inplace_copy | sequential | 0.022 | 1.420 | 0.130 | 498.316 | 499.813 / 507.015 |
| large | displayed | inplace_copy | revisit | 0.022 | 1.421 | 0.127 | 500.492 | 502.054 / 518.032 |
| large | displayed | inplace_copy | random | 0.022 | 1.431 | 0.130 | 501.881 | 503.534 / 514.276 |
| large | displayed | surface_inplace | sequential | 0.020 | 1.154 | 0.119 | 1.960 | 3.344 / 5.014 |
| large | displayed | surface_inplace | revisit | 0.019 | 1.049 | 0.107 | 1.650 | 2.866 / 4.571 |
| large | displayed | surface_inplace | random | 0.019 | 1.042 | 0.108 | 1.705 | 2.932 / 4.526 |
| large | all | replace | sequential | 0.022 | 4.964 | 1.034 | 519.713 | 526.490 / 608.115 |
| large | all | replace | revisit | 0.022 | 5.026 | 1.038 | 519.187 | 526.024 / 606.295 |
| large | all | replace | random | 0.022 | 5.083 | 1.046 | 522.238 | 529.352 / 605.422 |
| large | all | inplace_copy | sequential | 0.022 | 5.061 | 1.136 | 499.754 | 506.029 / 520.066 |
| large | all | inplace_copy | revisit | 0.022 | 5.054 | 1.184 | 500.344 | 506.463 / 525.925 |
| large | all | inplace_copy | random | 0.022 | 4.958 | 1.107 | 499.179 | 505.260 / 517.459 |
| large | all | surface_inplace | sequential | 0.021 | 5.356 | 1.331 | 2.245 | 9.120 / 11.850 |
| large | all | surface_inplace | revisit | 0.020 | 4.825 | 1.297 | 2.212 | 8.496 / 10.159 |
| large | all | surface_inplace | random | 0.020 | 4.799 | 1.266 | 2.307 | 8.578 / 10.524 |

## Startup and memory

| Size | Arrays | Method | Open ms | First read ms | Mesh preparation ms | Plotter ms | Actor ms | First render ms | Total to first frame ms | Peak RSS median / max MiB | Settled RSS MiB |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| small | displayed | replace | 9.339 | 1.102 | 0.001 | 162.057 | 1.554 | 73.138 | 247.406 | 251.7 / 251.8 | 251.6 |
| small | displayed | inplace_copy | 9.287 | 1.097 | 0.158 | 169.201 | 1.538 | 71.840 | 253.117 | 253.3 / 253.3 | 252.7 |
| small | displayed | surface_inplace | 9.206 | 1.148 | 7.659 | 170.644 | 1.598 | 68.841 | 259.584 | 252.5 / 252.6 | 251.9 |
| small | all | replace | 9.185 | 1.078 | 0.001 | 161.972 | 1.541 | 72.353 | 246.112 | 252.3 / 252.4 | 252.3 |
| small | all | inplace_copy | 9.163 | 1.118 | 0.137 | 167.236 | 1.657 | 71.776 | 250.750 | 253.9 / 253.9 | 253.9 |
| small | all | surface_inplace | 8.925 | 1.056 | 7.532 | 168.892 | 1.550 | 68.817 | 257.359 | 252.9 / 253.0 | 252.9 |
| medium | displayed | replace | 9.272 | 6.123 | 0.001 | 167.281 | 1.793 | 129.612 | 314.133 | 311.1 / 311.2 | 311.1 |
| medium | displayed | inplace_copy | 9.450 | 6.024 | 2.106 | 177.050 | 1.798 | 133.200 | 330.808 | 342.7 / 343.2 | 342.7 |
| medium | displayed | surface_inplace | 9.169 | 6.227 | 69.323 | 167.122 | 1.787 | 67.761 | 322.666 | 312.8 / 313.3 | 312.8 |
| medium | all | replace | 9.103 | 6.744 | 0.001 | 166.579 | 1.804 | 129.608 | 312.971 | 320.7 / 320.9 | 320.6 |
| medium | all | inplace_copy | 9.356 | 6.537 | 2.366 | 173.396 | 1.896 | 136.644 | 328.806 | 358.5 / 360.8 | 358.5 |
| medium | all | surface_inplace | 9.390 | 6.552 | 68.914 | 170.013 | 1.842 | 67.954 | 328.255 | 319.6 / 319.8 | 319.6 |
| large | displayed | replace | 9.347 | 42.848 | 0.001 | 170.481 | 3.698 | 591.825 | 819.858 | 762.9 / 763.8 | 762.8 |
| large | displayed | inplace_copy | 9.575 | 43.747 | 17.200 | 172.343 | 3.518 | 593.922 | 839.704 | 1022.2 / 1022.3 | 1022.2 |
| large | displayed | surface_inplace | 9.527 | 42.755 | 528.859 | 172.040 | 2.787 | 70.779 | 825.653 | 758.8 / 758.8 | 758.8 |
| large | all | replace | 9.248 | 47.959 | 0.001 | 166.887 | 3.417 | 593.837 | 820.457 | 842.7 / 844.7 | 842.6 |
| large | all | inplace_copy | 9.606 | 49.605 | 24.222 | 169.596 | 3.478 | 592.834 | 843.922 | 1133.8 / 1134.0 | 1133.7 |
| large | all | surface_inplace | 9.679 | 48.564 | 531.715 | 175.614 | 2.747 | 70.930 | 838.385 | 827.1 / 827.5 | 827.1 |

## Correctness and limitations

All 2,538 timed frames passed sampled temperature checks against the generating formula. All 72 validation captures were pixel-identical across display methods and array selections for each size, including the revisited first frame.

The optimization changes display preparation, not the reader or file format. It assumes linear cells, fixed coordinates/connectivity/point ordering, and compatible fields. It is not valid for moving/adaptive meshes or volume rendering. These results are one hardware/software workload, not a universal speedup. Scalar fields are periodic, so the last physical time has the same scalar values as the first.

The documentation uses small VTKHDF file-series snapshots to avoid a custom temporal writer. This benchmark uses a single temporal VTKHDF file generated by the accompanying low-level writer fixture. Both apply the same surface extraction and ID-mapped value updates. GIF encoding is not included in the benchmark timings.

## Reproduction

Use Python 3.12 with the current checkout installed, VTK 9.7.2, h5py, psutil and imageio. `environment-freeze.txt` records the exact installed packages. On matching hardware:

```bash
PYVISTA_OFF_SCREEN=true python benchmarks/temporal_surface_playback/runner.py \
  --data-dir /tmp/fixed-mesh-benchmark \
  --output-dir benchmarks/temporal_surface_playback/benchmark
python benchmarks/temporal_surface_playback/analyze.py
python benchmarks/temporal_surface_playback/plot.py
```

The default batch uses three repeats, twelve frames, all three sizes and both array selections. The raw JSON records every sample, startup phase, RSS observation, renderer, source/file hashes and screenshot checksums.
