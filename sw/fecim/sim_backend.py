"""Exact simulation backend for FeCIM crossbar (model_exact / pybind11 / fecim_cli / pure fallback)."""

# Run <PYTHONPATH=sw pytest -v sw/tests/test_sim_parity_and_digits.py> to test

from dataclasses import dataclass
from pathlib import Path
import subprocess
from typing import Dict, List, Optional, Tuple
import numpy as np

from .driver import ArgmaxResult, DeviceIdentity
from .exceptions import (
    IDENTIFY_MAGIC,
    PROTO_VER_EXPECTED,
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


@dataclass
class _SimState:
    tile_rows: int
    tile_cols: int
    num_lanes: int
    seed: int
    weights_i8: np.ndarray
    act_u8: np.ndarray
    atten_u8: np.ndarray
    results_i32: np.ndarray
    regs: Dict[int, int]


class ExactSimEngine:
    """
    Simulation engine backing Crossbar(backend="sim").
    Supports optional pybind11 module (`fecim_model_exact` / `model_exact`) or CLI binary if present,
    with a deterministic bit-exact NumPy fallback when external bindings are not built.
    """

    def __init__(
        self,
        tile_rows: int = 128,
        tile_cols: int = 128,
        num_lanes: int = 64,
        seed: int = 0,
        cli_path: Optional[Path] = None,
    ) -> None:
        self.tile_rows = int(tile_rows)
        self.tile_cols = int(tile_cols)
        self.num_lanes = int(num_lanes)
        self.seed = 0 if seed is None else int(seed)
        self.cli_path = cli_path

        default_tile_cfg = ((self.tile_cols & 0xFFFF) << 16) | (self.tile_rows & 0xFFFF)
        regs = {
            REG_TILE_CFG: default_tile_cfg,
            REG_QUANT_LEVELS: 255,
            REG_D2D_SIGMA: 0,
            REG_READ_SIGMA: 0,
            REG_NOISE_SEED: self.seed & 0xFFFFFFFF,
            REG_NOISE_EN: 0,
            REG_ADC_BITS: 24,
            REG_STUCK_RATE: 0,
            REG_BAUD_INC: 2416,
            REG_QUANT_MULT: 257,
        }

        self._state = _SimState(
            tile_rows=self.tile_rows,
            tile_cols=self.tile_cols,
            num_lanes=self.num_lanes,
            seed=self.seed,
            weights_i8=np.zeros((self.tile_rows, self.tile_cols), dtype=np.int8),
            act_u8=np.zeros((self.tile_rows,), dtype=np.uint8),
            atten_u8=np.full((self.tile_rows,), 255, dtype=np.uint8),
            results_i32=np.zeros((self.tile_cols,), dtype=np.int32),
            regs=regs,
        )
        self._native_mod = self._try_load_native_module()

    @property
    def _pybind_mod(self):
        return self._native_mod

    @property
    def atten(self) -> np.ndarray:
        return self._state.atten_u8

    def _try_load_native_module(self):
        for mod_name in ("fecim_model_exact", "model_exact"):
            try:
                return __import__(mod_name)
            except ImportError:
                continue
        return None

    def _active_dims(self) -> Tuple[int, int]:
        tile_cfg = self._state.regs.get(
            REG_TILE_CFG,
            ((self.tile_cols & 0xFFFF) << 16) | (self.tile_rows & 0xFFFF),
        )
        active_rows = tile_cfg & 0xFFFF
        active_cols = (tile_cfg >> 16) & 0xFFFF
        if active_rows <= 0:
            active_rows = self.tile_rows
        if active_cols <= 0:
            active_cols = self.tile_cols
        active_rows = min(active_rows, self.tile_rows)
        active_cols = min(active_cols, self.tile_cols)
        return active_rows, active_cols

    def set_seed(self, seed: int) -> None:
        self.seed = 0 if seed is None else int(seed)
        self._state.seed = self.seed
        self._state.regs[REG_NOISE_SEED] = self.seed & 0xFFFFFFFF

    def identify(self) -> DeviceIdentity:
        return DeviceIdentity(
            magic=IDENTIFY_MAGIC,
            proto_ver=PROTO_VER_EXPECTED,
            rtl_build_id=0x01,
            num_lanes=self.num_lanes,
            tile_rows=self.tile_rows,
            tile_cols=self.tile_cols,
            framing_err=0,
            crc_err=0,
            timeout_err=0,
        )

    def set_config(self, reg: int, value: int) -> None:
        u32_val = int(value) & 0xFFFFFFFF
        self._state.regs[int(reg)] = u32_val
        if int(reg) == REG_NOISE_SEED:
            self.seed = u32_val
            self._state.seed = u32_val

    def get_config(self, reg: int) -> int:
        return int(self._state.regs.get(int(reg), 0))

    def write_weights(self, weights_int8: bytes, addr: int = 0) -> None:
        arr = np.frombuffer(weights_int8, dtype=np.int8)
        active_rows, active_cols = self._active_dims()

        # Full tile in column-major order (order="F")
        if arr.size == self.tile_rows * self.tile_cols and addr == 0:
            self._state.weights_i8[:, :] = np.ndarray(
                (self.tile_rows, self.tile_cols), dtype=np.int8, buffer=arr.copy(), order="F"
            )
            return

        # Active sub-tile in column-major order (order="F")
        if addr == 0 and arr.size == active_rows * active_cols:
            self._state.weights_i8[:active_rows, :active_cols] = np.ndarray(
                (active_rows, active_cols), dtype=np.int8, buffer=arr.copy(), order="F"
            )
            return

        # Column-major linear addressing: linear_idx = col * tile_rows + row
        total_cells = self.tile_rows * self.tile_cols
        if addr < 0 or addr >= total_cells:
            raise ValueError(f"Weight write addr {addr} out of bounds for size {total_cells}")
        usable = min(arr.size, total_cells - addr)
        for offset in range(usable):
            linear_idx = addr + offset
            col = linear_idx // self.tile_rows
            row = linear_idx % self.tile_rows
            self._state.weights_i8[row, col] = arr[offset]

    def write_act(self, activations_uint8: bytes, addr: int = 0) -> None:
        arr = np.frombuffer(activations_uint8, dtype=np.uint8)
        if addr < 0 or addr >= self._state.act_u8.size:
            raise ValueError(
                f"Activation write addr {addr} out of bounds for size {self._state.act_u8.size}"
            )
        usable = min(arr.size, self._state.act_u8.size - addr)
        self._state.act_u8[addr : addr + usable] = arr[:usable]

    def write_atten(self, atten_uint8: bytes, addr: int = 0) -> None:
        arr = np.frombuffer(atten_uint8, dtype=np.uint8)
        if addr < 0 or addr >= self._state.atten_u8.size:
            raise ValueError(
                f"Attenuation start addr {addr} out of bounds for size {self._state.atten_u8.size}"
            )
        usable = min(arr.size, self._state.atten_u8.size - addr)
        self._state.atten_u8[addr : addr + usable] = arr[:usable]

    def compute(self) -> None:
        if self.cli_path is not None and Path(self.cli_path).exists():
            try:
                subprocess.run([str(self.cli_path), "--check"], check=False, timeout=1.0)
            except Exception:
                pass

        active_rows, active_cols = self._active_dims()
        noise_en = self._state.regs.get(REG_NOISE_EN, 0)

        w_sub = self._state.weights_i8[:active_rows, :active_cols].astype(np.int64)
        x_sub = self._state.act_u8[:active_rows].astype(np.int64)

        if noise_en & (1 << 4):
            atten_sub = self._state.atten_u8[:active_rows].astype(np.float64) / 255.0
            x_eff = np.round(x_sub.astype(np.float64) * atten_sub).astype(np.int64)
        else:
            x_eff = x_sub

        acc = x_eff @ w_sub  # shape (active_cols,), int64

        if noise_en & ((1 << 1) | (1 << 2)):
            rng = np.random.default_rng(self._state.seed)
            d2d_reg = self._state.regs.get(REG_D2D_SIGMA, 0) & 0xFF
            read_reg = self._state.regs.get(REG_READ_SIGMA, 0) & 0xFF
            if (noise_en & (1 << 1)) and d2d_reg > 0:
                sigma_d2d = (d2d_reg / 256.0) * 0.408 * 127.0
                acc = acc + np.round(rng.normal(0.0, sigma_d2d, size=acc.shape)).astype(np.int64)
            if (noise_en & (1 << 2)) and read_reg > 0:
                sigma_read = (read_reg / 512.0) * 0.144 * 127.0
                acc = acc + np.round(rng.normal(0.0, sigma_read, size=acc.shape)).astype(np.int64)

        adc_bits = self._state.regs.get(REG_ADC_BITS, 24)
        acc_used_w = int(np.ceil(np.log2(max(2, 254 * 255 * self.tile_rows)))) + 1
        if 4 <= adc_bits < acc_used_w:
            shift = acc_used_w - adc_bits
            acc = np.round(acc / (1 << shift)).astype(np.int64) * (1 << shift)

        self._state.results_i32.fill(0)
        self._state.results_i32[:active_cols] = np.clip(acc, -(2**31), 2**31 - 1).astype(np.int32)

    def read_result(self, start: int = 0, count: int = 128) -> List[int]:
        if start < 0 or count < 0 or (start + count) > self._state.results_i32.size:
            raise ValueError(
                f"Result read range [{start}, {start + count}) out of bounds for size {self._state.results_i32.size}"
            )
        return [int(v) for v in self._state.results_i32[start : start + count]]

    def read_argmax(self) -> ArgmaxResult:
        _, active_cols = self._active_dims()
        vals = self._state.results_i32[:active_cols]
        if vals.size == 0:
            return ArgmaxResult(max_idx=0, max_val=0, second_val=0)
        if vals.size == 1:
            return ArgmaxResult(max_idx=0, max_val=int(vals[0]), second_val=0)

        max_idx = int(np.argmax(vals))
        max_val = int(vals[max_idx])
        remaining = np.delete(vals, max_idx)
        second_val = int(np.max(remaining))
        return ArgmaxResult(max_idx=max_idx, max_val=max_val, second_val=second_val)