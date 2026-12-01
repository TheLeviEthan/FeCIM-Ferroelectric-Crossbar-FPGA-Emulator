"""
Tests for 64->32->10 MLP mapping, host ReLU + requantization (§2.3-2.5, §3.2), timing, and backup.

Run to test:
PYTHONPATH=sw pytest -v sw/tests/test_mlp_digits.py
"""

from pathlib import Path
import numpy as np

from fecim.digits_app import DigitsSplitConfig, get_fixed_digits_split
from fecim.mlp_digits_app import (
    requantize_relu_host,
    run_mlp_stage,
    train_and_map_mlp_64_32_10,
)


def test_mlp_shapes_and_requantization():
    x_tr, _, y_tr, _ = get_fixed_digits_split(DigitsSplitConfig(seed=42))
    mapped = train_and_map_mlp_64_32_10(x_tr, y_tr, DigitsSplitConfig(seed=42))
    assert mapped.w1_i8.shape == (64, 32)
    assert mapped.w2_i8.shape == (32, 10)

    h1_mixed = np.array([-5.0, 0.0, 2.5, 10.0], dtype=np.float64)
    u8, s_a2 = requantize_relu_host(h1_mixed)
    assert u8.dtype == np.uint8
    assert u8[0] == 0 and u8[1] == 0 and u8[3] == 255
    assert s_a2 > 0.0


def test_mlp_stage_timing_and_backup(tmp_path: Path):
    backup = tmp_path / "mlp_backup.json"
    res = run_mlp_stage(
        backend="sim",
        seed=42,
        max_eval_samples=25,
        record_seconds=0.05,
        backup_path=backup,
    )
    assert res.float_accuracy >= 0.85
    assert 0.0 <= res.crossbar_accuracy <= 1.0
    assert res.avg_timing is not None
    assert res.avg_timing.total_s > 0.0
    assert backup.exists()