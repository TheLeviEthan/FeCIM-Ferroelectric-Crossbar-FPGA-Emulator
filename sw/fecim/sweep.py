"""Unified sweep runner for sim and serial Crossbar backends (application-spec.md §4)."""

from dataclasses import asdict, dataclass, field
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

from .crossbar import Crossbar
from .exceptions import REG_ADC_BITS, REG_D2D_SIGMA, REG_NOISE_EN, REG_READ_SIGMA, REG_TILE_CFG


@dataclass(frozen=True)
class SweepPoint:
    """Single configuration point in a parameter sweep."""
    point_id: str
    seed: int
    d2d_sigma: int = 0
    read_sigma: int = 0
    adc_bits: int = 24
    noise_en: int = 0
    parameter_set: Optional[str] = None


@dataclass(frozen=True)
class SweepDefinition:
    """Backend-agnostic sweep specification that runs unchanged on sim or serial."""
    name: str
    points: Tuple[SweepPoint, ...]
    tile_rows: int = 64
    tile_cols: int = 10
    default_parameter_set: str = "dualport_fefet_mlc"
    output_dir: Path = Path("results")


@dataclass
class ProvenanceRecord:
    """Provenance metadata written alongside every sweep result (application-spec.md §4.5)."""
    sweep_name: str
    git_hash: str
    build_id: str
    parameter_set: str
    seed: int
    backend: str
    timestamp_utc: float
    total_points: int
    total_samples_per_point: int
    per_class_accuracy: Dict[str, float] = field(default_factory=dict)


def get_git_hash(repo_root: Optional[Path] = None) -> str:
    """Returns current git commit hash (short/full) or 'unknown' if unavailable."""
    cwd = repo_root or Path(__file__).resolve().parents[2]
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=str(cwd),
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        return out or "unknown"
    except Exception:
        return "unknown"


def get_build_id(crossbar: Crossbar, repo_root: Optional[Path] = None) -> str:
    """Resolves BUILD_ID from device IDENTIFY, build artifact metadata, or fallback hash."""
    try:
        ident = crossbar.identify()
        return f"rtl_0x{ident.rtl_build_id:02X}_proto_0x{ident.proto_ver:02X}"
    except Exception:
        pass

    root = repo_root or Path(__file__).resolve().parents[2]
    for candidate in (root / "build" / "BUILD_ID", root / "tb" / "golden" / "build" / "BUILD_ID"):
        if candidate.exists() and candidate.is_file():
            content = candidate.read_text(encoding="utf-8").strip()
            if content:
                return content

    git_h = get_git_hash(root)
    return f"sim_build_{git_h[:12]}"


def _compute_per_class_accuracy(
    class_correct: Dict[int, int],
    class_total: Dict[int, int],
) -> Dict[str, float]:
    acc: Dict[str, float] = {}
    for cls_id in sorted(class_total.keys()):
        tot = class_total[cls_id]
        corr = class_correct.get(cls_id, 0)
        acc[str(cls_id)] = (corr / tot) if tot > 0 else 0.0
    return acc


def _sweep_fingerprint(sweep_def: SweepDefinition) -> str:
    payload = json.dumps(
        {
            "name": sweep_def.name,
            "tile_rows": sweep_def.tile_rows,
            "tile_cols": sweep_def.tile_cols,
            "default_parameter_set": sweep_def.default_parameter_set,
            "points": [asdict(p) for p in sweep_def.points],
        },
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:12]


class SweepRunner:
    """
    Executes a `SweepDefinition` unchanged on `backend='sim'` or `backend='serial'`,
    writing CSV rows + provenance JSON in `results/` and supporting resume after interruption.
    """

    CSV_COLUMNS = [
        "point_idx",
        "point_id",
        "sample_idx",
        "target",
        "pred_idx",
        "max_val",
        "second_val",
        "correct",
        "seed",
        "parameter_set",
        "backend",
    ]

    def __init__(self, crossbar: Crossbar, sweep_def: SweepDefinition) -> None:
        self.crossbar = crossbar
        self.sweep_def = sweep_def
        self.results_dir = Path(sweep_def.output_dir)
        self.results_dir.mkdir(parents=True, exist_ok=True)
        tag = f"{sweep_def.name}_{_sweep_fingerprint(sweep_def)}"
        self.csv_path = self.results_dir / f"{tag}.csv"
        self.provenance_path = self.results_dir / f"{tag}_provenance.json"
        self.checkpoint_path = self.results_dir / f"{tag}_checkpoint.json"

    def _load_completed_keys(self) -> Tuple[set[Tuple[int, int]], Dict[int, int], Dict[int, int]]:
        completed: set[Tuple[int, int]] = set()
        class_correct: Dict[int, int] = {}
        class_total: Dict[int, int] = {}

        if not self.csv_path.exists():
            return completed, class_correct, class_total

        with self.csv_path.open("r", newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                p_idx = int(row["point_idx"])
                s_idx = int(row["sample_idx"])
                target = int(row["target"])
                is_corr = int(row["correct"])
                completed.add((p_idx, s_idx))
                class_total[target] = class_total.get(target, 0) + 1
                if is_corr:
                    class_correct[target] = class_correct.get(target, 0) + 1

        return completed, class_correct, class_total

    def _write_provenance(
        self,
        point: SweepPoint,
        param_set_name: str,
        total_samples: int,
        per_class_acc: Dict[str, float],
        resumed_from_checkpoint: bool,
        completed_samples: int,
    ) -> None:
        prov = {
            "sweep_name": self.sweep_def.name,
            "git_hash": get_git_hash(),
            "build_id": get_build_id(self.crossbar),
            "parameter_set": param_set_name,
            "seed": point.seed,
            "backend": self.crossbar.backend,
            "timestamp_utc": time.time(),
            "total_points": len(self.sweep_def.points),
            "total_samples_per_point": total_samples,
            "completed_samples": completed_samples,
            "resumed_from_checkpoint": resumed_from_checkpoint,
            "active_point_id": point.point_id,
            "per_class_accuracy": per_class_acc,
        }
        self.provenance_path.write_text(json.dumps(prov, indent=2), encoding="utf-8")

    def _write_checkpoint(self, next_point_idx: int, next_sample_idx: int, total_rows: int) -> None:
        ckpt = {
            "sweep_name": self.sweep_def.name,
            "next_point_idx": next_point_idx,
            "next_sample_idx": next_sample_idx,
            "total_rows_written": total_rows,
            "updated_utc": time.time(),
        }
        self.checkpoint_path.write_text(json.dumps(ckpt, indent=2), encoding="utf-8")

    def run(
        self,
        samples_u8: np.ndarray,
        targets: Sequence[int],
        weights_i8: np.ndarray,
        on_sample_hook: Optional[Callable[[int, int], None]] = None,
    ) -> Tuple[Path, Path]:
        """
        Runs the sweep across `samples_u8` of shape `(N_samples, N_rows)` and `targets` of length `N_samples`.
        Reseeds between sweep points (not within a point), uses `READ_ARGMAX`, records per-class
        accuracy, writes CSV + provenance JSON, and resumes from any prior checkpoint/CSV rows.
        """
        x_arr = np.asarray(samples_u8, dtype=np.uint8)
        y_arr = np.asarray(targets, dtype=np.int64)
        if x_arr.ndim != 2 or y_arr.ndim != 1 or x_arr.shape[0] != y_arr.shape[0]:
            raise ValueError(
                f"Expected samples shape (N, R) and targets shape (N,), got {x_arr.shape} and {y_arr.shape}"
            )

        n_samples = int(x_arr.shape[0])
        completed_keys, class_correct, class_total = self._load_completed_keys()
        resumed = len(completed_keys) > 0

        file_exists = self.csv_path.exists() and self.csv_path.stat().st_size > 0
        with self.csv_path.open("a", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=self.CSV_COLUMNS)
            if not file_exists:
                writer.writeheader()
                fh.flush()

            for p_idx, point in enumerate(self.sweep_def.points):
                param_set_name = point.parameter_set or self.sweep_def.default_parameter_set
                try:
                    self.crossbar.load_parameter_set(param_set_name)
                except FileNotFoundError:
                    pass

                # Reseed BETWEEN sweep points only (never inside the per-sample loop)
                self.crossbar.reset_seed(point.seed)
                self.crossbar.set_config(REG_TILE_CFG, ((self.sweep_def.tile_cols & 0xFFFF) << 16) | (self.sweep_def.tile_rows & 0xFFFF))
                self.crossbar.set_config(REG_D2D_SIGMA, point.d2d_sigma)
                self.crossbar.set_config(REG_READ_SIGMA, point.read_sigma)
                self.crossbar.set_config(REG_ADC_BITS, point.adc_bits)
                self.crossbar.set_config(REG_NOISE_EN, point.noise_en)
                self.crossbar.write_weights(weights_i8, addr=0)

                point_has_work = any((p_idx, s_idx) not in completed_keys for s_idx in range(n_samples))
                if not point_has_work:
                    continue

                for s_idx in range(n_samples):
                    if (p_idx, s_idx) in completed_keys:
                        continue

                    if on_sample_hook is not None:
                        on_sample_hook(p_idx, s_idx)

                    self.crossbar.write_act(x_arr[s_idx], addr=0)
                    self.crossbar.compute()
                    argmax_res = self.crossbar.read_argmax()

                    target_cls = int(y_arr[s_idx])
                    pred_idx = int(argmax_res.max_idx)
                    is_correct = 1 if pred_idx == target_cls else 0

                    class_total[target_cls] = class_total.get(target_cls, 0) + 1
                    if is_correct:
                        class_correct[target_cls] = class_correct.get(target_cls, 0) + 1

                    writer.writerow(
                        {
                            "point_idx": p_idx,
                            "point_id": point.point_id,
                            "sample_idx": s_idx,
                            "target": target_cls,
                            "pred_idx": pred_idx,
                            "max_val": int(argmax_res.max_val),
                            "second_val": int(argmax_res.second_val),
                            "correct": is_correct,
                            "seed": point.seed,
                            "parameter_set": param_set_name,
                            "backend": self.crossbar.backend,
                        }
                    )
                    fh.flush()
                    completed_keys.add((p_idx, s_idx))

                    per_class_acc = _compute_per_class_accuracy(class_correct, class_total)
                    self._write_checkpoint(
                        next_point_idx=p_idx,
                        next_sample_idx=s_idx + 1,
                        total_rows=len(completed_keys),
                    )
                    self._write_provenance(
                        point=point,
                        param_set_name=param_set_name,
                        total_samples=n_samples,
                        per_class_acc=per_class_acc,
                        resumed_from_checkpoint=resumed,
                        completed_samples=len(completed_keys),
                    )

        return self.csv_path, self.provenance_path