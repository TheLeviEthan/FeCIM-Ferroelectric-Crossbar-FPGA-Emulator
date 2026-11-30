"""
CLI runner for 64->32->10 MLP on load_digits with timing split and 30-s backup.

Run to Test:
PYTHONPATH=sw python3 sw/examples/run_mlp_digits.py --backend sim --seed 42 --record-seconds 30 --backup-out results/mlp_stage_30s.json
"""

import argparse
from pathlib import Path

from fecim.mlp_digits_app import run_mlp_stage


def main() -> None:
    parser = argparse.ArgumentParser(description="FeCIM 64->32->10 Two-Layer MLP Runner")
    parser.add_argument("--backend", choices=("sim", "serial"), default="sim")
    parser.add_argument("--port", default=None)
    parser.add_argument("--baudrate", type=int, default=115200)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--max-samples", type=int, default=None)
    parser.add_argument("--record-seconds", type=float, default=0.0)
    parser.add_argument("--backup-out", type=Path, default=Path("results/mlp_stage_30s.json"))
    args = parser.parse_args()

    res = run_mlp_stage(
        backend=args.backend,
        port=args.port,
        baudrate=args.baudrate,
        seed=args.seed,
        max_eval_samples=args.max_samples,
        record_seconds=args.record_seconds,
        backup_path=args.backup_out if args.record_seconds > 0.0 else None,
    )
    print(f"Backend: {res.backend} | Seed: {res.seed}")
    print(f"Float accuracy:    {res.float_accuracy:.4f}")
    print(f"Crossbar accuracy: {res.crossbar_accuracy:.4f}")
    if res.avg_timing is not None:
        print(
            "Avg time split (s) -> "
            f"weight_reload={res.avg_timing.weight_reload_s:.6f}, "
            f"compute={res.avg_timing.compute_s:.6f}, "
            f"readout={res.avg_timing.readout_s:.6f}"
        )


if __name__ == "__main__":
    main()