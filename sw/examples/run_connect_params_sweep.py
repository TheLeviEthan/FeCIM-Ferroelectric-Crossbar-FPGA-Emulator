"""
Connect to sim or serial backend, load a parameter set, and run a sweep.

Run to Test:
- PYTHONPATH=sw python3 sw/examples/run_connect_params_sweep.py --backend sim --seed 42 --param-set dualport_fefet_mlc --output-dir results/connect_sweep_sim
- PYTHONPATH=sw python3 sw/examples/run_connect_params_sweep.py --backend serial --port /dev/ttyUSB0 --baudrate 115200 --seed 42 --param-set dualport_fefet_mlc --output-dir results/connect_sweep_serial
"""

import argparse
from pathlib import Path
import numpy as np

from fecim.crossbar import Crossbar
from fecim.sweep import SweepDefinition, SweepPoint, SweepRunner


def connect_crossbar(
    backend: str = "sim",
    port: str | None = None,
    baudrate: int = 115200,
    seed: int = 42,
    tile_rows: int = 8,
    tile_cols: int = 4,
) -> Crossbar:
    """Creates and returns a Crossbar connected to either 'sim' or 'serial'."""
    if backend == "serial":
        if not port:
            raise ValueError("--port is required when --backend serial")
        return Crossbar(
            backend="serial",
            port=port,
            baudrate=baudrate,
            seed=seed,
            tile_rows=tile_rows,
            tile_cols=tile_cols,
        )
    return Crossbar(
        backend="sim",
        seed=seed,
        tile_rows=tile_rows,
        tile_cols=tile_cols,
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Connect to sim or serial, load a parameter set, and run a sweep"
    )
    parser.add_argument("--backend", choices=("sim", "serial"), default="sim")
    parser.add_argument("--port", default=None, help="Serial port (e.g. COM6 or /dev/ttyUSB0)")
    parser.add_argument("--baudrate", type=int, default=115200)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--param-set", default="dualport_fefet_mlc")
    parser.add_argument("--params-dir", type=Path, default=None)
    parser.add_argument("--output-dir", type=Path, default=Path("results/connect_sweep"))
    args = parser.parse_args()

    cb = connect_crossbar(
        backend=args.backend,
        port=args.port,
        baudrate=args.baudrate,
        seed=args.seed,
        tile_rows=8,
        tile_cols=4,
    )
    try:
        ident = cb.identify()
        print(
            f"Connected [{cb.backend}]: magic=0x{ident.magic:04X}, "
            f"proto=0x{ident.proto_ver:02X}, tile={ident.tile_rows}x{ident.tile_cols}"
        )
        try:
            ps = cb.load_parameter_set(args.param_set, params_dir=args.params_dir)
            print(f"Loaded parameter set: {ps.name}")
        except FileNotFoundError:
            print(f"Parameter set '{args.param_set}' YAML not found; continuing with defaults")

        sweep = SweepDefinition(
            name="connect_param_sweep",
            tile_rows=8,
            tile_cols=4,
            default_parameter_set=args.param_set,
            output_dir=args.output_dir,
            points=(
                SweepPoint(point_id="pt0", seed=args.seed, d2d_sigma=0, noise_en=0),
                SweepPoint(point_id="pt1", seed=args.seed, d2d_sigma=16, noise_en=(1 << 1)),
            ),
        )
        samples = np.arange(16, dtype=np.uint8).reshape(2, 8)
        targets = [0, 1]
        weights = np.ones((8, 4), dtype=np.int8)

        csv_path, prov_path = SweepRunner(cb, sweep).run(samples, targets, weights)
        print(f"Sweep CSV:        {csv_path}")
        print(f"Sweep Provenance: {prov_path}")
    finally:
        cb.close()


if __name__ == "__main__":
    main()