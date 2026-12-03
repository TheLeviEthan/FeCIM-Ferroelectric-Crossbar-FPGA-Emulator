"""
CLI for week-9 degradation sweeps (sim & hardware overlay) and slide PNG export.

Run to Test:
- PYTHONPATH=sw python3 sw/examples/run_week9_degradation.py --backend sim --seed 42 --n-samples 50 --n-seeds 5 --axis d2d_sigma --values 0 8 16 31 64 --set-a-x 31.0 --sweep-dir results/week9_sweeps --slides-dir results/slides
"""

import argparse
from pathlib import Path

from fecim.crossbar import Crossbar
from fecim.degradation_plots import (
    DEFAULT_FIVE_SEEDS,
    build_single_nonideality_sweep,
    export_slide_pngs,
    run_degradation_sweeps,
)
from fecim.digits_app import (
    DigitsSplitConfig,
    get_fixed_digits_split,
    quantize_activations_u8,
    train_and_map_logreg_to_crossbar,
)
from fecim.exceptions import REG_NOISE_EN
from fecim.sweep import SweepRunner


def main() -> None:
    parser = argparse.ArgumentParser(description="FeCIM Week-9 Degradation Sweep & Slide PNG Runner")
    parser.add_argument("--backend", choices=("sim", "serial"), default="sim")
    parser.add_argument("--port", default=None)
    parser.add_argument("--baudrate", type=int, default=115200)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--n-samples", type=int, default=100)
    parser.add_argument("--n-seeds", type=int, default=5)
    parser.add_argument("--axis", default="d2d_sigma")
    parser.add_argument("--values", type=int, nargs="+", default=[0, 8, 16, 31, 64])
    parser.add_argument("--set-a-x", type=float, default=31.0)
    parser.add_argument("--sweep-dir", type=Path, default=Path("results/week9_sweeps"))
    parser.add_argument("--slides-dir", type=Path, default=Path("results/slides"))
    parser.add_argument("--sim-csv", type=Path, default=None)
    parser.add_argument("--sim-prov", type=Path, default=None)
    parser.add_argument("--hw-csv", type=Path, default=None)
    parser.add_argument("--hw-prov", type=Path, default=None)
    parser.add_argument("--low-adc-csv", type=Path, default=None)
    args = parser.parse_args()

    seeds = (
        DEFAULT_FIVE_SEEDS[: max(5, args.n_seeds)]
        if args.n_seeds <= len(DEFAULT_FIVE_SEEDS)
        else tuple(DEFAULT_FIVE_SEEDS) + tuple(range(0x3000, 0x3000 + (args.n_seeds - len(DEFAULT_FIVE_SEEDS))))
    )

    x_tr, x_te, y_tr, y_te = get_fixed_digits_split(DigitsSplitConfig(seed=args.seed))
    mapped = train_and_map_logreg_to_crossbar(x_tr, y_tr, DigitsSplitConfig(seed=args.seed))
    x_u8 = quantize_activations_u8(x_te[: args.n_samples], mapped.act_scale)
    y_sub = y_te[: args.n_samples]

    sim_csv = args.sim_csv
    sim_prov = args.sim_prov
    if sim_csv is None or sim_prov is None:
        sim_cb = Crossbar(backend="sim", seed=args.seed, tile_rows=64, tile_cols=10)
        try:
            sim_cb.set_config(REG_NOISE_EN, 0)
            outs = run_degradation_sweeps(
                crossbar=sim_cb,
                samples_u8=x_u8,
                targets=y_sub,
                weights_i8=mapped.weights_i8,
                axes_grid={args.axis: args.values},
                seeds=seeds,
                output_dir=args.sweep_dir,
            )
            sim_csv, sim_prov = outs[args.axis]
        finally:
            sim_cb.close()

    hw_csv = args.hw_csv
    hw_prov = args.hw_prov
    if args.backend == "serial" and (hw_csv is None or hw_prov is None):
        if not args.port:
            raise SystemExit("--port is required when --backend serial and --hw-csv/--hw-prov are omitted")
        hw_cb = Crossbar(
            backend="serial", port=args.port, baudrate=args.baudrate, seed=args.seed, tile_rows=64, tile_cols=10
        )
        try:
            hw_outs = run_degradation_sweeps(
                crossbar=hw_cb,
                samples_u8=x_u8,
                targets=y_sub,
                weights_i8=mapped.weights_i8,
                axes_grid={args.axis: args.values},
                seeds=seeds,
                output_dir=args.sweep_dir / "hw",
            )
            hw_csv, hw_prov = hw_outs[args.axis]
        finally:
            hw_cb.close()

    low_adc_csv = args.low_adc_csv
    if low_adc_csv is None:
        adc4_cb = Crossbar(backend="sim", seed=args.seed, tile_rows=64, tile_cols=10)
        try:
            adc4_def = build_single_nonideality_sweep(
                axis_name="adc_bits",
                values=[4],
                seeds=seeds,
                tile_rows=64,
                tile_cols=10,
                output_dir=args.sweep_dir,
            )
            low_adc_csv, _ = SweepRunner(adc4_cb, adc4_def).run(x_u8, y_sub, mapped.weights_i8)
        finally:
            adc4_cb.close()

    assert sim_csv is not None and sim_prov is not None
    pngs = export_slide_pngs(
        sim_csv=sim_csv,
        sim_prov=sim_prov,
        out_dir=args.slides_dir,
        hw_csv=hw_csv,
        hw_prov=hw_prov,
        set_a_marker_x=args.set_a_x,
        low_adc_csv=low_adc_csv,
        prefix=f"week9_{args.axis}",
    )
    print("Exported slide PNGs:")
    for p in pngs:
        print(f"  - {p}")


if __name__ == "__main__":
    main()