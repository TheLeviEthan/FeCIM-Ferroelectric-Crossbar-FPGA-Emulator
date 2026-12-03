"""Stage runner for load_digits logistic regression, accuracy report, HEX display, and 30-s backup.

Run to Test:
- PYTHONPATH=sw python3 sw/examples/run_digits_stage.py --backend sim --seed 42 --split-seed 42 --record-seconds 30 --backup-out results/stage_30s.json
- PYTHONPATH=sw python sw/examples/run_digits_stage.py --backend serial --port /dev/ttyUSB0


- python sw/examples/run_digits_stage.py --backend serial --port COM6

# Option A: Drop conductance levels to binary (say out loud: "Dropping conductance levels from 8 to 2")
- PYTHONPATH=sw python3 sw/examples/run_digits_stage.py --backend serial --port /dev/ttyUSB0 --seed 42 --split-seed 42 --quant-levels 2

# Option B: Raise cell-to-cell D2D variation (say out loud: "Raising device-to-device conductance variation sigma")
- PYTHONPATH=sw python3 sw/examples/run_digits_stage.py --backend serial --port /dev/ttyUSB0 --seed 42 --split-seed 42 --d2d-sigma 120 --noise-en 1
"""

import argparse
import json
from pathlib import Path

from fecim.crossbar import Crossbar
from fecim.digits_app import (
    DigitsSplitConfig,
    evaluate_all_stages,
    get_fixed_digits_split,
    quantize_activations_u8,
    run_bit_exact_stage_demo,
    train_and_map_logreg_to_crossbar,
)
from fecim.exceptions import REG_NOISE_EN, REG_TILE_CFG


def format_hex_display_a6(digit: int) -> str:
    """Formats predicted digit (0..9 or hex) for the HEX (A6) 7-segment readout."""
    val = int(digit) & 0xF
    return f"HEX (A6): [{val:X}]"


def main() -> None:
    parser = argparse.ArgumentParser(description="FeCIM load_digits Stage Runner")
    parser.add_argument("--backend", choices=("sim", "serial"), default="sim")
    parser.add_argument("--port", default=None, help="Serial port (e.g. COM6 or /dev/ttyUSB0)")
    parser.add_argument("--baudrate", type=int, default=115200)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--split-seed", type=int, default=42)
    parser.add_argument("--set-a", default="dualport_fefet_mlc")
    parser.add_argument("--demo-samples", type=int, default=5)
    parser.add_argument(
        "--record-seconds",
        type=float,
        default=0.0,
        help="Optional backup recording duration in seconds (e.g. 30 for 30-s backup recording)",
    )
    parser.add_argument(
        "--backup-out",
        type=Path,
        default=Path("results/stage_backup_30s.json"),
    )
    args = parser.parse_args()

    split_cfg = DigitsSplitConfig(seed=args.split_seed)
    hw_cb: Optional[Crossbar] = None
    if args.backend == "serial":
        if not args.port:
            raise SystemExit("--port is required when --backend serial")
        hw_cb = Crossbar(
            backend="serial",
            port=args.port,
            baudrate=args.baudrate,
            seed=args.seed,
            tile_rows=64,
            tile_cols=10,
        )

    try:
        report = evaluate_all_stages(
            split_cfg=split_cfg,
            seed=args.seed,
            set_a_name=args.set_a,
            hardware_cb=hw_cb,
        )
        print("=== load_digits 64x10 Logistic Regression Accuracy Report ===")
        print(f"Fixed split seed: {report.split_seed} | seed: {args.seed} | backend: {args.backend}")
        print(f"Float accuracy:          {report.float_accuracy:.4f}")
        print(f"Ideal crossbar accuracy: {report.ideal_crossbar_accuracy:.4f}")
        print(f"Clean HW accuracy:       {report.clean_hardware_accuracy:.4f}")
        print(f"Set-A accuracy:          {report.set_a_accuracy:.4f}")
        print("Per-class accuracy (set-A):", json.dumps(report.per_class_set_a, sort_keys=True))

        # Show sample predictions on HEX (A6) and optional 30-s backup recording
        x_train, x_test, y_train, y_test = get_fixed_digits_split(split_cfg)
        mapped = train_and_map_logreg_to_crossbar(x_train, y_train, split_cfg)
        x_u8 = quantize_activations_u8(x_test[: args.demo_samples], mapped.act_scale)

        active_cb = hw_cb if hw_cb is not None else Crossbar(backend="sim", seed=args.seed, tile_rows=64, tile_cols=10)
        owns_cb = hw_cb is None
        try:
            active_cb.reset_seed(args.seed)
            active_cb.set_config(REG_TILE_CFG, (10 << 16) | 64)
            active_cb.set_config(REG_NOISE_EN, 0)
            active_cb.write_weights(mapped.weights_i8, addr=0)
            for idx in range(args.demo_samples):
                active_cb.write_act(x_u8[idx], addr=0)
                active_cb.compute()
                pred = active_cb.read_argmax().max_idx
                print(
                    f"Sample {idx} (target={int(y_test[idx])}, pred={pred}) -> {format_hex_display_a6(pred)}"
                )
        finally:
            if owns_cb:
                active_cb.close()

        # run_bit_exact_stage_demo opens its own connection to the board.
        # Windows allows one open handle per COM port, so release ours first
        # (otherwise: "could not open port 'COM6': Access is denied").
        if hw_cb is not None:
            hw_cb.close()
            hw_cb = None

        demo = run_bit_exact_stage_demo(
            n_samples=args.demo_samples,
            seed=args.seed,
            serial_port=args.port if args.backend == "serial" else None,
            baudrate=args.baudrate,
            record_seconds=args.record_seconds,
            backup_path=args.backup_out if args.record_seconds > 0.0 else None,
        )
        print(f"Bit-exact sim check (sim vs sim): {demo['all_sim_bit_exact']}")
        hw = [bool(r["bit_exact_hw_vs_sim"]) for r in demo["records"] if "bit_exact_hw_vs_sim" in r]
        if hw:
            print(f"Board vs model, bit-exact: {all(hw)} ({sum(hw)}/{len(hw)} samples)")
        if args.record_seconds > 0.0:
            print(f"Saved backup recording to {args.backup_out}")
    finally:
        if hw_cb is not None:
            hw_cb.close()


if __name__ == "__main__":
    main()