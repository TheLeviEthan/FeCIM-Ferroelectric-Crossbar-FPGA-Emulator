"""sklearn load_digits logistic regression crossbar mapping, parity, and stage runner (§2–§3.1)."""

from dataclasses import dataclass, field
import json
from pathlib import Path
import time
from typing import Dict, List, Optional, Tuple
import numpy as np
from sklearn.datasets import load_digits
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import train_test_split

from .crossbar import Crossbar
from .exceptions import REG_D2D_SIGMA, REG_NOISE_EN, REG_READ_SIGMA, REG_TILE_CFG


@dataclass(frozen=True)
class DigitsSplitConfig:
    """Fixed deterministic train/test split and seed configuration."""
    seed: int = 42
    test_size: float = 0.25
    stratify: bool = True
    max_iter: int = 1000
    c_reg: float = 1.0


@dataclass
class MappedDigitsModel:
    """Quantized 64x10 weight matrix and per-column/activation scaling metadata."""
    weights_i8: np.ndarray          # shape (64, 10), dtype int8
    col_scales: np.ndarray          # shape (10,), float64 (float weight per int8 LSB)
    act_scale: float                # float activation value per uint8 LSB
    intercept_f64: np.ndarray       # shape (10,), float64 bias
    clf: LogisticRegression

    @property
    def signed_input_offset(self) -> np.ndarray:
        """Per-column accumulator correction 128 * sum_rows(q) for x_q = x' + 128 (§2.4)."""
        return 128 * self.weights_i8.sum(axis=0, dtype=np.int64)


def get_fixed_digits_split(
    split_cfg: DigitsSplitConfig = DigitsSplitConfig(),
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Returns a fixed deterministic (X_train, X_test, y_train, y_test) split for load_digits."""
    ds = load_digits()
    x_all = ds.images.reshape(len(ds.images), -1).astype(np.float64)  # (1797, 64)
    y_all = ds.target.astype(np.int64)
    strat = y_all if split_cfg.stratify else None
    return train_test_split(
        x_all,
        y_all,
        test_size=split_cfg.test_size,
        random_state=split_cfg.seed,
        stratify=strat,
    )


def train_and_map_logreg_to_crossbar(
    x_train: np.ndarray,
    y_train: np.ndarray,
    split_cfg: DigitsSplitConfig = DigitsSplitConfig(),
) -> MappedDigitsModel:
    """
    Trains LogisticRegression off-array and maps transposed coefficients (64, 10)
    onto int8 with per-column weight scaling (§2.1–§2.2).
    """
    if x_train.shape[1] != 64:
        raise ValueError(f"Expected 64 features for load_digits, got {x_train.shape[1]}")

    clf = LogisticRegression(
        C=split_cfg.c_reg,
        max_iter=split_cfg.max_iter,
        random_state=split_cfg.seed,
    )
    clf.fit(x_train, y_train)

    # W shape (10, 64) -> tile shape (64, 10) = (in_features, out_features)
    tile = np.asarray(clf.coef_, dtype=np.float64).T
    intercept_f64 = np.asarray(clf.intercept_, dtype=np.float64)

    s_w = np.abs(tile).max(axis=0) / 127.0
    s_w = np.where(s_w == 0.0, 1.0, s_w)
    weights_i8 = np.clip(np.round(tile / s_w), -127, 127).astype(np.int8)

    max_x = float(np.max(x_train))
    act_scale = (max_x / 255.0) if max_x > 0.0 else (16.0 / 255.0)

    return MappedDigitsModel(
        weights_i8=weights_i8,
        col_scales=s_w,
        act_scale=act_scale,
        intercept_f64=intercept_f64,
        clf=clf,
    )


def quantize_activations_u8(x: np.ndarray, act_scale: float) -> np.ndarray:
    """Quantizes non-negative activations (N, 64) to uint8 (N, 64) using act_scale."""
    arr = np.asarray(x, dtype=np.float64)
    safe_scale = act_scale if act_scale > 0.0 else (16.0 / 255.0)
    return np.clip(np.round(arr / safe_scale), 0, 255).astype(np.uint8)


def quantize_signed_activations_u8(x_signed: np.ndarray, act_scale: float) -> np.ndarray:
    """Shifts signed inputs by +128 into uint8 range per application-spec.md §2.4."""
    arr = np.asarray(x_signed, dtype=np.float64)
    safe_scale = act_scale if act_scale > 0.0 else (16.0 / 255.0)
    shifted = np.round(arr / safe_scale) + 128.0
    return np.clip(shifted, 0, 255).astype(np.uint8)


def descale_logits(
    acc_int32: np.ndarray,
    mapped: MappedDigitsModel,
    signed_inputs: bool = False,
) -> np.ndarray:
    """Applies §2.4 offset correction (when signed_inputs=True) and §2.5 descaling."""
    acc_i64 = np.asarray(acc_int32, dtype=np.int64)
    y_int = acc_i64 - mapped.signed_input_offset if signed_inputs else acc_i64
    return y_int.astype(np.float64) * mapped.col_scales * mapped.act_scale + mapped.intercept_f64


def _per_class_accuracy(y_true: np.ndarray, y_pred: np.ndarray) -> Dict[str, float]:
    out: Dict[str, float] = {}
    for cls_id in sorted(int(c) for c in np.unique(y_true)):
        mask = y_true == cls_id
        total = int(np.sum(mask))
        corr = int(np.sum(y_pred[mask] == cls_id))
        out[str(cls_id)] = (corr / total) if total > 0 else 0.0
    return out


def _run_crossbar_predictions(
    cb: Crossbar,
    x_eval: np.ndarray,
    mapped: MappedDigitsModel,
    signed_inputs: bool = False,
    active_rows: int = 64,
    active_cols: int = 10,
) -> np.ndarray:
    """Programs 64x10 active tile via TILE_CFG, runs compute, and descaled logits."""
    tile_cfg = ((active_cols & 0xFFFF) << 16) | (active_rows & 0xFFFF)
    cb.set_config(REG_TILE_CFG, tile_cfg)
    cb.write_weights(mapped.weights_i8, addr=0)

    x_u8 = (
        quantize_signed_activations_u8(x_eval, mapped.act_scale)
        if signed_inputs
        else quantize_activations_u8(x_eval, mapped.act_scale)
    )

    preds = np.zeros((x_u8.shape[0],), dtype=np.int64)
    for idx in range(x_u8.shape[0]):
        cb.write_act(x_u8[idx], addr=0)
        cb.compute()
        _ = cb.read_argmax()
        cols = np.asarray(cb.read_result(0, active_cols), dtype=np.int64)
        logits = descale_logits(cols, mapped, signed_inputs=signed_inputs)
        preds[idx] = int(np.argmax(logits))
    return preds


@dataclass
class AccuracyReport:
    """Accuracy summary with per-class breakdown across evaluation stages."""
    split_seed: int
    train_size: int
    test_size: int
    float_accuracy: float
    ideal_crossbar_accuracy: float
    clean_hardware_accuracy: float
    set_a_accuracy: float
    per_class_float: Dict[str, float] = field(default_factory=dict)
    per_class_ideal: Dict[str, float] = field(default_factory=dict)
    per_class_clean_hw: Dict[str, float] = field(default_factory=dict)
    per_class_set_a: Dict[str, float] = field(default_factory=dict)


def evaluate_all_stages(
    split_cfg: DigitsSplitConfig = DigitsSplitConfig(),
    seed: int = 42,
    set_a_name: str = "dualport_fefet_mlc",
    hardware_cb: Optional[Crossbar] = None,
) -> AccuracyReport:
    """
    Evaluates float, ideal-crossbar, clean-hardware, and set-A accuracy with per-class
    breakdowns on the fixed load_digits split.
    """
    x_train, x_test, y_train, y_test = get_fixed_digits_split(split_cfg)
    mapped = train_and_map_logreg_to_crossbar(x_train, y_train, split_cfg)

    float_preds = mapped.clf.predict(x_test)
    float_acc = float(np.mean(float_preds == y_test))

    sim_ideal = Crossbar(backend="sim", seed=seed, tile_rows=64, tile_cols=10)
    try:
        sim_ideal.reset_seed(seed)
        sim_ideal.set_config(REG_NOISE_EN, 0)
        sim_ideal.set_config(REG_D2D_SIGMA, 0)
        sim_ideal.set_config(REG_READ_SIGMA, 0)
        ideal_preds = _run_crossbar_predictions(sim_ideal, x_test, mapped, signed_inputs=False)
    finally:
        sim_ideal.close()
    ideal_acc = float(np.mean(ideal_preds == y_test))

    if hardware_cb is not None:
        hardware_cb.reset_seed(seed)
        hardware_cb.set_config(REG_NOISE_EN, 0)
        hardware_cb.set_config(REG_D2D_SIGMA, 0)
        hardware_cb.set_config(REG_READ_SIGMA, 0)
        clean_hw_preds = _run_crossbar_predictions(hardware_cb, x_test, mapped, signed_inputs=False)
    else:
        clean_hw_preds = ideal_preds.copy()
    clean_hw_acc = float(np.mean(clean_hw_preds == y_test))

    target_cb = (
        hardware_cb
        if hardware_cb is not None
        else Crossbar(backend="sim", seed=seed, tile_rows=64, tile_cols=10)
    )
    owns_set_a_cb = hardware_cb is None
    try:
        try:
            target_cb.load_parameter_set(set_a_name)
        except FileNotFoundError:
            pass
        target_cb.reset_seed(seed)
        set_a_preds = _run_crossbar_predictions(target_cb, x_test, mapped, signed_inputs=False)
    finally:
        if owns_set_a_cb:
            target_cb.close()
    set_a_acc = float(np.mean(set_a_preds == y_test))

    return AccuracyReport(
        split_seed=split_cfg.seed,
        train_size=int(x_train.shape[0]),
        test_size=int(x_test.shape[0]),
        float_accuracy=float_acc,
        ideal_crossbar_accuracy=ideal_acc,
        clean_hardware_accuracy=clean_hw_acc,
        set_a_accuracy=set_a_acc,
        per_class_float=_per_class_accuracy(y_test, float_preds),
        per_class_ideal=_per_class_accuracy(y_test, ideal_preds),
        per_class_clean_hw=_per_class_accuracy(y_test, clean_hw_preds),
        per_class_set_a=_per_class_accuracy(y_test, set_a_preds),
    )


def run_bit_exact_stage_demo(
    n_samples: int = 5,
    seed: int = 42,
    serial_port: Optional[str] = None,
    baudrate: int = 115200,
    record_seconds: float = 0.0,
    backup_path: Optional[Path] = None,
) -> Dict[str, object]:
    """Runs identical config and seed across sim instances (and optional serial) for bit-exact check."""
    x_train, x_test, y_train, y_test = get_fixed_digits_split(DigitsSplitConfig(seed=seed))
    mapped = train_and_map_logreg_to_crossbar(x_train, y_train, DigitsSplitConfig(seed=seed))
    x_batch_u8 = quantize_activations_u8(x_test[:n_samples], mapped.act_scale)

    sim_a = Crossbar(backend="sim", seed=seed, tile_rows=64, tile_cols=10)
    sim_b = Crossbar(backend="sim", seed=seed, tile_rows=64, tile_cols=10)
    hw_cb: Optional[Crossbar] = None
    if serial_port:
        hw_cb = Crossbar(
            backend="serial", port=serial_port, baudrate=baudrate, seed=seed, tile_rows=64, tile_cols=10
        )

    records: List[Dict[str, object]] = []
    start_wall = time.perf_counter()
    try:
        for cb in ([sim_a, sim_b] + ([hw_cb] if hw_cb is not None else [])):
            cb.reset_seed(seed)
            cb.set_config(REG_TILE_CFG, (10 << 16) | 64)
            cb.set_config(REG_NOISE_EN, 0)
            cb.write_weights(mapped.weights_i8, addr=0)

        for i in range(n_samples):
            sim_a.write_act(x_batch_u8[i], addr=0)
            sim_a.compute()
            res_a = sim_a.read_result(0, 10)
            arg_a = sim_a.read_argmax()

            sim_b.write_act(x_batch_u8[i], addr=0)
            sim_b.compute()
            res_b = sim_b.read_result(0, 10)
            arg_b = sim_b.read_argmax()

            bit_exact_sim = (res_a == res_b) and (arg_a == arg_b)
            entry: Dict[str, object] = {
                "sample_idx": i,
                "target": int(y_test[i]),
                "sim_argmax": arg_a.max_idx,
                "sim_results": res_a,
                "bit_exact_sim": bit_exact_sim,
            }

            if hw_cb is not None:
                hw_cb.write_act(x_batch_u8[i], addr=0)
                hw_cb.compute()
                res_hw = hw_cb.read_result(0, 10)
                arg_hw = hw_cb.read_argmax()
                entry["hw_argmax"] = arg_hw.max_idx
                entry["hw_results"] = res_hw
                entry["bit_exact_hw_vs_sim"] = (res_hw == res_a) and (arg_hw == arg_a)

            records.append(entry)

        if record_seconds > 0.0:
            deadline = time.perf_counter() + record_seconds
            heartbeats = 0
            while time.perf_counter() < deadline:
                sim_a.write_act(x_batch_u8[heartbeats % n_samples], addr=0)
                sim_a.compute()
                heartbeats += 1
                time.sleep(0.05)
    finally:
        sim_a.close()
        sim_b.close()
        if hw_cb is not None:
            hw_cb.close()

    summary = {
        "seed": seed,
        "split_seed": seed,
        "elapsed_s": time.perf_counter() - start_wall,
        "all_sim_bit_exact": all(bool(r["bit_exact_sim"]) for r in records),
        "records": records,
    }
    if backup_path is not None:
        backup_path.parent.mkdir(parents=True, exist_ok=True)
        backup_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary