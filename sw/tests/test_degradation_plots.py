"""
Tests for >=5-seed degradation sweeps, median/band summary, sim/hw overlay, and slide PNG export.

Run to Test:
PYTHONPATH=sw pytest -v sw/tests/test_degradation_plots.py
"""

from pathlib import Path
import numpy as np

from fecim.crossbar import Crossbar
from fecim.degradation_plots import (
    DEFAULT_FIVE_SEEDS,
    build_single_nonideality_sweep,
    export_slide_pngs,
    summarize_curve_with_bands,
)
from fecim.sweep import SweepRunner


def test_five_seed_sweep_real_axis_and_overlay_png_export(tmp_path: Path):
    assert len(DEFAULT_FIVE_SEEDS) >= 5

    vals = [0, 16, 31]
    sdef = build_single_nonideality_sweep(
        axis_name="d2d_sigma",
        values=vals,
        seeds=DEFAULT_FIVE_SEEDS,
        tile_rows=8,
        tile_cols=4,
        output_dir=tmp_path / "sweeps",
    )
    assert len(sdef.points) == 15

    samples = np.arange(16, dtype=np.uint8).reshape(2, 8)
    targets = [0, 1]
    weights = np.ones((8, 4), dtype=np.int8)

    cb = Crossbar(backend="sim", seed=0, tile_rows=8, tile_cols=4)
    try:
        sim_csv, sim_prov = SweepRunner(cb, sdef).run(samples, targets, weights)
    finally:
        cb.close()

    axis_label, summary = summarize_curve_with_bands(sim_csv)
    assert axis_label == "d2d_sigma"
    assert [r["x_val"] for r in summary] == [0.0, 16.0, 31.0]
    for row in summary:
        assert row["n_seeds"] == 5.0
        assert row["acc_q25"] <= row["acc_median"] <= row["acc_q75"]
        assert row["margin_q25"] <= row["margin_median"] <= row["margin_q75"]

    slides_dir = tmp_path / "slides"
    pngs = export_slide_pngs(
        sim_csv=sim_csv,
        sim_prov=sim_prov,
        out_dir=slides_dir,
        hw_csv=sim_csv,
        hw_prov=sim_prov,
        set_a_marker_x=31.0,
        low_adc_csv=sim_csv,
        prefix="test_overlay",
    )
    assert len(pngs) == 4
    for p in pngs:
        assert p.exists() and p.stat().st_size > 0