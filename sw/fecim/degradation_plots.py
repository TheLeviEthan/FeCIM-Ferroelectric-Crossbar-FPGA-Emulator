"""
Week-9 degradation sweeps, calibrated baseline comparison, sim/hardware overlays, and slide PNG export.

Run to Test:
- PYTHONPATH=sw pytest -v sw/tests/test_degradation_plots.py
- PYTHONPATH=sw python3 sw/examples/run_week9_degradation.py --backend sim --seed 42 --n-samples 50 --n-seeds 5 --axis d2d_sigma --values 0 8 16 31 64 --set-a-x 31.0 --sweep-dir results/week9_sweeps --slides-dir results/slides
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from .crossbar import Crossbar
from .sweep import SweepDefinition, SweepPoint, SweepRunner

DEFAULT_FIVE_SEEDS: Tuple[int, ...] = (0xACE1, 0xBEEF, 0xC0DE, 0x1337, 0x2026)


def _axis_value_for_point(axis_name: str, point: SweepPoint) -> float:
    mapping = {
        "d2d_sigma": float(point.d2d_sigma),
        "read_sigma": float(point.read_sigma),
        "adc_bits": float(point.adc_bits),
        "ir_en": float(1 if (point.noise_en & (1 << 4)) else 0),
        "quant_levels": float(point.adc_bits),
        "stuck_rate": float(point.d2d_sigma),
    }
    return mapping.get(axis_name, float(point.d2d_sigma))


def build_single_nonideality_sweep(
    axis_name: str,
    values: Sequence[int],
    seeds: Sequence[int] = DEFAULT_FIVE_SEEDS,
    tile_rows: int = 64,
    tile_cols: int = 10,
    parameter_set: str = "dualport_fefet_mlc",
    output_dir: Path = Path("results/sweeps"),
    dataset_name: str = "digits_test",
) -> SweepDefinition:
    """
    Constructs a multi-seed sweep varying a single non-ideality axis at a time
    ('quant_levels', 'd2d_sigma', 'read_sigma', 'adc_bits', 'ir_en', or 'stuck_rate').
    Encodes the real axis value into point_id as '<axis_name>__<val>__s<seed_idx>'.
    """
    valid_axes = {"quant_levels", "d2d_sigma", "read_sigma", "adc_bits", "ir_en", "stuck_rate"}
    if axis_name not in valid_axes:
        raise ValueError(f"Unsupported sweep axis {axis_name!r}; expected one of {sorted(valid_axes)}")

    points: List[SweepPoint] = []
    for val in values:
        ival = int(val)
        for s_idx, seed in enumerate(seeds):
            d2d = ival if axis_name == "d2d_sigma" else 0
            read_s = ival if axis_name == "read_sigma" else 0
            adc_b = ival if axis_name == "adc_bits" else 24

            noise_en = 0
            if axis_name == "d2d_sigma" and d2d > 0:
                noise_en |= (1 << 1)
            if axis_name == "read_sigma" and read_s > 0:
                noise_en |= (1 << 2)
            if axis_name == "ir_en" and ival != 0:
                noise_en |= (1 << 4)

            points.append(
                SweepPoint(
                    point_id=f"{axis_name}__{ival}__s{s_idx}",
                    seed=int(seed),
                    d2d_sigma=d2d,
                    read_sigma=read_s,
                    adc_bits=adc_b,
                    noise_en=noise_en,
                    parameter_set=parameter_set,
                )
            )

    return SweepDefinition(
        name=f"deg_{axis_name}",
        points=tuple(points),
        tile_rows=tile_rows,
        tile_cols=tile_cols,
        default_parameter_set=parameter_set,
        output_dir=output_dir,
        dataset_name=dataset_name,
        full_results=False,
    )


def run_degradation_sweeps(
    crossbar: Crossbar,
    samples_u8: np.ndarray,
    targets: Sequence[int],
    weights_i8: np.ndarray,
    axes_grid: Optional[Dict[str, Sequence[int]]] = None,
    seeds: Sequence[int] = DEFAULT_FIVE_SEEDS,
    output_dir: Path = Path("results/sweeps"),
    dataset_name: str = "digits_test",
) -> Dict[str, Tuple[Path, Path]]:
    """Runs degradation sweeps across all requested single non-ideality axes."""
    grid = axes_grid or {
        "d2d_sigma": [0, 8, 16, 31, 64],
        "read_sigma": [0, 4, 8, 12, 24],
        "adc_bits": [4, 6, 8, 12, 24],
        "ir_en": [0, 1],
    }
    outputs: Dict[str, Tuple[Path, Path]] = {}
    for axis_name, vals in grid.items():
        sdef = build_single_nonideality_sweep(
            axis_name=axis_name,
            values=vals,
            seeds=seeds,
            tile_rows=int(weights_i8.shape[0]),
            tile_cols=int(weights_i8.shape[1]),
            output_dir=output_dir,
            dataset_name=dataset_name,
        )
        outputs[axis_name] = SweepRunner(crossbar, sdef).run(samples_u8, targets, weights_i8)
    return outputs


def _parse_axis_and_value(point_id: str, fallback_idx: int) -> Tuple[str, float]:
    if "__" in point_id:
        parts = point_id.split("__")
        axis_name = parts[0]
        try:
            return axis_name, float(parts[1])
        except ValueError:
            pass
    return "parameter_value", float(fallback_idx)


def summarize_curve_with_bands(csv_path: Path) -> Tuple[str, List[Dict[str, float]]]:
    """
    Computes median, 25th percentile (q25), and 75th percentile (q75) across seeds
    for both accuracy and decision margin at each real parameter value.
    Returns (axis_label, summary_rows_sorted_by_x).
    """
    grouped: Dict[Tuple[str, float, int], List[Tuple[int, float]]] = {}
    detected_axis = "parameter_value"

    with csv_path.open("r", newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            pid = row["point_id"]
            p_idx = int(row["point_idx"])
            axis_name, x_val = _parse_axis_and_value(pid, p_idx)
            detected_axis = axis_name
            seed = int(row["seed"])
            corr = 1 if float(row["correct"]) >= 0.5 else 0
            margin = float(row["margin"])
            grouped.setdefault((axis_name, x_val, seed), []).append((corr, margin))

    by_x: Dict[float, List[Tuple[float, float]]] = {}
    for (_, x_val, _), items in grouped.items():
        accs = np.array([x[0] for x in items], dtype=np.float64)
        margins = np.array([x[1] for x in items], dtype=np.float64)
        by_x.setdefault(x_val, []).append((float(np.mean(accs)), float(np.mean(margins))))

    summary_rows: List[Dict[str, float]] = []
    for x_val in sorted(by_x.keys()):
        pairs = by_x[x_val]
        accs = np.array([p[0] for p in pairs], dtype=np.float64)
        margins = np.array([p[1] for p in pairs], dtype=np.float64)
        summary_rows.append(
            {
                "x_val": float(x_val),
                "n_seeds": float(len(pairs)),
                "acc_median": float(np.median(accs)),
                "acc_q25": float(np.percentile(accs, 25)),
                "acc_q75": float(np.percentile(accs, 75)),
                "margin_median": float(np.median(margins)),
                "margin_q25": float(np.percentile(margins, 25)),
                "margin_q75": float(np.percentile(margins, 75)),
            }
        )
    return detected_axis, summary_rows


def compute_per_class_accuracy_from_csv(csv_path: Path) -> Dict[int, float]:
    """Computes per-class accuracy across all rows in a sweep CSV (useful for low-ADC tie bias)."""
    totals: Dict[int, int] = {}
    corrects: Dict[int, int] = {}
    with csv_path.open("r", newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            target = int(row["target"])
            corr = 1 if float(row["correct"]) >= 0.5 else 0
            totals[target] = totals.get(target, 0) + 1
            corrects[target] = corrects.get(target, 0) + corr
    return {
        cls_id: (corrects.get(cls_id, 0) / totals[cls_id]) if totals[cls_id] > 0 else 0.0
        for cls_id in sorted(totals.keys())
    }


def export_slide_pngs(
    sim_csv: Path,
    sim_prov: Path,
    out_dir: Path = Path("results/slides"),
    hw_csv: Optional[Path] = None,
    hw_prov: Optional[Path] = None,
    set_a_marker_x: Optional[float] = None,
    low_adc_csv: Optional[Path] = None,
    prefix: str = "week9_degradation",
) -> List[Path]:
    """
    Exports slide-ready PNG figures:
      1) <prefix>_accuracy_overlay.png (sim vs hardware median + inter-seed band + set-A marker)
      2) <prefix>_margin_overlay.png (decision margin max_val - second_val vs parameter)
      3) <prefix>_calibrated_baseline.png (set-A calibrated baseline summary)
      4) <prefix>_per_class_low_adc.png (per-class accuracy at low ADC resolution to expose tie bias)
    """
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    generated: List[Path] = []

    axis_label, sim_rows = summarize_curve_with_bands(sim_csv)
    hw_rows: Optional[List[Dict[str, float]]] = None
    if hw_csv is not None and Path(hw_csv).exists():
        _, hw_rows = summarize_curve_with_bands(Path(hw_csv))

    sim_meta = json.loads(Path(sim_prov).read_text(encoding="utf-8")) if Path(sim_prov).exists() else {}
    hw_meta = json.loads(Path(hw_prov).read_text(encoding="utf-8")) if hw_prov is not None and Path(hw_prov).exists() else {}

    xs = [r["x_val"] for r in sim_rows]
    sim_acc_med = [r["acc_median"] for r in sim_rows]
    sim_acc_q25 = [r["acc_q25"] for r in sim_rows]
    sim_acc_q75 = [r["acc_q75"] for r in sim_rows]

    # 1. Accuracy overlay PNG
    acc_png = out_path / f"{prefix}_accuracy_overlay.png"
    fig, ax = plt.subplots(figsize=(7.5, 4.5), dpi=300)
    ax.plot(xs, sim_acc_med, marker="o", linewidth=2.0, label="Sim (median)")
    ax.fill_between(xs, sim_acc_q25, sim_acc_q75, alpha=0.25, label="Sim (IQR band)")
    if hw_rows:
        hxs = [r["x_val"] for r in hw_rows]
        hw_med = [r["acc_median"] for r in hw_rows]
        hw_q25 = [r["acc_q25"] for r in hw_rows]
        hw_q75 = [r["acc_q75"] for r in hw_rows]
        ax.plot(hxs, hw_med, marker="s", linestyle="--", linewidth=2.0, label="Hardware (median)")
        ax.fill_between(hxs, hw_q25, hw_q75, alpha=0.20, label="Hardware (IQR band)")
    if set_a_marker_x is not None:
        ax.axvline(set_a_marker_x, color="crimson", linestyle=":", linewidth=1.8, label="Set-A operating point")
    ax.set_title(f"Accuracy Sweep ({axis_label}): {sim_meta.get('parameter_set', 'dualport_fefet_mlc')}")
    ax.set_xlabel(axis_label)
    ax.set_ylabel("Classification Accuracy")
    ax.set_ylim(-0.05, 1.05)
    ax.grid(True, linestyle="--", alpha=0.4)
    ax.legend(loc="best")
    fig.tight_layout()
    fig.savefig(acc_png, dpi=300)
    plt.close(fig)
    generated.append(acc_png)

    # 2. Decision margin overlay PNG
    margin_png = out_path / f"{prefix}_margin_overlay.png"
    fig, ax = plt.subplots(figsize=(7.5, 4.5), dpi=300)
    sim_m_med = [r["margin_median"] for r in sim_rows]
    sim_m_q25 = [r["margin_q25"] for r in sim_rows]
    sim_m_q75 = [r["margin_q75"] for r in sim_rows]
    ax.plot(xs, sim_m_med, marker="o", linewidth=2.0, label="Sim margin (median)")
    ax.fill_between(xs, sim_m_q25, sim_m_q75, alpha=0.25, label="Sim margin (IQR band)")
    if hw_rows:
        hxs = [r["x_val"] for r in hw_rows]
        hw_m_med = [r["margin_median"] for r in hw_rows]
        hw_m_q25 = [r["margin_q25"] for r in hw_rows]
        hw_m_q75 = [r["margin_q75"] for r in hw_rows]
        ax.plot(hxs, hw_m_med, marker="s", linestyle="--", linewidth=2.0, label="Hardware margin (median)")
        ax.fill_between(hxs, hw_m_q25, hw_m_q75, alpha=0.20, label="Hardware margin (IQR band)")
    if set_a_marker_x is not None:
        ax.axvline(set_a_marker_x, color="crimson", linestyle=":", linewidth=1.8, label="Set-A operating point")
    ax.set_title(f"Decision Margin (max_val - second_val) vs {axis_label}")
    ax.set_xlabel(axis_label)
    ax.set_ylabel("Decision Margin")
    ax.grid(True, linestyle="--", alpha=0.4)
    ax.legend(loc="best")
    fig.tight_layout()
    fig.savefig(margin_png, dpi=300)
    plt.close(fig)
    generated.append(margin_png)

    # 3. Calibrated baseline PNG
    base_png = out_path / f"{prefix}_calibrated_baseline.png"
    fig, ax = plt.subplots(figsize=(7.0, 4.2), dpi=300)
    labels = ["Sim Set-A Median"]
    vals = [float(np.median(sim_acc_med)) if sim_acc_med else 0.0]
    if hw_rows:
        labels.append("Hardware Set-A Median")
        vals.append(float(np.median([r["acc_median"] for r in hw_rows])))
    bars = ax.bar(labels, vals, width=0.45)
    ax.set_ylim(0.0, 1.05)
    ax.set_ylabel("Accuracy")
    ax.set_title(
        f"Calibrated Baseline ({sim_meta.get('parameter_set', 'dualport_fefet_mlc')} | "
        f"hw_overlay={bool(hw_rows)} | hw_meta={bool(hw_meta)})"
    )
    for bar, v in zip(bars, vals):
        ax.text(bar.get_x() + bar.get_width() / 2.0, v + 0.02, f"{v:.3f}", ha="center", va="bottom")
    ax.grid(True, axis="y", linestyle="--", alpha=0.4)
    fig.tight_layout()
    fig.savefig(base_png, dpi=300)
    plt.close(fig)
    generated.append(base_png)

    # 4. Per-class accuracy at low ADC resolution (tie-bias check)
    pc_source = low_adc_csv if (low_adc_csv is not None and Path(low_adc_csv).exists()) else sim_csv
    per_cls = compute_per_class_accuracy_from_csv(Path(pc_source))
    if per_cls:
        cls_png = out_path / f"{prefix}_per_class_low_adc.png"
        fig, ax = plt.subplots(figsize=(7.5, 4.2), dpi=300)
        classes = [str(k) for k in sorted(per_cls.keys())]
        accs = [per_cls[int(k)] for k in classes]
        ax.bar(classes, accs, width=0.55)
        ax.set_ylim(0.0, 1.05)
        ax.set_xlabel("Digit Class")
        ax.set_ylabel("Per-Class Accuracy")
        ax.set_title("Per-Class Accuracy (Low-ADC / Tie-Bias Inspection)")
        ax.grid(True, axis="y", linestyle="--", alpha=0.4)
        fig.tight_layout()
        fig.savefig(cls_png, dpi=300)
        plt.close(fig)
        generated.append(cls_png)

    return generated