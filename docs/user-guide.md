# FeCIM User Guide

## Install

Build and install the `fecim` wheel (either from a release/CI artifact or locally):

```bash
python3 -m pip install --break-system-packages build wheel
python3 -m build --wheel --outdir dist
python3 -m pip install --break-system-packages dist/*.whl
```

Verify the installation without setting PYTHONPATH:
```bash
python3 -c "import fecim; print(fecim.__file__)"
```

To verify a built wheel in a clean, isolated environment and record a log:
```bash
python3 sw/scripts/clean_machine_verify.py --wheel dist/fecim-*.whl --log-dir results/clean_machine_logs --tester teammate_laptop
```

## Connect

Use Crossbar with backend="sim" for bit-exact simulation or backend="serial" over UART (COM* on Windows or /dev/ttyUSB* / /dev/ttyACM* on Linux):

```python
from fecim.crossbar import Crossbar

sim_cb = Crossbar(backend="sim", seed=42, tile_rows=64, tile_cols=10)
print(sim_cb.identify())
sim_cb.close()

# When UART hardware is attached:
# hw_cb = Crossbar(backend="serial", port="/dev/ttyUSB0", baudrate=115200, seed=42, tile_rows=64, tile_cols=10)
# print(hw_cb.identify())
# hw_cb.close()
```
When running on WSL against a serial port, check available device nodes with ls -l /dev/ttyUSB* /dev/ttyACM* /dev/ttyS* and attach Windows USB-UART devices into WSL via usbipd if needed.

## Load a Parameter Set

Load a validated YAML parameter set (which configures registers and writes the attenuation profile):

```python
from fecim.crossbar import Crossbar

cb = Crossbar(backend="sim", seed=42, tile_rows=64, tile_cols=10)
try:
    param_set = cb.load_parameter_set("dualport_fefet_mlc")
    print("Loaded parameter set:", param_set.name)
finally:
    cb.close()
```

## Run Digits Classification

Run the load_digits stage (run_digits_stage.py) or the two-layer 64->32->10 MLP stage (run_mlp_digits.py) with host ReLU, uint8 requantization, per-inference timing split (weight_reload, compute, readout), and optional backup recording:

```bash
PYTHONPATH=sw python3 sw/examples/run_digits_stage.py --backend sim --seed 42 --split-seed 42 --backup-out results/stage_backup.json
PYTHONPATH=sw python3 sw/examples/run_mlp_digits.py --backend sim --seed 42 --record-seconds 30 --backup-out results/mlp_stage_30s.json
```

## Run a Parameter Sweep

Define a SweepDefinition and execute it via SweepRunner (which writes result CSV, checkpoint JSON, and provenance JSON, and resumes if interrupted):

```python
from pathlib import Path
import numpy as np
from fecim.crossbar import Crossbar
from fecim.sweep import SweepDefinition, SweepPoint, SweepRunner

sweep = SweepDefinition(
    name="d2d_sweep",
    tile_rows=8,
    tile_cols=4,
    default_parameter_set="dualport_fefet_mlc",
    output_dir=Path("results/sweeps"),
    points=(
        SweepPoint(point_id="d2d__0__s0", seed=42, d2d_sigma=0, noise_en=0),
        SweepPoint(point_id="d2d__16__s0", seed=42, d2d_sigma=16, noise_en=(1 << 1)),
    ),
)

samples = np.arange(16, dtype=np.uint8).reshape(2, 8)
targets = [0, 1]
weights = np.ones((8, 4), dtype=np.int8)

cb = Crossbar(backend="sim", seed=42, tile_rows=8, tile_cols=4)
try:
    csv_path, prov_path = SweepRunner(cb, sweep).run(samples, targets, weights)
    print("CSV:", csv_path)
    print("Provenance:", prov_path)
finally:
    cb.close()
```

Run the combined connect + parameter set + sweep CLI directly:
```bash
PYTHONPATH=sw python3 sw/examples/run_connect_params_sweep.py --backend sim --seed 42 --param-set dualport_fefet_mlc --output-dir results/connect_sweep_sim
```

## Run Degradation Sweeps & Export Slide PNGs
Run multi-seed (>= 5 seeds) single non-ideality sweeps, overlay committed hardware sweep CSV/provenance files when available, and export high-DPI slide PNGs (accuracy overlay with median + IQR band, decision margin overlay, calibrated baseline, and low-ADC per-class tie-bias chart):

```bash
PYTHONPATH=sw python3 sw/examples/run_week9_degradation.py \
  --backend sim \
  --seed 42 \
  --n-samples 100 \
  --n-seeds 5 \
  --axis d2d_sigma \
  --values 0 8 16 31 64 \
  --set-a-x 31.0 \
  --sweep-dir results/week9_sweeps \
  --slides-dir results/slides
```

## Generate API Reference & Run Tests
Regenerate Markdown API reference docs from docstrings and run the test suite:
```bash
python3 sw/scripts/generate_api_docs.py --pkg-dir sw/fecim --out-dir docs/api
PYTHONPATH=sw pytest -v sw/tests/test_digits_stage.py sw/tests/test_sim_parity_and_digits.py sw/tests/test_mlp_digits.py sw/tests/test_degradation_plots.py sw/tests/test_wheel_and_docs.py
```