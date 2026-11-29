#!/usr/bin/env python3
"""model/cosim/gen_top_stimulus.py -- request stream for the full-top co-sim (task C5).

Writes the frames `run_top` feeds into fecim_top's UART pin and, in parallel,
into ModelExact. Every well-formed frame is built with the host package's own
encoder (sw/fecim/protocol.py: build_packet), so the Python encoder is tested
against the real RTL parser on every run. Malformed frames (error-path tests)
are built from a correct frame and then damaged, by hand, so the damage is
explicit.

Output format (all little-endian), a flat list of records:

    [tag:1][len:2][data:len]
      'H'  header:  magic:2, proto_ver:1, build_id:1  -- expected IDENTIFY constants,
                    read from rtl/fecim_pkg.sv so a version bump needs no harness edit
      'C'  case:    UTF-8 name; every frame until the next 'C' belongs to it
      'F'  frame:   the exact bytes to transmit, sync byte included

The stream is ordered the way the real driver orders it (host-driver-spec):
write-time settings (quant, D2D, stuck, their enables) BEFORE the weights they
apply to; NOISE_SEED, then CTRL[2] reseed right before every COMPUTE so the
read-noise sequence is reproducible; ATTEN written before an IR compute.

Usage:
    gen_top_stimulus.py [--suite full|ci|clean|protocol|l0|l1|l2|sizes] [--l2 N]

    full      protocol + L0 + every L1 row + L2 (100 random) + four tile sizes
    ci        protocol + a short L0/L1/L2 slice (5 random), a few minutes in CI
    clean     protocol + every clean (NOISE_EN = 0) compute: the part of the
              matrix that needs no Lane B non-ideality RTL
                        [--seed S] [-o stim.bin] [--list]
"""

from __future__ import annotations

import argparse
import pathlib
import random
import re
import struct
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]


def _load_encoder():
    """sw/fecim/protocol.py on its own: Lane D's encoder is the thing under test.
    Loaded by path, not `import fecim`, because the package __init__ pulls in
    pyserial (transport.py), which the co-sim needs no part of."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("fecim_protocol", ROOT / "sw" / "fecim" / "protocol.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


P = _load_encoder()

PKG = (ROOT / "rtl" / "fecim_pkg.sv").read_text(encoding="utf-8")


def pkg_int(name: str) -> int:
    """A parameter or enum value from fecim_pkg.sv: 8'h0C, 16'd2416, 128, 5_000_000."""
    m = re.search(rf"\b{name}\s*=\s*(?:\d+')?([sS]?[hHdDbB]?)([0-9A-Fa-f_]+)", PKG)
    if not m:
        raise SystemExit(f"gen_top_stimulus: {name} not found in fecim_pkg.sv")
    base = {"h": 16, "d": 10, "b": 2, "": 10}[m.group(1).lower().lstrip("s")]
    return int(m.group(2).replace("_", ""), base)


TILE_ROWS = pkg_int("TILE_ROWS")
TILE_COLS = pkg_int("TILE_COLS")
REG = {n: pkg_int("REG_" + n) for n in (
    "CTRL", "TILE_CFG", "QUANT_LEVELS", "D2D_SIGMA", "READ_SIGMA", "NOISE_SEED", "NOISE_EN",
    "ADC_BITS", "STUCK_RATE", "BAUD_INC", "STATUS", "CYCLE_CNT", "QUANT_MULT")}
EN = {"quant": 1, "d2d": 2, "read": 4, "stuck": 8, "ir": 16, "adc": 32}
ALL6 = 63
FAST_BAUD_INC = 32768          # 16 ticks/bit x 2 clocks/tick = 32 clocks per bit, exact
CHUNK = 256                    # protocol.md §4.1


# ---------------------------------------------------------------------------
# Record writer
# ---------------------------------------------------------------------------
class Stream:
    def __init__(self) -> None:
        self.buf = bytearray()
        self.cases: list[str] = []
        self.frames = 0

    def rec(self, tag: bytes, data: bytes) -> None:
        self.buf += tag + struct.pack("<H", len(data)) + data

    def case(self, name: str) -> None:
        self.cases.append(name)
        self.rec(b"C", name.encode())

    def frame(self, raw: bytes) -> None:
        self.frames += 1
        self.rec(b"F", raw)

    # ---- well-formed commands, through the host encoder ----
    def cmd(self, op: int, payload: bytes = b"") -> None:
        self.frame(P.build_packet(op, payload))

    def set(self, reg: str | int, value: int) -> None:
        r = REG[reg] if isinstance(reg, str) else reg
        self.cmd(P.CMD_SET_CONFIG, struct.pack("<BI", r, value & 0xFFFFFFFF))

    def get(self, reg: str | int) -> None:
        r = REG[reg] if isinstance(reg, str) else reg
        self.cmd(P.CMD_GET_CONFIG, struct.pack("<B", r))

    def bulk(self, op: int, addr: int, data: bytes) -> None:
        for off in range(0, len(data), CHUNK):
            self.cmd(op, struct.pack("<H", addr + off) + data[off:off + CHUNK])

    def weights(self, w_cm: list[list[int]], rows: int, cols: int) -> None:
        """Column-major, addr = col*TILE_ROWS + row; one contiguous run per column,
        or the whole region at once when rows == TILE_ROWS."""
        if rows == TILE_ROWS:
            data = bytes((w_cm[c][r] & 0xFF) for c in range(cols) for r in range(rows))
            self.bulk(P.CMD_WRITE_WEIGHTS, 0, data)
        else:
            for c in range(cols):
                self.bulk(P.CMD_WRITE_WEIGHTS, c * TILE_ROWS,
                          bytes((w_cm[c][r] & 0xFF) for r in range(rows)))

    def compute_and_read(self, cols: int, *, status: bool = False) -> None:
        self.set("CTRL", 0x4)                    # reseed right before COMPUTE
        self.cmd(P.CMD_COMPUTE)
        for start in range(0, cols, 128):        # 128 words max per READ_RESULT
            n = min(128, cols - start)
            self.cmd(P.CMD_READ_RESULT, struct.pack("<HH", start, n))
        self.cmd(P.CMD_READ_ARGMAX)
        self.get("CYCLE_CNT")
        if status:
            self.get("STATUS")


def quant_mult(n: int) -> int:
    return round(255 * 256 / (n - 1))


# ---------------------------------------------------------------------------
# Cases
# ---------------------------------------------------------------------------
def configure(s: Stream, rows: int, cols: int, en: int, *, levels=255, d2d=0, read=0,
              seed=0, adc=24, stuck=0) -> None:
    """Every register, every time: a case never depends on the one before it."""
    s.set("TILE_CFG", (cols << 16) | rows)
    s.set("QUANT_LEVELS", levels)
    s.set("QUANT_MULT", quant_mult(levels))
    s.set("D2D_SIGMA", d2d)
    s.set("READ_SIGMA", read)
    s.set("NOISE_SEED", seed)
    s.set("ADC_BITS", adc)
    s.set("STUCK_RATE", stuck)
    s.set("NOISE_EN", en)


def run_case(s: Stream, rng: random.Random, name: str, rows: int, cols: int, en: int,
             n_vec: int = 2, atten: list[int] | None = None, **cfg) -> None:
    s.case(name)
    configure(s, rows, cols, en, **cfg)
    if en & EN["ir"]:
        a = atten or [max(0, min(255, round(256 * (1 - 0.3 * i / TILE_ROWS)))) for i in range(TILE_ROWS)]
        s.bulk(P.CMD_WRITE_ATTEN, 0, bytes(a))
    w = [[rng.randint(-128, 127) for _ in range(rows)] for _ in range(cols)]
    s.weights(w, rows, cols)                     # AFTER the write-time settings
    for v in range(n_vec):                       # one weight load, several inputs
        s.bulk(P.CMD_WRITE_ACT, 0, bytes(rng.randint(0, 255) for _ in range(rows)))
        s.compute_and_read(cols, status=(v == 0))


def protocol_case(s: Stream) -> None:
    """Link bring-up exactly as the driver does it, then every error path."""
    s.case("protocol: identify at reset baud, switch baud, register defaults")
    s.cmd(P.CMD_IDENTIFY)                        # 115200 (BAUD_INC reset value)
    s.set("BAUD_INC", FAST_BAUD_INC)             # the reply comes back at the new rate
    s.cmd(P.CMD_IDENTIFY)
    for r in range(0x00, 0x0D):
        s.get(r)

    s.case("protocol: error paths")
    good = P.build_packet(P.CMD_SET_CONFIG, struct.pack("<BI", REG["D2D_SIGMA"], 7))
    s.frame(good[:-1] + bytes([good[-1] ^ 0x01]))                # bad CRC: ST_CRC_ERR, not applied
    s.get("D2D_SIGMA")                                           # still 0
    s.cmd(0x7E)                                                  # unknown opcode
    s.set("STATUS", 1)                                           # read-only
    s.set("CYCLE_CNT", 1)                                        # read-only
    s.set(0x0D, 1)                                               # unmapped
    s.set(0x10, 1)                                               # reserved range
    s.get(0x0D)
    s.get(0xFF)
    s.cmd(P.CMD_SET_CONFIG, struct.pack("<BH", REG["D2D_SIGMA"], 1))   # wrong length (3)
    s.cmd(P.CMD_GET_CONFIG, b"")                                 # wrong length (0)
    s.cmd(P.CMD_COMPUTE, b"\x00")                                # COMPUTE with a payload
    s.cmd(P.CMD_IDENTIFY, b"\x00\x00")                           # IDENTIFY with a payload
    s.cmd(P.CMD_WRITE_WEIGHTS, b"\x00\x00")                      # bulk with no data (LEN 2)
    s.frame(b"\xA5" + bytes([P.CMD_WRITE_WEIGHTS]) + struct.pack("<H", P.MAX_PAYLOAD + 1))
    #       LEN > MAX_PAYLOAD: rejected at the length field, no payload follows
    s.set("TILE_CFG", (16 << 16) | 16)
    s.cmd(P.CMD_READ_RESULT, struct.pack("<HH", 0, 17))          # past ACTIVE_COLS
    s.cmd(P.CMD_READ_RESULT, struct.pack("<HH", 16, 1))          # starts at ACTIVE_COLS
    s.cmd(P.CMD_READ_RESULT, struct.pack("<HH", 0, 0))           # zero words
    s.cmd(P.CMD_READ_RESULT, struct.pack("<HH", 0xFFFF, 2))      # wraps in 16 bits
    s.cmd(P.CMD_IDENTIFY)                                        # CRC counter now 1
    s.get("STATUS")                                              # last_err latched

    s.case("protocol: register filters and CTRL strobes")
    s.set("QUANT_LEVELS", 8)
    s.set("QUANT_LEVELS", 1)                                     # out of 2..255: ignored
    s.set("QUANT_LEVELS", 256)
    s.get("QUANT_LEVELS")
    s.set("ADC_BITS", 8)
    s.set("ADC_BITS", 3)                                         # out of 4..24: ignored
    s.set("ADC_BITS", 25)
    s.get("ADC_BITS")
    s.set("NOISE_EN", 0xFF)                                      # masked to [5:0]
    s.get("NOISE_EN")
    s.set("STUCK_RATE", 0xFFFFFFFF)                              # masked to [16:0]
    s.get("STUCK_RATE")
    s.set("D2D_SIGMA", 0x1FF)
    s.get("D2D_SIGMA")
    s.set("NOISE_EN", 0)
    s.set("D2D_SIGMA", 0)
    s.set("STUCK_RATE", 0)
    s.set("QUANT_LEVELS", 255)
    s.set("QUANT_MULT", quant_mult(255))
    s.set("ADC_BITS", 24)
    # A chunk with a bad CRC is still streamed into memory (protocol §4.1);
    # the retry overwrites it. Both sides must see the partial write. One
    # active row, so this protocol check does not also depend on activation
    # alignment (the clean suite's job): y[c] = w[0][c] * a[0].
    s.set("TILE_CFG", (4 << 16) | 1)
    s.bulk(P.CMD_WRITE_WEIGHTS, 0, bytes(range(1, 5)) + bytes(TILE_ROWS - 4) + bytes(range(5, 9)))
    bad = P.build_packet(P.CMD_WRITE_WEIGHTS, struct.pack("<H", 0) + bytes([0x80, 0x81, 0x82]))
    s.frame(bad[:-1] + bytes([bad[-1] ^ 0xFF]))                  # CRC error, data already written
    s.bulk(P.CMD_WRITE_ACT, 0, bytes([1, 2, 3, 4]))
    s.compute_and_read(4, status=True)                           # computes with the corrupt chunk
    s.set("CTRL", 0x2)                                           # clear results_valid ...
    s.get("STATUS")
    s.cmd(P.CMD_READ_RESULT, struct.pack("<HH", 0, 4))           # ... the data stays readable
    s.set("CTRL", 0x1)                                           # soft reset: sequencer only
    s.get("STATUS")
    s.get("CYCLE_CNT")
    s.get("TILE_CFG")                                            # registers kept


def argmax_ties(s: Stream, rng: random.Random) -> None:
    """Exact ties (model-verification-design §6.2): random tiles almost never
    tie, so argmax's lowest-index rule and its runner-up (== max on a tie) need
    directed cases: five identical columns from column 0; exactly two tied
    columns (3 and 9); and all weights zero, a tie across every column."""
    def tie_case(name: str, w: list[list[int]]) -> None:
        s.case(name)
        configure(s, 16, 16, 0)
        s.weights(w, 16, 16)
        s.bulk(P.CMD_WRITE_ACT, 0, bytes(rng.randint(1, 255) for _ in range(16)))
        s.compute_and_read(16)
    top = [rng.randint(1, 127) for _ in range(16)]
    tie_case("corner argmax: five columns tied from column 0, 16x16",
             [[(x if c < 5 else x // 2) for x in top] for c in range(16)])
    tie_case("corner argmax: exactly two columns tied (3, 9), 16x16",
             [[(x if c in (3, 9) else x // 2) for x in top] for c in range(16)])
    tie_case("corner argmax: all weights zero, 16x16", [[0] * 16 for _ in range(16)])


def one_hot_rows(s: Stream, rng: random.Random) -> None:
    """§6.2: a one-hot activation at row 127 (the last row must reach the
    accumulator) and at row 0 (the first row against the clear), full height."""
    s.case("corner one-hot activation rows 0 and 127, 128x8")
    configure(s, 128, 8, 0)
    w = [[rng.randint(-128, 127) for _ in range(128)] for _ in range(8)]
    s.weights(w, 128, 8)
    for r in (0, 127):
        x = bytearray(128)
        x[r] = rng.randint(1, 255)
        s.bulk(P.CMD_WRITE_ACT, 0, bytes(x))
        s.compute_and_read(8)


def l0(s: Stream, rng: random.Random) -> None:
    run_case(s, rng, "L0 clean 128x128", 128, 128, 0, n_vec=2)
    argmax_ties(s, rng)
    one_hot_rows(s, rng)


def l1(s: Stream, rng: random.Random, rows: int = 32, cols: int = 32) -> None:
    t = f"{rows}x{cols}"
    for n in (2, 3, 5, 8, 255):
        run_case(s, rng, f"L1 quant N={n} {t}", rows, cols, EN["quant"], levels=n)
    for sg in (0, 8, 32, 255):
        run_case(s, rng, f"L1 d2d sigma={sg} {t}", rows, cols, EN["d2d"], d2d=sg, seed=0xA5A5 + sg)
    for sg in (12, 64, 255):
        run_case(s, rng, f"L1 read sigma={sg} {t}", rows, cols, EN["read"], read=sg, seed=0xBEEF + sg)
    for pct, raw in ((0, 0), (1, 655), (10, 6554)):
        for mode in (0, 1):
            run_case(s, rng, f"L1 stuck {pct}% mode={mode} {t}", rows, cols, EN["stuck"],
                     stuck=(mode << 16) | raw, seed=0x5150 + raw)
    for b in (4, 8, 16, 24):
        run_case(s, rng, f"L1 adc bits={b} {t}", rows, cols, EN["adc"], adc=b)
    run_case(s, rng, f"L1 ir ramp k=0.3 {t}", rows, cols, EN["ir"])


def random_all_six(rng: random.Random) -> dict:
    n = rng.choice([2, 3, 4, 5, 8, 16, 255])
    return dict(levels=n, d2d=rng.randint(0, 255), read=rng.randint(0, 255),
                seed=rng.getrandbits(32), adc=rng.randint(4, 24),
                stuck=(rng.getrandbits(1) << 16) | rng.randint(0, 6554))


def l2(s: Stream, rng: random.Random, n: int) -> None:
    sizes = [(8, 8)] * 5 + [(32, 32)] * 4 + [(48, 48)]           # biased to small tiles
    for i in range(n):
        rows, cols = rng.choice(sizes)
        cfg = random_all_six(rng)
        atten = [rng.randint(128, 255) for _ in range(TILE_ROWS)]
        run_case(s, rng, f"L2 all-six #{i} {rows}x{cols} N={cfg['levels']} d2d={cfg['d2d']} "
                         f"read={cfg['read']} adc={cfg['adc']} stuck=0x{cfg['stuck']:05x}",
                 rows, cols, ALL6, n_vec=1, atten=atten, **cfg)


def sizes(s: Stream, rng: random.Random) -> None:
    for r, c in ((8, 8), (32, 32), (48, 48), (128, 128)):
        run_case(s, rng, f"size clean {r}x{c}", r, c, 0, n_vec=1)
    for r, c in ((8, 8), (32, 32), (48, 48), (128, 128)):
        cfg = random_all_six(rng)
        run_case(s, rng, f"size all-six {r}x{c}", r, c, ALL6, n_vec=1, **cfg)


def build(suite: str, l2_n: int, seed: int) -> Stream:
    rng = random.Random(seed)
    s = Stream()
    s.rec(b"H", struct.pack("<HBB", pkg_int("MAGIC"), pkg_int("PROTO_VER"), pkg_int("BUILD_ID")))
    protocol_case(s)                    # always first: it also switches the baud rate
    if suite in ("full", "l0", "clean"):
        l0(s, rng)
    if suite == "clean":
        for r, c in ((1, 1), (2, 1), (8, 8), (32, 32), (48, 48), (128, 48), (17, 65)):
            run_case(s, rng, f"clean {r}x{c}", r, c, 0, n_vec=2)
    if suite == "ci":
        run_case(s, rng, "L0 clean 32x32", 32, 32, 0)
        run_case(s, rng, "L0 clean 128x48 (two passes)", 128, 48, 0, n_vec=1)
        argmax_ties(s, rng)
        run_case(s, rng, "L1 quant N=8 32x32", 32, 32, EN["quant"], levels=8)
        run_case(s, rng, "L1 read sigma=64 32x32", 32, 32, EN["read"], read=64, seed=7)
        run_case(s, rng, "L1 adc bits=8 32x32", 32, 32, EN["adc"], adc=8)
        l2(s, rng, l2_n)
    if suite in ("full", "l1"):
        l1(s, rng)
    if suite in ("full", "l2"):
        l2(s, rng, l2_n)
    if suite in ("full", "sizes"):
        sizes(s, rng)
    return s


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--suite", default="full",
                    choices=["full", "ci", "clean", "protocol", "l0", "l1", "l2", "sizes"])
    ap.add_argument("--l2", type=int, default=None, help="number of random all-six cases "
                    "(default 100 for full/l2, 5 for ci)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("-o", "--out", default="stim.bin")
    ap.add_argument("--list", action="store_true", help="print the case names")
    a = ap.parse_args()
    n = a.l2 if a.l2 is not None else (5 if a.suite == "ci" else 100)
    s = build(a.suite, n, a.seed)
    pathlib.Path(a.out).write_bytes(bytes(s.buf))
    if a.list:
        print("\n".join(s.cases))
    print(f"gen_top_stimulus: {a.out}: suite {a.suite}, {len(s.cases)} cases, "
          f"{s.frames} frames, {len(s.buf)} bytes")


if __name__ == "__main__":
    main()
