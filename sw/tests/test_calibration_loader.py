"""Tests for YAML schema validation, QUANT_MULT formula, IR profile, and GET_CONFIG round-trip."""

# Run <PYTHONPATH=sw pytest -v sw/tests/test_calibration_loader.py> to test

from pathlib import Path
import pytest
import yaml

from fecim.calibration import (
    ParameterSetValidationError,
    compute_quant_mult,
    generate_ir_atten_profile,
    load_parameter_set_from_yaml,
)
from fecim.crossbar import Crossbar
from fecim.exceptions import (
    REG_ADC_BITS,
    REG_D2D_SIGMA,
    REG_NOISE_EN,
    REG_NOISE_SEED,
    REG_QUANT_LEVELS,
    REG_QUANT_MULT,
    REG_READ_SIGMA,
    REG_STUCK_RATE,
    REG_TILE_CFG,
)


def test_rejects_unknown_yaml_keys(tmp_path: Path):
    bad_yaml = tmp_path / "bad_set.yaml"
    bad_yaml.write_text(
        yaml.safe_dump(
            {
                "name": "bad_set",
                "quant_levels": 16,
                "unknown_top_key": 123,
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ParameterSetValidationError, match="unknown top-level key"):
        load_parameter_set_from_yaml(bad_yaml)

    bad_ir_yaml = tmp_path / "bad_ir_set.yaml"
    bad_ir_yaml.write_text(
        yaml.safe_dump(
            {
                "name": "bad_ir_set",
                "ir_drop": {"enabled": True, "bogus_param": 0.5},
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ParameterSetValidationError, match="unknown 'ir_drop' key"):
        load_parameter_set_from_yaml(bad_ir_yaml)


def test_quant_mult_matches_rtl_formula():
    for n_levels in (2, 4, 16, 64, 255):
        expected = round(255 * 256 / (n_levels - 1))
        assert compute_quant_mult(n_levels) == expected


def test_ir_profile_generator_matches_formula_and_length():
    profile = generate_ir_atten_profile(
        num_rows=128,
        alpha=0.10,
        beta=0.04,
        min_atten_q0_8=160,
        enabled=True,
    )
    assert len(profile) == 128
    assert all(0 <= v <= 255 for v in profile)
    assert profile[0] == 255
    assert profile[-1] >= 160
    assert profile[0] >= profile[64] >= profile[127]


def test_round_trip_load_parameter_set_and_get_config_every_register():
    xbar = Crossbar(backend="sim", seed=0)
    ps = xbar.load_parameter_set("dualport_fefet_mlc")

    assert ps.name == "dualport_fefet_mlc"
    assert xbar.get_config(REG_TILE_CFG) == ps.tile_cfg_value
    assert xbar.get_config(REG_QUANT_LEVELS) == ps.quant_levels
    assert xbar.get_config(REG_QUANT_MULT) == round(255 * 256 / (ps.quant_levels - 1))
    assert xbar.get_config(REG_D2D_SIGMA) == ps.d2d_sigma
    assert xbar.get_config(REG_READ_SIGMA) == ps.read_sigma
    assert xbar.get_config(REG_NOISE_SEED) == ps.noise_seed
    assert xbar.get_config(REG_NOISE_EN) == ps.noise_en
    assert xbar.get_config(REG_ADC_BITS) == ps.adc_bits
    assert xbar.get_config(REG_STUCK_RATE) == ps.stuck_rate
    assert list(xbar._sim.atten) == generate_ir_atten_profile(
        num_rows=ps.tile_rows,
        alpha=ps.ir_drop.alpha,
        beta=ps.ir_drop.beta,
        min_atten_q0_8=ps.ir_drop.min_atten_q0_8,
        enabled=ps.ir_drop.enabled,
    )
    xbar.close()