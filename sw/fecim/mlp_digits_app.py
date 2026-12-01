"""
Two-layer 64->32->10 MLP on load_digits with host ReLU, requantization (§2.3-2.5, §3.2), timing, and backup.

Run to Test:
- PYTHONPATH=sw pytest -v sw/tests/test_mlp_digits.py
- PYTHONPATH=sw python3 sw/examples/run_mlp_digits.py --backend sim --seed 42 --record-seconds 30 --backup-out results/mlp_stage_30s.json
"""

from dataclasses import dataclass, field
import json
from pathlib import Path
import time
from typing import Dict, List, Optional, Tuple
import numpy as np
from sklearn.datasets import load_digits
from sklearn.model_selection import train_test_split
from sklearn.neural_network import MLPClassifier

from .crossbar import Crossbar
from .digits_app import DigitsSplitConfig, _per_class_accuracy, get_fixed_digits_split, quantize_activations_u8
from .exceptions import REG_NOISE_EN, REG_TILE_CFG


@dataclass
class MappedTwoLayerMLP:
    """Quantized Layer 1 (64x32) and Layer 2 (32x10) weights, scales, and biases."""
    w1_i8: np.ndarray        # shape (64, 32), int8
    s_w1: np.ndarray         # shape (32,), float64
    b1_f64: np.ndarray       # shape (32,), float64
    s_a1: float              # float64 input activation scale

    w2_i8: np.ndarray        # shape (32, 10), int8
    s_w2: np.ndarray         # shape (10,), float64
    b2_f64: np.ndarray       # shape (10,), float64

    clf: MLPClassifier


@dataclass
class InferenceTimingSplit:
    """Per-inference time split across weight reload, compute, and readout."""
    weight_reload_s: float
    compute_s: float
    readout_s: float

    @property
    def total_s(self) -> float:
        return self.weight_reload_s + self.compute_s + self.readout_s


@dataclass
class MLPStageResult:
    """Evaluation summary and timing split for 64->32->10 MLP."""
    seed: int
    backend: str
    float_accuracy: float
    crossbar_accuracy: float
    per_class_float: Dict[str, float] = field(default_factory=dict)
    per_class_crossbar: Dict[str, float] = field(default_factory=dict)
    avg_timing: Optional[InferenceTimingSplit] = None


def _quantize_colwise_i8(tile_rows_cols: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Maps (rows, cols) float matrix to int8 with per-column scale (§2.2)."""
    s_w = np.abs(tile_rows_cols).max(axis=0) / 127.0
    s_w = np.where(s_w == 0.0, 1.0, s_w)
    q_i8 = np.clip(np.round(tile_rows_cols / s_w), -127, 127).astype(np.int8)
    return q_i8, s_w


def train_and_map_mlp_64_32_10(
    x_train: np.ndarray,
    y_train: np.ndarray,
    split_cfg: DigitsSplitConfig = DigitsSplitConfig(),
) -> MappedTwoLayerMLP:
    """Trains a 64->32->10 MLP off-array and quantizes both layers onto tile dimensions."""
    if x_train.shape[1] != 64:
        raise ValueError(f"Expected 64 input features, got {x_train.shape[1]}")

    clf = MLPClassifier(
        hidden_layer_sizes=(32,),
        activation="relu",
        max_iter=250,
        alpha=1e-3,
        random_state=split_cfg.seed,
    )
    clf.fit(x_train, y_train)

    # coefs_[0] has shape (64, 32); coefs_[1] has shape (32, 10)
    w1_f64 = np.asarray(clf.coefs_[0], dtype=np.float64)
    b1_f64 = np.asarray(clf.intercepts_[0], dtype=np.float64)
    w2_f64 = np.asarray(clf.coefs_[1], dtype=np.float64)
    b2_f64 = np.asarray(clf.intercepts_[1], dtype=np.float64)

    w1_i8, s_w1 = _quantize_colwise_i8(w1_f64)
    w2_i8, s_w2 = _quantize_colwise_i8(w2_f64)

    max_x = float(np.max(x_train))
    s_a1 = (max_x / 255.0) if max_x > 0.0 else (16.0 / 255.0)

    return MappedTwoLayerMLP(
        w1_i8=w1_i8,
        s_w1=s_w1,
        b1_f64=b1_f64,
        s_a1=s_a1,
        w2_i8=w2_i8,
        s_w2=s_w2,
        b2_f64=b2_f64,
        clf=clf,
    )


def requantize_relu_host(h1_float: np.ndarray) -> Tuple[np.ndarray, float]:
    """
    Applies ReLU on host and requantizes non-negative activations to uint8 (§2.3).
    Returns (h1_u8, s_a2).
    """
    h1_relu = np.maximum(0.0, np.asarray(h1_float, dtype=np.float64))
    peak = float(np.max(h1_relu))
    s_a2 = (peak / 255.0) if peak > 0.0 else (1.0 / 255.0)
    h1_u8 = np.clip(np.round(h1_relu / s_a2), 0, 255).astype(np.uint8)
    return h1_u8, s_a2


def _run_sample_sequential_two_layer(
    cb: Crossbar,
    x_sample_u8: np.ndarray,
    mapped: MappedTwoLayerMLP,
) -> Tuple[int, InferenceTimingSplit]:
    """
    Executes 64->32->10 sequentially on the tile with host ReLU + requantization,
    returning (pred_class, timing_split).
    """
    t_reload = 0.0
    t_compute = 0.0
    t_readout = 0.0

    # Layer 1: 64 rows x 32 cols
    t0 = time.perf_counter()
    cb.set_config(REG_TILE_CFG, (32 << 16) | 64)
    cb.write_weights(mapped.w1_i8, addr=0)
    t_reload += time.perf_counter() - t0

    t0 = time.perf_counter()
    cb.write_act(x_sample_u8, addr=0)
    cb.compute()
    t_compute += time.perf_counter() - t0

    t0 = time.perf_counter()
    acc1 = np.asarray(cb.read_result(0, 32), dtype=np.float64)
    t_readout += time.perf_counter() - t0

    h1_float = acc1 * mapped.s_w1 * mapped.s_a1 + mapped.b1_f64
    h1_u8, s_a2 = requantize_relu_host(h1_float)

    # Layer 2: 32 rows x 10 cols
    t0 = time.perf_counter()
    cb.set_config(REG_TILE_CFG, (10 << 16) | 32)
    cb.write_weights(mapped.w2_i8, addr=0)
    t_reload += time.perf_counter() - t0

    t0 = time.perf_counter()
    cb.write_act(h1_u8, addr=0)
    cb.compute()
    t_compute += time.perf_counter() - t0

    t0 = time.perf_counter()
    acc2 = np.asarray(cb.read_result(0, 10), dtype=np.float64)
    t_readout += time.perf_counter() - t0

    logits2 = acc2 * mapped.s_w2 * s_a2 + mapped.b2_f64
    pred_idx = int(np.argmax(logits2))
    return pred_idx, InferenceTimingSplit(
        weight_reload_s=t_reload,
        compute_s=t_compute,
        readout_s=t_readout,
    )


def run_mlp_stage(
    backend: str = "sim",
    port: Optional[str] = None,
    baudrate: int = 115200,
    seed: int = 42,
    max_eval_samples: Optional[int] = None,
    record_seconds: float = 0.0,
    backup_path: Optional[Path] = None,
) -> MLPStageResult:
    """Runs 64->32->10 MLP evaluation, logs timing split, and optionally records 30-s backup."""
    split_cfg = DigitsSplitConfig(seed=seed)
    x_train, x_test, y_train, y_test = get_fixed_digits_split(split_cfg)
    if max_eval_samples is not None:
        x_test = x_test[:max_eval_samples]
        y_test = y_test[:max_eval_samples]

    mapped = train_and_map_mlp_64_32_10(x_train, y_train, split_cfg)
    float_preds = mapped.clf.predict(x_test)
    float_acc = float(np.mean(float_preds == y_test))

    x_test_u8 = quantize_activations_u8(x_test, mapped.s_a1)
    cb = Crossbar(
        backend=backend,
        port=port,
        baudrate=baudrate,
        seed=seed,
        tile_rows=64,
        tile_cols=32,
    )

    preds = np.zeros((x_test.shape[0],), dtype=np.int64)
    timings: List[InferenceTimingSplit] = []
    start_wall = time.perf_counter()
    try:
        cb.reset_seed(seed)
        cb.set_config(REG_NOISE_EN, 0)

        for idx in range(x_test.shape[0]):
            pred_i, t_split = _run_sample_sequential_two_layer(cb, x_test_u8[idx], mapped)
            preds[idx] = pred_i
            timings.append(t_split)

        if record_seconds > 0.0:
            deadline = time.perf_counter() + record_seconds
            step = 0
            while time.perf_counter() < deadline:
                _run_sample_sequential_two_layer(cb, x_test_u8[step % x_test.shape[0]], mapped)
                step += 1
                time.sleep(0.05)
    finally:
        cb.close()

    cb_acc = float(np.mean(preds == y_test))
    avg_t = InferenceTimingSplit(
        weight_reload_s=float(np.mean([t.weight_reload_s for t in timings])),
        compute_s=float(np.mean([t.compute_s for t in timings])),
        readout_s=float(np.mean([t.readout_s for t in timings])),
    )

    summary = MLPStageResult(
        seed=seed,
        backend=backend,
        float_accuracy=float_acc,
        crossbar_accuracy=cb_acc,
        per_class_float=_per_class_accuracy(y_test, float_preds),
        per_class_crossbar=_per_class_accuracy(y_test, preds),
        avg_timing=avg_t,
    )

    if backup_path is not None:
        backup_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "seed": seed,
            "backend": backend,
            "float_accuracy": float_acc,
            "crossbar_accuracy": cb_acc,
            "per_class_crossbar": summary.per_class_crossbar,
            "avg_timing_s": {
                "weight_reload_s": avg_t.weight_reload_s,
                "compute_s": avg_t.compute_s,
                "readout_s": avg_t.readout_s,
                "total_s": avg_t.total_s,
            },
            "elapsed_wall_s": time.perf_counter() - start_wall,
        }
        backup_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    return summary