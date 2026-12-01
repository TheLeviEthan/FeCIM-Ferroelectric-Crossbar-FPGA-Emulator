"""Runs a single SweepDefinition unchanged on sim or serial backend."""

# run <PYTHONPATH=sw python3 sw/examples/run_sweep.py --backend sim --max-samples 10 --output-dir results/demo_sweep> to test
# ls -la results/demo_sweep

import argparse
from pathlib import Path
import numpy as np
from sklearn.datasets import load_digits

from fecim.crossbar import Crossbar
from fecim.sweep import SweepDefinition, SweepPoint, SweepRunner


def build_default_sweep(output_dir: Path = Path("results")) -> SweepDefinition:
    return SweepDefinition(
        name="digits_noise_sweep",
        tile_rows=64,
        tile_cols=10,
        default_parameter_set="dualport_fefet_mlc",
        output_dir=output_dir,
        points=(
            SweepPoint(point_id="pt_seed0_ideal", seed=0, d2d_sigma=0, read_sigma=0, noise_en=0),
            SweepPoint(point_id="pt_seed42_read", seed=42, d2d_sigma=0, read_sigma=16, noise_en=(1 << 2)),
        ),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Run FeCIM sweep on sim or serial backend")
    parser.add_argument("--backend", choices=("sim", "serial"), default="sim")
    parser.add_argument("--port", default=None, help="Serial port (e.g. COM6 or /dev/ttyUSB0)")
    parser.add_argument("--baudrate", type=int, default=115200)
    parser.add_argument("--output-dir", type=Path, default=Path("results"))
    parser.add_argument("--max-samples", type=int, default=None)
    args = parser.parse_args()

    digits = load_digits()
    images = digits.images.reshape(len(digits.images), -1)
    targets = digits.target
    if args.max_samples is not None:
        images = images[: args.max_samples]
        targets = targets[: args.max_samples]

    x_u8 = np.clip(np.round(images * (255.0 / 16.0)), 0, 255).astype(np.uint8)
    rng = np.random.default_rng(123)
    w_i8 = rng.integers(-64, 65, size=(64, 10), dtype=np.int8)

    sweep_def = build_default_sweep(output_dir=args.output_dir)
    cb = Crossbar(
        backend=args.backend,
        port=args.port,
        baudrate=args.baudrate,
        seed=sweep_def.points[0].seed,
        tile_rows=sweep_def.tile_rows,
        tile_cols=sweep_def.tile_cols,
    )
    try:
        runner = SweepRunner(cb, sweep_def)
        csv_path, prov_path = runner.run(samples_u8=x_u8, targets=targets, weights_i8=w_i8)
        print(f"Wrote sweep CSV: {csv_path}")
        print(f"Wrote provenance JSON: {prov_path}")
    finally:
        cb.close()


if __name__ == "__main__":
    main()