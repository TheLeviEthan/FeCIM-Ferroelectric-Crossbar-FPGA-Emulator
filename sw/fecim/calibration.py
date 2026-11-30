"""Device parameter set loading, schema validation, QUANT_MULT, and IR profile generation."""

# Run <PYTHONPATH=sw pytest -v sw/tests/test_calibration_loader.py> to test

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
import yaml

from .exceptions import (
    REG_ADC_BITS,
    REG_BAUD_INC,
    REG_D2D_SIGMA,
    REG_NOISE_EN,
    REG_NOISE_SEED,
    REG_QUANT_LEVELS,
    REG_QUANT_MULT,
    REG_READ_SIGMA,
    REG_STUCK_RATE,
    REG_TILE_CFG,
)

ALLOWED_TOP_LEVEL_KEYS: Set[str] = {
    "name",
    "description",
    "tile_rows",
    "tile_cols",
    "quant_levels",
    "d2d_sigma",
    "read_sigma",
    "noise_seed",
    "noise_en",
    "adc_bits",
    "stuck_rate",
    "baud_inc",
    "ir_drop",
}

ALLOWED_IR_DROP_KEYS: Set[str] = {
    "enabled",
    "alpha",
    "beta",
    "min_atten_q0_8",
}


class ParameterSetValidationError(ValueError):
    """Raised when a parameter set YAML violates schema or range constraints."""


@dataclass(frozen=True)
class IrDropSpec:
    """IR-drop attenuation profile model parameters."""
    enabled: bool = True
    alpha: float = 0.08   # Edge-to-center / row-index attenuation gradient
    beta: float = 0.02    # Quadratic row-index curvature term
    min_atten_q0_8: int = 128


@dataclass(frozen=True)
class ParameterSet:
    """Validated device parameter set."""
    name: str
    tile_rows: int = 128
    tile_cols: int = 128
    quant_levels: int = 255
    d2d_sigma: int = 0
    read_sigma: int = 0
    noise_seed: int = 0
    noise_en: int = 0
    adc_bits: int = 24
    stuck_rate: int = 0
    baud_inc: Optional[int] = None
    ir_drop: IrDropSpec = IrDropSpec()
    description: str = ""

    @property
    def quant_mult(self) -> int:
        """Computes paired Q8.8 QUANT_MULT = round(255 * 256 / (N - 1)) per protocol.md §6.2."""
        return compute_quant_mult(self.quant_levels)

    @property
    def tile_cfg_value(self) -> int:
        return ((self.tile_cols & 0xFFFF) << 16) | (self.tile_rows & 0xFFFF)


def compute_quant_mult(quant_levels: int) -> int:
    """Computes host-side Q8.8 QUANT_MULT = round(255 * 256 / (N - 1)) for N in 2..255."""
    if not isinstance(quant_levels, int) or isinstance(quant_levels, bool):
        raise ParameterSetValidationError("quant_levels must be an integer")
    if not (2 <= quant_levels <= 255):
        raise ParameterSetValidationError(
            f"quant_levels must be in range 2..255, got {quant_levels}"
        )
    return int(round((255 * 256) / (quant_levels - 1)))


def generate_ir_atten_profile(
    num_rows: int = 128,
    alpha: float = 0.08,
    beta: float = 0.02,
    min_atten_q0_8: int = 128,
    enabled: bool = True,
) -> List[int]:
    """
    Generates a `num_rows`-entry Q0.8 attenuation profile (uint8 values in 0..255).
    Row index r normalized to u = r / max(1, num_rows - 1) in [0.0, 1.0]:
      atten_factor = clamp(1.0 - alpha * u - beta * (u ** 2), min_q0_8 / 255.0, 1.0)
      q0_8_val = clamp(round(atten_factor * 255), 0, 255)
    When `enabled` is False, returns all 255s (protocol.md §4.2b default).
    """
    if not isinstance(num_rows, int) or isinstance(num_rows, bool) or num_rows <= 0:
        raise ParameterSetValidationError(f"num_rows must be a positive int, got {num_rows}")
    if not (0 <= min_atten_q0_8 <= 255):
        raise ParameterSetValidationError(
            f"min_atten_q0_8 must be in 0..255, got {min_atten_q0_8}"
        )
    if not enabled:
        return [255] * num_rows

    denom = max(1, num_rows - 1)
    min_factor = min_atten_q0_8 / 255.0
    profile: List[int] = []
    for r in range(num_rows):
        u = r / denom
        factor = 1.0 - float(alpha) * u - float(beta) * (u * u)
        factor = max(min_factor, min(1.0, factor))
        q_val = max(0, min(255, int(round(factor * 255.0))))
        profile.append(q_val)
    return profile


def _check_uint_range(val: Any, name: str, lo: int, hi: int) -> int:
    if not isinstance(val, int) or isinstance(val, bool):
        raise ParameterSetValidationError(f"{name} must be an integer, got {type(val).__name__}")
    if not (lo <= val <= hi):
        raise ParameterSetValidationError(f"{name} out of range [{lo}, {hi}]: got {val}")
    return val


def validate_and_parse_parameter_set(raw_data: Any, source_name: str = "<yaml>") -> ParameterSet:
    """Validates raw YAML mapping and rejects any unknown keys."""
    if not isinstance(raw_data, dict):
        raise ParameterSetValidationError(f"{source_name}: top-level YAML must be a mapping")

    unknown_top = set(raw_data.keys()) - ALLOWED_TOP_LEVEL_KEYS
    if unknown_top:
        raise ParameterSetValidationError(
            f"{source_name}: unknown top-level key(s): {sorted(unknown_top)}"
        )

    if "name" not in raw_data or not isinstance(raw_data["name"], str) or not raw_data["name"].strip():
        raise ParameterSetValidationError(f"{source_name}: 'name' must be a non-empty string")

    desc = raw_data.get("description", "")
    if not isinstance(desc, str):
        raise ParameterSetValidationError(f"{source_name}: 'description' must be a string")

    tile_rows = _check_uint_range(raw_data.get("tile_rows", 128), "tile_rows", 1, 4096)
    tile_cols = _check_uint_range(raw_data.get("tile_cols", 128), "tile_cols", 1, 4096)
    quant_levels = compute_quant_mult_check = _check_uint_range(
        raw_data.get("quant_levels", 255), "quant_levels", 2, 255
    )
    _ = compute_quant_mult(quant_levels_check := quant_levels)

    d2d_sigma = _check_uint_range(raw_data.get("d2d_sigma", 0), "d2d_sigma", 0, 255)
    read_sigma = _check_uint_range(raw_data.get("read_sigma", 0), "read_sigma", 0, 255)
    noise_seed = _check_uint_range(raw_data.get("noise_seed", 0), "noise_seed", 0, 0xFFFFFFFF)
    noise_en = _check_uint_range(raw_data.get("noise_en", 0), "noise_en", 0, 0xFFFFFFFF)
    adc_bits = _check_uint_range(raw_data.get("adc_bits", 24), "adc_bits", 4, 32)
    stuck_rate = _check_uint_range(raw_data.get("stuck_rate", 0), "stuck_rate", 0, 0x1FFFF)

    baud_inc: Optional[int] = None
    if "baud_inc" in raw_data and raw_data["baud_inc"] is not None:
        baud_inc = _check_uint_range(raw_data["baud_inc"], "baud_inc", 1, 0xFFFFFFFF)

    ir_raw = raw_data.get("ir_drop", {})
    if not isinstance(ir_raw, dict):
        raise ParameterSetValidationError(f"{source_name}: 'ir_drop' must be a mapping")
    unknown_ir = set(ir_raw.keys()) - ALLOWED_IR_DROP_KEYS
    if unknown_ir:
        raise ParameterSetValidationError(
            f"{source_name}: unknown 'ir_drop' key(s): {sorted(unknown_ir)}"
        )

    ir_enabled = ir_raw.get("enabled", True)
    if not isinstance(ir_enabled, bool):
        raise ParameterSetValidationError(f"{source_name}: 'ir_drop.enabled' must be a boolean")

    alpha = ir_raw.get("alpha", 0.08)
    beta = ir_raw.get("beta", 0.02)
    if not isinstance(alpha, (int, float)) or isinstance(alpha, bool):
        raise ParameterSetValidationError(f"{source_name}: 'ir_drop.alpha' must be numeric")
    if not isinstance(beta, (int, float)) or isinstance(beta, bool):
        raise ParameterSetValidationError(f"{source_name}: 'ir_drop.beta' must be numeric")

    min_atten = _check_uint_range(
        ir_raw.get("min_atten_q0_8", 128), "ir_drop.min_atten_q0_8", 0, 255
    )

    return ParameterSet(
        name=raw_data["name"].strip(),
        description=desc,
        tile_rows=tile_rows,
        tile_cols=tile_cols,
        quant_levels=quant_levels_check,
        d2d_sigma=d2d_sigma,
        read_sigma=read_sigma,
        noise_seed=noise_seed,
        noise_en=noise_en,
        adc_bits=adc_bits,
        stuck_rate=stuck_rate,
        baud_inc=baud_inc,
        ir_drop=IrDropSpec(
            enabled=ir_enabled,
            alpha=float(alpha),
            beta=float(beta),
            min_atten_q0_8=min_atten,
        ),
    )


def find_parameter_set_file(param_set_name: str, params_dir: Optional[Path] = None) -> Path:
    """Resolves a parameter set name (e.g. 'dualport_fefet_mlc') to a YAML file path."""
    p = Path(param_set_name)
    if p.suffix in (".yaml", ".yml") and p.exists():
        return p

    repo_root = Path(__file__).resolve().parents[2]
    search_dirs = [params_dir] if params_dir is not None else [repo_root / "sw" / "params", repo_root / "params"]

    for base_dir in search_dirs:
        candidates = [
            base_dir / f"{param_set_name}.yaml",
            base_dir / f"{param_set_name}.yml",
            Path(param_set_name) / "params.yaml",
        ]
        for cand in candidates:
            if cand.exists() and cand.is_file():
                return cand

    searched = ", ".join(str(d) for d in search_dirs)
    raise FileNotFoundError(
        f"Parameter set {param_set_name!r} not found in: {searched}"
    )


def load_parameter_set_from_yaml(yaml_path: Path) -> ParameterSet:
    """Loads and validates a parameter set from a YAML file."""
    with yaml_path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    return validate_and_parse_parameter_set(raw, source_name=str(yaml_path))


def apply_parameter_set(crossbar: Any, param_set: ParameterSet) -> Dict[int, int]:
    """
    Issues SET_CONFIG for all configurable registers (including paired QUANT_LEVELS
    and QUANT_MULT) and generates + writes the IR attenuation profile via WRITE_ATTEN.
    Returns a map of {reg_addr: written_value} for round-trip verification.
    """
    written_regs: Dict[int, int] = {}

    def _write_reg(reg: int, val: int) -> None:
        u32_val = int(val) & 0xFFFFFFFF
        crossbar.set_config(reg, u32_val)
        written_regs[reg] = u32_val

    _write_reg(REG_TILE_CFG, param_set.tile_cfg_value)
    _write_reg(REG_QUANT_LEVELS, param_set.quant_levels)
    _write_reg(REG_QUANT_MULT, param_set.quant_mult)
    _write_reg(REG_D2D_SIGMA, param_set.d2d_sigma)
    _write_reg(REG_READ_SIGMA, param_set.read_sigma)
    _write_reg(REG_NOISE_SEED, param_set.noise_seed)
    _write_reg(REG_NOISE_EN, param_set.noise_en)
    _write_reg(REG_ADC_BITS, param_set.adc_bits)
    _write_reg(REG_STUCK_RATE, param_set.stuck_rate)
    if param_set.baud_inc is not None:
        _write_reg(REG_BAUD_INC, param_set.baud_inc)

    atten_profile = generate_ir_atten_profile(
        num_rows=param_set.tile_rows,
        alpha=param_set.ir_drop.alpha,
        beta=param_set.ir_drop.beta,
        min_atten_q0_8=param_set.ir_drop.min_atten_q0_8,
        enabled=param_set.ir_drop.enabled,
    )
    crossbar.write_atten(atten_profile, addr=0)
    return written_regs