# Lane B verification results

Results for the array RTL (B1–B8): `write_path`, `read_noise`, `mac_lane`, `mac_array`,
`act_buffer`, `adc_quant`, `result_buffer`, `argmax_unit`. Link this file from the
verification report (C10).

**What this covers:** RTL simulation under Verilator 5.020 (the version CI pins), against
Lane C's golden vectors and `model_exact`. **What it does not cover:** synthesis, timing
closure, or behaviour on the board. Those are A5/A7's fit and the utilization report
([`utilization-report.md`](utilization-report.md)).

Reproduce everything below:

```bash
tb/run_sims.sh tb_write_path tb_read_noise tb_mac_lane tb_act_buffer \
               tb_adc_quant tb_result_buffer tb_ab_integration
make -C model/cosim && ./model/cosim/run_l0 1 500          # L0 gate, lane 5
```

Measured values come from the `MOMENT` lines in `build/sim/*.log`.

---

## 1. mac-array-spec §12, tests 2–10

| # | Test | Testbench | Result | Measured / notes |
|---|---|---|---|---|
| 2 | Full array, clean, bit-exact | Lane C's C4 (1,000 random 128×128 under Verilator); here `tb_ab_integration` | **Pass** (here) | Not duplicated, per the task. Until C4 lands, the integration test covers it: clean 48×48, 64×64 and 128×128 MVMs plus 17 golden whole computes are exact. |
| 3 | LFSR reproducibility across idle gaps | `tb_read_noise` | **Pass** | 2,000 samples, two different idle-gap patterns, identical sequences. All 9 golden 256-step sequences pass with random idle gaps inserted. A `NOISE_SEED` change without reseed leaves the state alone. |
| 4 | Noise moments, 10⁶ samples | `tb_read_noise` | **Pass, with a finding** | See §2. Moments are as expected. **Consecutive samples of one lane are correlated** (§3.1). |
| 5 | Lane decorrelation | `tb_read_noise` | **Pass** | Lanes {0, 1, 5, 31, 32, 63}, all ordered pairs, lags 0–4, 2×10⁵ samples: max \|r\| = **0.0070** (limit 0.02). |
| 6 | Clamp boundary, `w_n` width | `tb_read_noise`, `tb_mac_lane` | **Pass** | σ = 255: ih9 = −255 → −127 (clamped from −128), ih9 = +255 → +127. A permanent assertion in `tb_mac_lane` checks `w_n == w + noise` and that it stays inside 9 bits signed, every cycle, every instance. |
| 7 | Accumulator headroom, exact worst case | `tb_mac_lane` | **Pass** | Noise forced to ∓127 on every row (an LFSR cannot be made to produce that), w = −128 / +127, act 255, 128 rows: **−8,323,200** and **+8,290,560**. Both are inside ACC_W and inside the ADC's 24-bit full scale (±8,388,608). See §3.3. |
| 8 | Drain ordering | `tb_ab_integration`, `tb_result_buffer` | **Pass** | Column c holds c − 64 through the real shift chain, both passes. The buffer alone maps 128 distinct values correctly. |
| 9 | ADC rounding | `tb_adc_quant` | **Pass** | All 1,330 golden cases. Bits 4–24 match round-half-up exactly. 24–31 are exact no-ops, and so is the ADC with its enable clear. Mean error is **+0.5 count** (§3.4). |
| 10 | IR factorization | `tb_ab_integration`, `tb_act_buffer` | **Pass** (as amended) | The RTL equals the attenuate-the-activation reference exactly. Compared with the per-product reference, the max difference is **1,339 counts** over 128 random columns, because of where the floor sits. See §3.5 and `tb/golden/ir_drop/README.md`. |

## 2. Measured noise moments (for the report)

10⁶ consecutive samples, lane 0, `NOISE_SEED = 0`, `READ_SIGMA = 255`:

| Quantity | Measured | Reference | Comment |
|---|---|---|---|
| ih9 mean | −0.305 | ~−0.5 | Floor shift; see `tb/golden/read_noise/README.md` |
| ih9 sd | 73.90 | 73.9 | Sum of 4 uniform bytes, halved |
| ih9 kurtosis | 2.696 | 2.70 | Irwin–Hall n = 4 (normal = 3) |
| noise_q mean | −0.649 LSB | ~−0.5 LSB | The known spec bias; not zero-mean |
| noise_q sd | 36.75 LSB | 0.144 × 255 = 36.7 | Matches the spec scale |
| noise_q kurtosis | ~2.71 | — | Bounded, lighter-tailed than Gaussian |
| LFSR period | > 10⁶ | 2³² − 1 | No repeat of the start state |

**Report wording:** the read noise is zero-centred to within about −0.5 LSB, bell-shaped,
and bounded at ±127. Its sd and kurtosis match a 4-byte uniform sum. Do **not** describe it
as Gaussian or as true Irwin–Hall: the four bytes are slices of one LFSR state.

## 3. Findings

### 3.1 Read noise is correlated from row to row within a lane *(needs a B + C decision)*

A Galois LFSR shifts one bit per advance, so consecutive states share 31 bits, and the
noise samples of successive rows in one lane are strongly correlated:

| lag | 1 | 2 | 4 | 8 | 16 |
|---|---|---|---|---|---|
| autocorrelation of ih9 | 0.48 | 0.20 | 0.10 | **0.50** | 0.02 |

The noise is summed over 128 rows in every column, so this matters. In a Python replay of the
spec arithmetic (4,000 windows of 128 consecutive samples, σ = 255), the variance of the 128-row noise sum is
**5.65×** what independent samples would give, about **2.4× the σ** the calibration assumes.
Physically, sense-amplifier noise on successive reads is independent.

This is not an RTL bug: the model and golden vectors behave the same way, and the RTL
matches them bit for bit. Proposed fix: advance the LFSR **32 steps per `acc_en`**. That is
a fixed XOR network, a few dozen LEs per lane and no multipliers, and it measures 0.99×
(independent). Advancing 8 steps gives 2.02×. It changes `model_exact`, the read-noise and mvm
vectors, and mac-array-spec §5.2, so it is a joint Lane B + Lane C change. Until it is
decided, `tb_read_noise` prints a `FINDING` line. Building with `+define+STRICT_NOISE_INDEPENDENCE`
turns it into a failure.

### 3.2 Quantization tops out at +126 for some N

With the model's unrounded recipe `((level·QUANT_MULT) >> 8) − 128`, the top level is +127
for N ∈ {2, 3, 5, 6, 8, 16} but **+126 for N = 10 and N = 255**. The previous `write_path`
rounded (`+128`) to always reach +127. That disagreed with `model_exact` and the golden
vectors, so it was removed. If a symmetric top level matters, change the model first
(write-path-spec §4.1).

### 3.3 `ACC_MAX_MAG` understates the negative worst case

`fecim_pkg` uses |w_n| ≤ 254, but w_n reaches −255 (−128 + −127). The true worst case is
−255 × 255 × 128 = −8,323,200, against the 8,290,560 the package uses. `ACC_USED_W` is still
24 and the value still fits (test 7), so only the comment is wrong. Fix it the next time
`fecim_pkg.sv` and `params.h` change together.

### 3.4 ADC mean error is +0.5 count, not exactly zero

`(acc + 2^(sh−1)) >>> sh` is round-half-up, so over uniform residues the mean error is
exactly +½ accumulator count, which is 2^−(sh+1) LSB. That is negligible: truncation would be
−(2^sh − 1)/2 counts. Describe it as "round to nearest, half-count bias" rather than
"zero-mean".

### 3.5 IR attenuation is exact only against the attenuate-the-activation reference

As `tb/golden/ir_drop/README.md` explains, `w·((a·k) >> 8)` ≠ `(w·a·k) >> 8` once the floor is
included. Test 10 therefore checks the RTL against the model's definition, which is exact, and
measures the gap to the per-product form: 1,339 counts maximum over 128 columns. The report
should describe the factorization as an approximation that holds before rounding.

## 4. Coverage against Lane C's golden vectors

| Vectors | Consumer | Result |
|---|---|---|
| `write_path/` 6,560 cases × 35 configs, hash table, 16 checksums | `tb_write_path` | All pass. Hash exhaustive over 65,536 addresses × 8 seeds × 2 salts. |
| `mac_lane/` 261 clean cases | `tb_mac_lane` | 261/261 with noise off |
| `read_noise/noise_q.hex` | `tb_read_noise` | 1,580/1,580 reachable states. The 8 entries with LFSR state 0 are skipped because a Galois LFSR cannot reach it; they exercise the same ih9 as state 1. |
| `read_noise/sequences.hex` | `tb_read_noise` | 9 × 256 steps, idle gaps inserted |
| `read_noise/lane_cases.hex` | `tb_mac_lane` | 21/21 on lanes 0, 5, 63, no reset between cases |
| `ir_drop/` atten, checksum, profiles | `tb_act_buffer` | All pass. All 65,536 (act, coeff) pairs through the RTL. |
| `adc/` 1,330 cases | `tb_adc_quant` | All pass |
| `mvm/` 17 whole computes | `tb_ab_integration` | 17/17, including all six effects at 128×128 |

`run_l0` (Lane C's L0 gate) still passes on lanes 5, 0 and 63 with read noise built in.

## 5. Open items outside Lane B

- **`control_fsm` is a Lane A skeleton.** `tb_ab_integration` drives the A side with a
  sequencer written to control-fsm-spec §3–4. Once `control_fsm` lands, swap it in; the
  checks do not change.
- **READ_RESULT during a compute → `ST_BUSY`.** `packet_parser` currently returns `ST_BUSY`
  only for COMPUTE. `result_buffer` holds `results_valid` low for the whole compute, so the
  parser needs one more condition: `compute_busy && (CMD_READ_RESULT || CMD_READ_ARGMAX)`.
  This is a Lane A change, and protocol §4.4 should say it.
- **`result_seq` (STATUS[15:8]) is not implemented.** `config_regs` has no input for it.
  It is about 10 LEs in `result_buffer` once that input exists.
- **Seam edits made here** (all small, so Lane A should review): `fecim_top` wires
  `noise_seed[15:0]` to `write_path` and `active_cols` to `argmax_unit`. The DE-10 demo ties
  off `mac_lane`'s new noise ports. `model/cosim/Makefile` builds `read_noise.sv`.
