#!/usr/bin/env python3
"""L3 statistical validation against parameter set A (task C9).

L0-L2 and L4 ask "is the implementation correct?" and are exact. L3 asks
"does what we implemented behave like the published device?" -- a calibration
question, answered statistically. Keep the two apart: an L2 failure is an RTL
bug, an L3 failure is a calibration problem.

Method: program the emulated array with set A's calibrated registers, read
back what was actually STORED through the normal result path (one-hot
activation: with every read-time effect off and x = e_r, result[c] =
w_stored[r][c] exactly), and compare the measured statistics with the values
expected from the paper, converted to its units (dV_th = dw x MW / 255).

Pass criteria are fixed in CRITERIA below and written to the summary BEFORE
any measurement is taken.

Backend: the bit-exact model through the real host driver and wire protocol
(model/tools/fecim_wire_model, the same reference as the L4 check), or a board
with --port. Crossbar(backend="sim") is not used: on 29 Nov its engine is a
float approximation, not model_exact (see check_hw_vs_model.py).

Usage:
    python sw/examples/l3_validation.py [--port COM6] [--out results/l3] [--seeds 10]
Requires numpy and pyyaml; matplotlib for the histograms (skipped if absent).
"""

from __future__ import annotations

import argparse
import csv
import datetime as _dt
import json
import math
import pathlib
import platform
import subprocess
import sys
from typing import Dict, List

import numpy as np
import yaml

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import check_hw_vs_model as l4  # noqa: E402  (transport, register map, open_model)

PARAM_SET = ROOT / "sw" / "fecim" / "parameter_sets" / "dualport_fefet_mlc.yaml"
R, C = 128, 128

# --------------------------------------------------------------------------
# Pass criteria, fixed before running (design: device-model.md §9, C9 task).
# --------------------------------------------------------------------------
CRITERIA = [
    ("levels",        "Level count, quant only N = 8, all 256 values written",
     "exactly 8 distinct stored values; every step within 1 LSB of 255/7 = 36.43"),
    ("d2d_sigma",     "D2D spread, D2D only, D2D_SIGMA = 18, value 0 in all 16,384 cells",
     "sigma within 3 % of the paper's 78.75 mV (the register realizes 77.8 mV)"),
    ("d2d_mean_phys", "D2D mean, same data, against the PHYSICAL target",
     "mean within +/-0.2 LSB of 0"),
    ("d2d_mean_spec", "D2D mean, same data, against the SPEC'S ARITHMETIC",
     "mean within +/-0.2 LSB of the -0.51 LSB the floor shift predicts"),
    ("d2d_bound",     "D2D shape, same data",
     "no sample outside the triangular bound -18 .. +17 LSB"),
    ("stuck",         "Stuck fraction, stuck only, 1 %, 5 %, 10 %, both modes, value 50 everywhere",
     "within 3 binomial standard errors of STUCK_RATE / 65536"),
    ("read_sigma",    "Read-noise sigma, read only, READ_SIGMA 12 and 64, 1000 repeats, no reseed",
     "sample sigma within 5 % of 0.1443 x READ_SIGMA LSB"),
    ("seeds",         "Seed-to-seed spread of the D2D sigma, 10 random 32-bit seeds, full tile",
     "reported as a range (the plot band) with the number of distinct populations; no pass criterion"),
]


def set_a_registers() -> Dict[str, int]:
    """Set A, raw YAML -> registers, exactly as device-model.md §7.1 shows it."""
    p = yaml.safe_load(PARAM_SET.read_text(encoding="utf-8"))
    mw, n, s = p["memory_window_v"], p["quant_levels"], p["sigma_vth_mv"] / 1000.0
    return {"MW_V": mw, "SIGMA_VTH_MV": p["sigma_vth_mv"], "QUANT_LEVELS": n,
            "QUANT_MULT": round(255 * 256 / (n - 1)), "D2D_SIGMA": round(2.450 * 255 * s / mw)}


def program(dev, *, rows: int, cols: int, enables: int, W: np.ndarray, levels: int = 255,
            d2d: int = 0, read: int = 0, stuck: int = 0, seed: int = 0) -> None:
    """Write-time settings, THEN the weights (the write path applies them then)."""
    dev.set_config(l4.REG_TILE_CFG, (cols << 16) | rows)
    dev.set_config(l4.REG_QUANT_LEVELS, levels)
    dev.set_config(l4.REG_QUANT_MULT, l4.quant_mult(levels))
    dev.set_config(l4.REG_D2D_SIGMA, d2d)
    dev.set_config(l4.REG_READ_SIGMA, read)
    dev.set_config(l4.REG_ADC_BITS, 24)
    dev.set_config(l4.REG_STUCK_RATE, stuck)
    dev.set_config(l4.REG_NOISE_SEED, seed)
    dev.set_config(l4.REG_NOISE_EN, enables)
    for c in range(cols):
        dev.write_weights(bytes(int(v) & 0xFF for v in W[:rows, c]), addr=c * R)


def read_back(dev, rows: int, cols: int) -> np.ndarray:
    """Stored weights through the result path: x = e_r gives row r exactly.
    The caller must have every READ-time effect off (read, IR, ADC)."""
    en = dev.get_config(l4.REG_NOISE_EN)
    dev.set_config(l4.REG_NOISE_EN, en & (l4.EN_QUANT | l4.EN_D2D | l4.EN_STUCK))
    out = np.zeros((rows, cols), dtype=np.int64)
    for r in range(rows):
        x = bytearray(rows)
        x[r] = 1
        dev.write_act(bytes(x))
        dev.compute()
        y: List[int] = []
        for start in range(0, cols, 128):
            y += dev.read_result(start, min(128, cols - start))
        out[r] = y
    dev.set_config(l4.REG_NOISE_EN, en)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", help="measure a board instead of the model")
    ap.add_argument("--out", default=str(ROOT / "results" / "l3"))
    ap.add_argument("--seeds", type=int, default=10)
    ap.add_argument("--repeats", type=int, default=1000)
    a = ap.parse_args()
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    backend = f"board {a.port}" if a.port else "model_exact (fecim_wire_model via FeCIMDriver)"
    dev = l4.open_board(a.port) if a.port else l4.open_model()
    ident = dev.identify()
    regs = set_a_registers()
    mw = regs["MW_V"]
    to_mv = lambda lsb: lsb * mw / 255.0 * 1000.0          # noqa: E731

    print("L3 pass criteria (fixed before measuring):")
    for key, what, crit in CRITERIA:
        print(f"  {key:<14} {what}\n  {'':<14}   -> {crit}")
    print(f"set A registers from {PARAM_SET.name}: {regs}\n")

    rows_csv: List[dict] = []
    def record(check, setting, n, measured, expected, unit, criterion, passed, note=""):
        rows_csv.append(dict(check=check, setting=setting, n=n, measured=measured, expected=expected,
                             unit=unit, criterion=criterion, result=passed, note=note))
        tag = {True: "PASS", False: "FAIL", None: "info"}[passed]
        print(f"  {tag:<5} {check:<14} {setting:<34} measured {measured:<14} expected {expected:<14} {unit}")

    hist = {}

    # ---- 1. level count -----------------------------------------------------
    W = np.zeros((R, C), dtype=np.int64)
    W[:, 0] = np.arange(-128, 0)                 # 256 distinct ideal values in 2 columns
    W[:, 1] = np.arange(0, 128)
    program(dev, rows=R, cols=2, enables=l4.EN_QUANT, W=W, levels=regs["QUANT_LEVELS"])
    st = read_back(dev, R, 2)
    lv = sorted(set(int(v) for v in st.ravel()))
    steps = np.diff(lv)
    ok = len(lv) == 8 and bool(np.all(np.abs(steps - 255 / 7) <= 1.0))
    record("levels", "N=8, all 256 inputs", 256, f"{len(lv)} levels", "8 levels", "count",
           CRITERIA[0][2], ok, f"levels {lv}; steps {steps.tolist()}")

    # ---- 2. D2D spread, shape, mean (set A) -----------------------------------
    def d2d_samples(seed: int, value: int = 0) -> np.ndarray:
        program(dev, rows=R, cols=C, enables=l4.EN_D2D, W=np.full((R, C), value),
                d2d=regs["D2D_SIGMA"], seed=seed)
        return read_back(dev, R, C).ravel() - value

    s0 = d2d_samples(0x5EED)
    hist["d2d"] = s0
    sig_ih9 = math.sqrt(2 * (256 ** 2 - 1) / 12)
    sig_reg = sig_ih9 * regs["D2D_SIGMA"] / 256
    sd = float(s0.std(ddof=1))
    record("d2d_sigma", f"D2D_SIGMA={regs['D2D_SIGMA']}, value 0", s0.size,
           f"{to_mv(sd):.2f} mV", f"{regs['SIGMA_VTH_MV']} mV", "mV",
           CRITERIA[1][2], abs(to_mv(sd) / regs["SIGMA_VTH_MV"] - 1) <= 0.03,
           f"{sd:.3f} LSB; register realizes {sig_reg:.3f} LSB = {to_mv(sig_reg):.2f} mV")
    mean = float(s0.mean())
    record("d2d_mean_phys", "same data", s0.size, f"{mean:+.3f} LSB", "0 LSB", "LSB",
           CRITERIA[2][2], abs(mean) <= 0.2,
           "known: floor in (ih9 * D2D_SIGMA) >> 8 (write-path-spec §5.2); decision pending, Lanes B+C")
    record("d2d_mean_spec", "same data", s0.size, f"{mean:+.3f} LSB", "-0.51 LSB", "LSB",
           CRITERIA[3][2], abs(mean + 0.51) <= 0.2)
    lo, hi = int(s0.min()), int(s0.max())
    record("d2d_bound", "same data", s0.size, f"[{lo}, {hi}]", "[-18, +17]", "LSB",
           CRITERIA[4][2], lo >= -18 and hi <= 17)

    # saturation: the same sigma near the rail clips one tail (a real model property)
    sat = d2d_samples(0x5EED, value=120)
    hist["d2d_sat"] = sat
    record("d2d_saturation", "value +120 (clipped at +127)", sat.size,
           f"{to_mv(float(sat.std(ddof=1))):.2f} mV", "< value-0 sigma", "mV",
           "information: clipping shrinks the measured sigma", None,
           f"upper tail clipped at +7 LSB; {float((sat == 7).mean()) * 100:.1f} % of cells at the rail")

    # ---- 3. stuck fraction ------------------------------------------------------
    for pct, raw in ((1, 655), (5, 3277), (10, 6554)):
        for mode in (0, 1):
            program(dev, rows=R, cols=C, enables=l4.EN_STUCK, W=np.full((R, C), 50),
                    stuck=(mode << 16) | raw, seed=0x5150 + raw)
            st = read_back(dev, R, C)
            frac = float((st != 50).mean())
            p = raw / 65536
            se = math.sqrt(p * (1 - p) / st.size)
            rail = "0" if mode == 0 else "+/-127"
            stuck_vals = set(int(v) for v in st.ravel() if v != 50)
            record("stuck", f"{pct}% mode {mode} (stuck at {rail})", st.size, f"{frac * 100:.3f} %",
                   f"{p * 100:.3f} %", "% of cells", CRITERIA[5][2], abs(frac - p) <= 3 * se,
                   f"3 SE = {3 * se * 100:.3f} %; stuck values seen {sorted(stuck_vals)}")

    # ---- 4. read-noise sigma ---------------------------------------------------
    for rs in (12, 64):
        program(dev, rows=1, cols=C, enables=l4.EN_READ, W=np.zeros((R, C)), read=rs, seed=0xBEEF)
        dev.write_act(bytes([1]))
        dev.set_config(l4.REG_CTRL, 0x4)                  # reseed ONCE, then never again
        samples = []
        for _ in range(a.repeats):
            dev.compute()
            samples += dev.read_result(0, C)
        s = np.asarray(samples, dtype=np.int64)
        hist[f"read{rs}"] = s
        target = 0.1443 * rs
        sd = float(s.std(ddof=1))
        record("read_sigma", f"READ_SIGMA={rs}", s.size, f"{sd:.3f} LSB", f"{target:.3f} LSB", "LSB",
               CRITERIA[6][2], abs(sd / target - 1) <= 0.05,
               f"= {to_mv(sd):.2f} mV at set A's MW; mean {s.mean():+.3f} LSB (floor bias, see read_noise README)")

    # ---- 5. seed-to-seed spread of the D2D sigma ----------------------------
    # The cell hash is cell_hash16(addr ^ seed16). A full tile uses every
    # 14-bit address, so XOR-ing a seed only PERMUTES the cells inside one of
    # four cosets: only bits 15:14 of the hash seed change the population. The
    # D2D histogram (and the stuck count) of a full tile therefore takes at
    # most 4 values over all 2^32 seeds -- shown here, not hidden.
    seed_rng = np.random.default_rng(0xC9)
    seeds = [int(v) for v in seed_rng.integers(0, 2 ** 32, size=a.seeds, dtype=np.uint64)]
    pops, sds = {}, []
    for sd_seed in seeds:
        smp = d2d_samples(sd_seed)
        sds.append(float(smp.std(ddof=1)))
        pops.setdefault(tuple(np.bincount(smp + 18, minlength=36)), []).append(sd_seed)
    record("seeds", f"D2D_SIGMA=18, {a.seeds} random seeds", a.seeds * R * C,
           f"{to_mv(min(sds)):.2f}-{to_mv(max(sds)):.2f} mV", "band", "mV", CRITERIA[7][2], None,
           f"LSB {min(sds):.3f}-{max(sds):.3f}; {len(pops)} distinct populations among {a.seeds} seeds "
           f"(at most 4 possible on a full tile: only hash-seed bits 15:14 change the multiset)")

    dev.transport.close()

    # ---- outputs ----------------------------------------------------------------
    with open(out / "l3_measurements.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows_csv[0].keys()))
        w.writeheader()
        w.writerows(rows_csv)
    try:
        commit = subprocess.run(["git", "-C", str(ROOT), "describe", "--always", "--dirty"],
                                capture_output=True, text=True).stdout.strip() or "unknown"
    except OSError:
        commit = "unknown"
    import importlib.util as _iu
    drv_file = _iu.find_spec("fecim.driver").origin if _iu.find_spec("fecim.driver") else "?"
    prov = {"task": "C9 L3 statistical validation", "parameter_set": "dualport_fefet_mlc",
            "host_driver": str(pathlib.Path(drv_file).relative_to(ROOT)) if drv_file != "?" and
                           pathlib.Path(drv_file).is_relative_to(ROOT) else drv_file,
            "source": yaml.safe_load(PARAM_SET.read_text(encoding="utf-8"))["source"],
            "registers": regs, "backend": backend, "build_id": ident.rtl_build_id,
            "commit": commit, "seeds": {"d2d": "0x5EED", "seed_band": f"0x1000..0x{0x1000 + a.seeds - 1:X}",
                                         "stuck": "0x5150 + rate", "read": "0xBEEF"},
            "repeats": a.repeats, "date": _dt.datetime.now().isoformat(timespec="seconds"),
            "python": platform.python_version()}
    (out / "l3_provenance.json").write_text(json.dumps(prov, indent=2) + "\n", encoding="utf-8")
    _plots(out, hist, regs, sig_reg)
    _summary(out, rows_csv, prov)
    failed = [r for r in rows_csv if r["result"] is False]
    print(f"\n{len(rows_csv)} measurements, {sum(r['result'] is True for r in rows_csv)} pass, "
          f"{len(failed)} fail, {sum(r['result'] is None for r in rows_csv)} informational -> {out}")
    return 1 if failed else 0


def _plots(out: pathlib.Path, hist: dict, regs: dict, sig_reg: float) -> None:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("  (matplotlib not installed: histograms skipped)")
        return
    # D2D vs the triangular law the hash construction implies
    s = hist["d2d"]
    k = regs["D2D_SIGMA"]
    support = np.arange(-18, 18)
    ih = np.arange(-255, 256)
    pdf_ih = (256 - np.abs(ih)) / 65536.0                 # sum of two uniform bytes
    pred = np.array([pdf_ih[(ih * k) >> 8 == v].sum() for v in support])
    fig, ax = plt.subplots(figsize=(7, 4))
    ax.bar(support, np.bincount(s - support[0], minlength=len(support))[: len(support)] / s.size,
           width=0.9, label=f"measured, n = {s.size}")
    ax.plot(support, pred, "k.-", label="predicted (triangular, floor)")
    ax.set(xlabel="stored - programmed weight [LSB]", ylabel="fraction of cells",
           title=f"D2D, set A: D2D_SIGMA = {k} (sigma {sig_reg:.2f} LSB = "
                 f"{sig_reg * regs['MW_V'] / 255 * 1000:.1f} mV)")
    ax.legend()
    fig.tight_layout()
    fig.savefig(out / "hist_d2d_setA.png", dpi=120)
    plt.close(fig)
    # saturation
    s = hist["d2d_sat"]
    fig, ax = plt.subplots(figsize=(7, 4))
    ax.hist(s, bins=np.arange(-18.5, 18.5), label="programmed +120")
    ax.hist(hist["d2d"], bins=np.arange(-18.5, 18.5), histtype="step", color="k", label="programmed 0")
    ax.set(xlabel="stored - programmed [LSB]", ylabel="cells", title="D2D near the rail: one tail clipped at +127")
    ax.legend()
    fig.tight_layout()
    fig.savefig(out / "hist_d2d_saturation.png", dpi=120)
    plt.close(fig)
    # read noise vs a Gaussian of the target sigma
    for key in [k for k in hist if k.startswith("read")]:
        rs = int(key[4:])
        s = hist[key]
        tgt = 0.1443 * rs
        edges = np.arange(s.min() - 0.5, s.max() + 1.5)
        fig, ax = plt.subplots(figsize=(7, 4))
        ax.hist(s, bins=edges, density=True, label=f"measured, n = {s.size}, sd {s.std():.2f}")
        xs = np.linspace(edges[0], edges[-1], 400)
        ax.plot(xs, np.exp(-0.5 * (xs / tgt) ** 2) / (tgt * math.sqrt(2 * math.pi)), "k",
                label=f"N(0, {tgt:.2f}) target")
        ax.set(xlabel="read noise [LSB]", ylabel="density", title=f"Read noise, READ_SIGMA = {rs}")
        ax.legend()
        fig.tight_layout()
        fig.savefig(out / f"hist_read_sigma{rs}.png", dpi=120)
        plt.close(fig)


def _summary(out: pathlib.Path, rows: List[dict], prov: dict) -> None:
    L = ["# L3 statistical validation: parameter set A", "",
         "This is a **statistical** check of calibration, not an exact check of implementation. "
         "It's kept apart from L0–L2 and L4 on purpose: an L2 failure would be an RTL bug, an L3 "
         "failure a calibration problem.", "",
         "Set A is **TCAD-simulated** (Chatterjee et al., IEEE TED 2022). Reproducing its σ shows "
         "fidelity to that paper, not to silicon.", "",
         f"Backend: {prov['backend']}, commit `{prov['commit']}`, BUILD_ID 0x{prov['build_id']:02X}, "
         f"{prov['date']}. Registers from `dualport_fefet_mlc.yaml`: QUANT_LEVELS "
         f"{prov['registers']['QUANT_LEVELS']}, QUANT_MULT {prov['registers']['QUANT_MULT']}, "
         f"D2D_SIGMA {prov['registers']['D2D_SIGMA']}.", "",
         "## Criteria (fixed before measuring)", "", "| Check | Measurement | Pass if |", "|---|---|---|"]
    L += [f"| `{k}` | {w} | {c} |" for k, w, c in CRITERIA]
    L += ["", "## Results", "", "| Check | Setting | n | Measured | Expected | Result | Note |",
          "|---|---|---|---|---|---|---|"]
    for r in rows:
        res = {True: "**pass**", False: "**FAIL**", None: "info"}[r["result"]]
        L.append(f"| `{r['check']}` | {r['setting']} | {r['n']:,} | {r['measured']} | {r['expected']} | "
                 f"{res} | {r['note']} |")
    L += ["", "Figures: `hist_d2d_setA.png`, `hist_d2d_saturation.png`, `hist_read_sigma12.png`, "
          "`hist_read_sigma64.png`. Data: `l3_measurements.csv`. Provenance: `l3_provenance.json`.", ""]
    (out / "summary.md").write_text("\n".join(L), encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
