#!/usr/bin/env python3
"""L4: hardware == model_exact at a matched seed (task C8).

Applies one configuration, weight matrix and activation vector to two FeCIM
devices, runs one COMPUTE on each, and compares every result column, the
READ_ARGMAX record (index, value, runner-up) and CYCLE_CNT, bit for bit.

Both devices are driven by the SAME host code -- fecim.driver.FeCIMDriver,
its encoder, chunking and reply parser -- and differ only at the far end:

    hardware   FeCIMDriver(SerialTransport(port))       the board over the dongle
    reference  FeCIMDriver(PipeTransport(wire model))   model/tools/fecim_wire_model:
                                                        ModelExact behind the board's
                                                        protocol layer (VirtualBoard)
    rtl        FeCIMDriver(PipeTransport(run_top --serve))  the Verilated fecim_top,
                                                        for testing this script before
                                                        a board is available

Why not Crossbar(backend="sim"): on 29 Nov its engine falls back to a float
approximation (numpy Gaussian noise, no quantization or stuck-at, CYCLE_CNT =
rows) because neither fecim_exact_cpp nor fecim_cli exists; L4 needs the
bit-exact model. Proposed fix for Lane D: make backend="sim" this PipeTransport.

Not compared: STATUS (bit 5 is link state; bits 15:8 are tied to 0 in the
current config_regs) and IDENTIFY's error counters -- link-level fields the
model cannot know. BUILD_ID is logged, not compared.

Usage:
    python sw/examples/check_hw_vs_model.py --backend sim             # model vs model: must PASS
    python sw/examples/check_hw_vs_model.py --backend sim --mismatch  # must FAIL with a diff table
    python sw/examples/check_hw_vs_model.py --backend rtl             # Verilated fecim_top vs model
    python sw/examples/check_hw_vs_model.py --port COM6               # the board vs model
    options: --quick (one tile size, 5 random), --seed S, --baud B, --log-dir results/l4

Importable:  check_hw_vs_model(hw, ref, cfg, W, x) -> bool
"""

from __future__ import annotations

import argparse
import datetime as _dt
import os
import pathlib
import random
import select
import shutil
import struct
import subprocess
import sys
from dataclasses import dataclass, field, asdict
from typing import List, Optional, Sequence, TextIO, Tuple

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sw"))

from fecim.driver import FeCIMDriver  # noqa: E402

# Register addresses (protocol.md §6) and NOISE_EN bits.
REG_CTRL, REG_TILE_CFG, REG_QUANT_LEVELS, REG_D2D_SIGMA = 0x00, 0x01, 0x02, 0x03
REG_READ_SIGMA, REG_NOISE_SEED, REG_NOISE_EN, REG_ADC_BITS = 0x04, 0x05, 0x06, 0x07
REG_STUCK_RATE, REG_CYCLE_CNT, REG_QUANT_MULT = 0x08, 0x0B, 0x0C
EN_QUANT, EN_D2D, EN_READ, EN_STUCK, EN_IR, EN_ADC = 1, 2, 4, 8, 16, 32
ALL6 = 63
TILE_ROWS = TILE_COLS = 128


# ---------------------------------------------------------------------------
# Transport: a child process speaking the wire protocol on stdin/stdout
# ---------------------------------------------------------------------------
class PipeTransport:
    """fecim.driver.ByteTransport over a subprocess. read() honours a timeout
    so a silent far end surfaces as the driver's timeout, not a hang."""

    def __init__(self, argv: Sequence[str], timeout: float = 30.0) -> None:
        self.proc = subprocess.Popen(list(argv), stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.timeout = timeout

    def write(self, data: bytes) -> int:
        assert self.proc.stdin is not None
        self.proc.stdin.write(data)
        self.proc.stdin.flush()
        return len(data)

    def read(self, size: int) -> bytes:
        assert self.proc.stdout is not None
        fd = self.proc.stdout.fileno()
        r, _, _ = select.select([fd], [], [], self.timeout)
        return os.read(fd, size) if r else b""

    def set_baudrate(self, baudrate: int) -> None:      # a pipe has no baud rate
        pass

    def reset_input_buffer(self) -> None:
        pass

    def close(self) -> None:
        if self.proc.stdin:
            self.proc.stdin.close()
        self.proc.wait(timeout=10)


def _find(*names: str) -> Optional[pathlib.Path]:
    for n in names:
        p = ROOT / n
        if p.is_file():
            return p
    return None


def open_model() -> FeCIMDriver:
    exe = _find("build/fecim_wire_model", "build/fecim_wire_model.exe", "model/build/fecim_wire_model")
    if exe is None:
        sys.exit("check_hw_vs_model: build the reference first:  "
                 "cmake -S model -B build && cmake --build build --target fecim_wire_model")
    return FeCIMDriver(PipeTransport([str(exe)]))


def open_rtl() -> FeCIMDriver:
    exe = _find("model/cosim/run_top")
    if exe is None:
        sys.exit("check_hw_vs_model: build the RTL side first:  make -C model/cosim run_top")
    return FeCIMDriver(PipeTransport([str(exe), "--serve"], timeout=120.0))


def open_board(port: str) -> FeCIMDriver:
    from fecim.transport import SerialTransport     # pyserial only needed here
    return FeCIMDriver(SerialTransport(port=port, baudrate=115200), retries=3)


# ---------------------------------------------------------------------------
# One case
# ---------------------------------------------------------------------------
@dataclass
class Config:
    name: str
    rows: int = 128
    cols: int = 128
    enables: int = 0
    levels: int = 255
    d2d_sigma: int = 0
    read_sigma: int = 0
    seed: int = 0
    adc_bits: int = 24
    stuck_rate: int = 0              # raw register: [15:0] rate x 65536, [16] stuck value
    atten: Optional[List[int]] = field(default=None, repr=False)


def quant_mult(n: int) -> int:
    return round(255 * 256 / (n - 1))


def apply(dev: FeCIMDriver, cfg: Config, W: Sequence[Sequence[int]], x: Sequence[int]
          ) -> Tuple[List[int], Tuple[int, int, int], int]:
    """Program one device and compute. THE ORDER IS PART OF THE CHECK, and it
    is identical on both sides:
      1. every register, the seed included: quantization, D2D and stuck-at are
         applied by the write path AS WEIGHTS ARE WRITTEN, from the settings in
         force at that moment (D2D and stuck use NOISE_SEED through the cell hash);
      2. the IR table, always written, so neither side relies on its reset state;
      3. the weights, after (1);
      4. the activations;
      5. CTRL[2] reseed immediately before COMPUTE, so the read-noise LFSRs of
         both sides start from lane_seed(NOISE_SEED, l) (mac-array-spec §5.2).
    """
    dev.set_config(REG_TILE_CFG, (cfg.cols << 16) | cfg.rows)
    dev.set_config(REG_QUANT_LEVELS, cfg.levels)
    dev.set_config(REG_QUANT_MULT, quant_mult(cfg.levels))
    dev.set_config(REG_D2D_SIGMA, cfg.d2d_sigma)
    dev.set_config(REG_READ_SIGMA, cfg.read_sigma)
    dev.set_config(REG_ADC_BITS, cfg.adc_bits)
    dev.set_config(REG_STUCK_RATE, cfg.stuck_rate)
    dev.set_config(REG_NOISE_SEED, cfg.seed)
    dev.set_config(REG_NOISE_EN, cfg.enables)
    dev.write_atten(bytes(cfg.atten if cfg.atten is not None else [255] * TILE_ROWS))
    # Column-major, addr = col * TILE_ROWS + row (protocol.md §4.1); one run per column.
    for c in range(cfg.cols):
        dev.write_weights(bytes((W[r][c] & 0xFF) for r in range(cfg.rows)), addr=c * TILE_ROWS)
    dev.write_act(bytes(x[: cfg.rows]))
    dev.set_config(REG_CTRL, 0x4)                    # reseed, then compute
    dev.compute()
    y: List[int] = []
    for start in range(0, cfg.cols, 128):
        y += dev.read_result(start, min(128, cfg.cols - start))
    am = dev.read_argmax()
    return y, (am.max_idx, am.max_val, am.second_val), dev.get_config(REG_CYCLE_CNT)


def expected_cycles(rows: int, cols: int) -> int:
    return ((cols + 63) // 64) * (1 + rows + 3 + 64)


def check_hw_vs_model(hw: FeCIMDriver, ref: FeCIMDriver, cfg: Config,
                      W: Sequence[Sequence[int]], x: Sequence[int],
                      out: TextIO = sys.stdout) -> bool:
    """Same config, weights and inputs into both; True if bit-identical."""
    y_hw, am_hw, cyc_hw = apply(hw, cfg, W, x)
    y_rf, am_rf, cyc_rf = apply(ref, cfg, W, x)
    ok = y_hw == y_rf and am_hw == am_rf and cyc_hw == cyc_rf
    if not ok:
        _diff(cfg, y_hw, y_rf, am_hw, am_rf, cyc_hw, cyc_rf, out)
    return ok


# ---------------------------------------------------------------------------
# The matrix: model-verification-design.md §6.1, "Hardware" column
# ---------------------------------------------------------------------------
def ir_ramp(kappa: float) -> List[int]:
    return [min(255, round(256 * (1 - kappa * i / TILE_ROWS))) for i in range(TILE_ROWS)]


def matrix(rng: random.Random, quick: bool) -> List[Config]:
    t = dict(rows=32, cols=32)
    cases = [Config("L0 clean 128x128", 128, 128)]
    for n in (2, 3, 5, 8, 255):
        cases.append(Config(f"quant N={n} 32x32", enables=EN_QUANT, levels=n, **t))
    for s in (0, 8, 32, 255):
        cases.append(Config(f"d2d sigma={s} 32x32", enables=EN_D2D, d2d_sigma=s, seed=0xA5A5 + s, **t))
    for s in (12, 64, 255):
        cases.append(Config(f"read sigma={s} 32x32", enables=EN_READ, read_sigma=s, seed=0xBEEF + s, **t))
    for pct, raw in ((0, 0), (1, 655), (10, 6554)):
        for mode in (0, 1):
            cases.append(Config(f"stuck {pct}% mode={mode} 32x32", enables=EN_STUCK,
                                stuck_rate=(mode << 16) | raw, seed=0x5150 + raw, **t))
    for b in (4, 8, 16, 24):
        cases.append(Config(f"adc bits={b} 32x32", enables=EN_ADC, adc_bits=b, **t))
    cases.append(Config("ir ramp k=0.3 32x32", enables=EN_IR, atten=ir_ramp(0.3), **t))
    sizes = ((32, 32),) if quick else ((8, 8), (32, 32), (48, 48), (128, 128))
    for r, c in sizes:
        cases.append(Config(f"tile clean {r}x{c}", r, c))
    for i in range(5 if quick else 20):
        r, c = rng.choice(sizes)
        cases.append(Config(
            f"all six #{i} {r}x{c}", r, c, ALL6, levels=rng.choice([2, 3, 4, 5, 8, 16, 255]),
            d2d_sigma=rng.randint(0, 255), read_sigma=rng.randint(0, 255), seed=rng.getrandbits(32),
            adc_bits=rng.randint(4, 24), stuck_rate=(rng.getrandbits(1) << 16) | rng.randint(0, 6554),
            atten=[rng.randint(128, 255) for _ in range(TILE_ROWS)]))
    return cases


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--backend", choices=["sim", "rtl", "board"], default=None,
                    help="device under test: sim (the model again), rtl (Verilated fecim_top), "
                         "board (needs --port)")
    ap.add_argument("--port", help="serial port of the board, e.g. COM6 or /dev/ttyUSB0")
    ap.add_argument("--baud", type=int, default=921600, help="link rate after IDENTIFY (board only)")
    ap.add_argument("--mismatch", action="store_true",
                    help="self-test of this script: perturb the device side (seed + 1, every "
                         "activation inverted); every case must be reported as a mismatch "
                         "with its diff table")
    ap.add_argument("--quick", action="store_true", help="one tile size, 5 random all-six cases")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--log-dir", default=str(ROOT / "results" / "l4"))
    a = ap.parse_args()
    backend = a.backend or ("board" if a.port else "sim")
    if backend == "board" and not a.port:
        ap.error("--backend board needs --port")

    ref = open_model()
    hw = {"sim": open_model, "rtl": open_rtl}.get(backend, lambda: open_board(a.port))()
    ident = hw.identify()
    ref.identify()
    if backend == "board" and a.baud != 115200:
        hw.set_baud(a.baud)

    log_dir = pathlib.Path(a.log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    log_path = log_dir / f"l4_{backend}_{stamp}{'_mismatch' if a.mismatch else ''}.log"
    commit = "unknown"
    if shutil.which("git"):
        try:
            commit = subprocess.run(["git", "-C", str(ROOT), "describe", "--always", "--dirty"],
                                    capture_output=True, text=True, check=True).stdout.strip()
        except subprocess.CalledProcessError:
            pass

    rng = random.Random(a.seed)
    cases = matrix(rng, a.quick)
    passed = 0
    with open(log_path, "w", encoding="utf-8") as log:
        head = (f"L4 check: backend={backend} port={a.port} commit={commit} "
                f"BUILD_ID=0x{ident.rtl_build_id:02X} proto=0x{ident.proto_ver:02X} "
                f"seed={a.seed} mismatch={a.mismatch} cases={len(cases)}")
        for f in (sys.stdout, log):
            print(head, file=f)
        for cfg in cases:
            W = [[rng.randint(-128, 127) for _ in range(cfg.cols)] for _ in range(cfg.rows)]
            x = [rng.randint(0, 255) for _ in range(cfg.rows)]
            hw_cfg, hw_x = cfg, x
            if a.mismatch:
                # Same case, deliberately different device input: the seed
                # moved and every activation inverted (a -> 255 - a). A single
                # small change can legitimately vanish under coarse
                # quantization or a 4-bit ADC (2^20 LSB steps); this cannot.
                # The tile also loses a row, so CYCLE_CNT differs too: with
                # ADC_BITS = 4 on a 32-row tile every column reads 0 whatever
                # the input (full scale is set for 128 rows), and only the
                # cycle count can show the perturbation there.
                hw_cfg = Config(**{**asdict(cfg), "seed": cfg.seed + 1,
                                   "rows": max(1, cfg.rows - 1)})
                hw_x = [v ^ 0xFF for v in x]
            y_hw, am_hw, cyc_hw = apply(hw, hw_cfg, W, hw_x)
            y_rf, am_rf, cyc_rf = apply(ref, cfg, W, x)
            ok = y_hw == y_rf and am_hw == am_rf and cyc_hw == cyc_rf
            line = f"{'ok  ' if ok else 'FAIL'}  {cfg.name:<34} CYCLE_CNT {cyc_hw:>4} (expect {expected_cycles(cfg.rows, cfg.cols)})"
            for f in (sys.stdout, log):
                print(line, file=f)
                if not ok:
                    _diff(cfg, y_hw, y_rf, am_hw, am_rf, cyc_hw, cyc_rf, f)
            passed += ok
        if a.mismatch:   # the self-test passes when NOTHING matched
            ok_all = passed == 0
            tail = (f"SELF-TEST {'PASS' if ok_all else 'FAIL'}: {len(cases) - passed}/{len(cases)} "
                    f"perturbed cases reported as mismatches   log: {log_path}")
        else:
            ok_all = passed == len(cases)
            tail = f"{'PASS' if ok_all else 'FAIL'} {passed}/{len(cases)}   log: {log_path}"
        for f in (sys.stdout, log):
            print(tail, file=f)
    hw.transport.close()
    ref.transport.close()
    return 0 if ok_all else 1


def _diff(cfg, y_hw, y_rf, am_hw, am_rf, cyc_hw, cyc_rf, out) -> None:
    bad = [c for c in range(cfg.cols) if y_hw[c] != y_rf[c]]
    print(f"    {len(bad)} of {cfg.cols} columns differ", file=out)
    if bad:
        print(f"    {'column':>6} {'expected':>12} {'actual':>12} {'difference':>12}", file=out)
        for c in bad[:16]:
            print(f"    {c:>6} {y_rf[c]:>12} {y_hw[c]:>12} {y_hw[c] - y_rf[c]:>12}", file=out)
        if len(bad) > 16:
            print(f"    ... {len(bad) - 16} more", file=out)
    if am_hw != am_rf:
        print(f"    argmax (idx, max, second): expected {am_rf}, actual {am_hw}", file=out)
    if cyc_hw != cyc_rf:
        print(f"    CYCLE_CNT: expected {cyc_rf}, actual {cyc_hw}", file=out)


if __name__ == "__main__":
    sys.exit(main())
