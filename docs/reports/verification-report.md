# FeCIM verification report: semester 1

**Lane C (Ethan Ruddell). State at the 29 Nov 2026 merge cutoff.** All evidence is under
`results/`, and `results/README.md` says exactly which code produced each log. The filled
coverage matrix is `docs/verification/coverage-matrix.md`.

## Summary

The reference model is complete and proven. That is `model_exact`: all six non-idealities,
at transaction level and cycle level, plus the register and protocol layers, with 135 unit
tests. Golden vectors from an independent Python implementation agree with it everywhere.

The verification machinery is complete and has been shown to catch bugs. Every level from
L0 to L4 has a harness, and each harness caught every bug deliberately injected into a
scratch copy.

What remains is the RTL:

- the clean 64-lane array is bit-exact with the model (L0, 1,000 random 128×128 matrices);
- the protocol layer of the full design matches the model on every path tested;
- through the full top, **every compute with more than one row is wrong**, because of one
  missing register in `act_buffer`. The v0.2 release bitstream contains the same RTL;
- **none of the six non-idealities is implemented in RTL yet**, so L1 and L2 can't pass.

The verification work found the `act_buffer` bug before any board run; all 12 existing
testbenches pass with it. It also found seven specification or design issues, listed in
§6.

---

## 1. Approach

There are two models, each with one job:

- **`model_ideal`** is the plain-mathematics oracle: an int64 matrix-vector product with no
  hardware detail. It answers "is the arithmetic right?" and nothing else.
- **`model_exact`** is the RTL's bit-exact twin. It uses the same integer widths, floor
  shifts, 32-bit wrap, LFSRs, cell hash, pass/lane mapping and pipeline timing. It runs at
  two speeds:
  - `compute()` is a fast transaction path for sweeps;
  - `step()` is a clock-edge twin of the sequencer, the 64 lanes, the drain chain, the
    result buffer and argmax.

  The two are written independently. Tests require them to leave identical observable state
  for 72 configurations, each computed twice (`step_equals_compute_every_configuration`).

Golden vectors come from **independent Python generators**, written from the specs and not
from the C++. Disagreements between the two implementations exposed ambiguities in the
specs.

## 2. The equivalence hierarchy

| Level | Claim | Kind | What a failure means |
|---|---|---|---|
| **L0** | Clean RTL ≡ `model_exact` ≡ `model_ideal` | exact | datapath, decode or timing bug in the RTL, or a model bug; three-way, so the odd one out is identified |
| **L1** | Each non-ideality alone: RTL ≡ `model_exact` | exact | a bug in that one module |
| **L2** | All six together: RTL ≡ `model_exact` | exact | with L1 passing: an interaction (ordering, shared seed, enable gating) |
| **L3** | `model_exact` statistics match the published device | **statistical** | a calibration problem, never an RTL bug |
| **L4** | Board ≡ `model_exact` at a matched seed | exact | with L2 passing in simulation: timing closure, a stale bitstream or the link |

**L3 is categorically different.** L0–L2 and L4 can fail by one bit. L3 can only fail by
being unphysical. It's reported separately (§5) and never mixed into the other tables.

Harnesses, by level:

| Level | Harness | DUT |
|---|---|---|
| L0 | `model/cosim/run_l0_array` (C4), `run_l0` | `mac_array`, all lanes every cycle; one `mac_lane` |
| L1/L2 | `model/cosim/run_top` (C5) | all of `fecim_top`, over a bit-accurate virtual UART, every reply byte |
| L3 | `sw/examples/l3_validation.py` (C9) | `model_exact` through the real host driver (or a board) |
| L4 | `sw/examples/check_hw_vs_model.py` (C8) | a board, or the Verilated top, through the real host driver |

## 3. Coverage matrix

See `docs/verification/coverage-matrix.md`, where every cell is linked evidence or an
explained gap. In short:

| | Model side | RTL side |
|---|---|---|
| Clean | proven | **L0 PASS** at array level (1,000 × 128×128; 100 each at 8, 32, 48, 64). Full top: **FAIL** (act_buffer); PASS with the one-register fix |
| Each non-ideality (L1) | proven: golden vectors + unit tests | **FAIL**: not implemented. Passes only where the setting is a no-op, which is a vacuous pass |
| All six (L2) | proven: 17 whole-compute vectors | **FAIL**: not implemented |
| Tile sizes | proven | array PASS; full top as for clean |
| Protocol | proven | **PASS**: every error path, the baud switch and the register map |
| Hardware (L4) | — | **not run**. Predicted to fail on every multi-row compute until `act_buffer` is fixed |

## 4. Array property tests

The spec's array property tests (B8: noise moments, decorrelation, headroom, drain order,
ADC rounding, IR factorization) have **no RTL testbench yet**, because the RTL features
don't exist. Their model-side equivalents pass:

| Property | Model test | Result |
|---|---|---|
| Noise moments | `read_noise_sd_matches_spec_scale`, `read_noise_mean_bias_is_minus_half_lsb_by_spec` | sd within 2 % of 0.144·σ; mean −0.5 LSB (a finding, §6) |
| Decorrelation | `read_noise_lanes_decorrelated` | \|r\| < 0.03 for the lane pairs tested |
| Headroom | `model_worst_case_magnitude_no_overflow`, `clean_worst_case_magnitude_fits` | fits 24 bits (true bound 8,323,200, see §6) |
| Drain order | `drain_streams_lane_order_into_result_addresses`; RTL: `run_l0_array` every cycle | PASS (RTL PASS) |
| ADC rounding | `adc_rounding_error_bounded_and_unbiased`, `adc_golden_values` | PASS |
| IR factorization | `model_ir_applied_to_activation_before_broadcast` | PASS against the per-activation reference. The spec's test 10 can't pass as written (§6) |

## 5. Statistical validation (L3)

Parameter set A: Chatterjee et al., IEEE TED 2022, **TCAD-simulated**. Full table:
`results/l3/summary.md`. The pass criteria were fixed in the script before measuring.

| Check | Measured | Expected | Result |
|---|---|---|---|
| Quantization levels, N = 8 | 8 levels, steps 36–37 LSB | 8, step 36.43 | pass |
| D2D σ, `D2D_SIGMA = 18`, 16,384 cells | **77.79 mV** | 78.75 mV (register realizes 77.8) | pass (−1.2 %, register rounding) |
| D2D bound | −18 … +17 LSB | −18 … +17 | pass |
| D2D mean vs physical target 0 | −0.512 LSB | 0 ± 0.2 | **FAIL**: the spec's floor shift (§6) |
| D2D mean vs spec arithmetic | −0.512 LSB | −0.51 ± 0.2 | pass |
| Stuck fraction 1 / 5 / 10 %, both modes | 0.891 / 4.791 / 9.741 % | within 3 binomial SE | pass |
| Read-noise σ, `READ_SIGMA` 12 / 64 | 1.755 / 9.234 LSB | 1.732 / 9.235 | pass |
| Seed-to-seed D2D σ (10 random seeds) | 77.67–78.24 mV | the plot band | information: **only 4 distinct populations** (§6) |

"FeCIM reproduces set A's σ" is a statement of fidelity to a simulation paper, not to
silicon.

## 6. Bugs and issues found, and how

Each item below gives what was found, how, and at which level.

### RTL and integration (for the block owners)

1. **`act_buffer` drives `act_bcast` one cycle early.** Every multi-row compute is wrong:
   row r is multiplied by activation r+1.
   - **How:** `run_top` (C5). The clean suite failed on every case with two or more rows
     and passed 1×1, which identified it as a row-alignment error. Then 61·6 + 114·6 =
     1050 matched the RTL's answer exactly.
   - **Level:** L0 through the full top.
   - It's also seen through the real driver by the L4 script on the Verilated top: 0/48.
   - **All 12 testbenches pass with this bug**, including `tb_hardware_gate`, which
     never computes.
   - It's in the v0.2 release bitstream (`0b6bbd5`). **Fix:** one register (B5, Megan).
     Confirmed: with it, the whole clean suite passes.
2. **Megan's B1 `write_path` doesn't fit `fecim_top`.** Its outputs are `wt_*` / `busy`;
   the top expects `lane_*` and passes `d2d_sigma` / `stuck_rate`. Found by Verilator lint
   of the merged top (C5). The top currently uses a pass-through.
3. **`config_regs` ties `STATUS[15:8]` (`result_seq`) to 0**, because it has no port from
   the result buffer. Found at C3 by reading the RTL against the spec; masked and counted
   in `run_top` (C5).
4. **Soft reset doesn't flush the lanes' valid pipeline.** A COMPUTE within 3 cycles of a
   soft reset would absorb the in-flight rows. That can't happen over UART. Found by a C3
   model test.

### Specification and design (for the team)

5. **The quantization top level is unreachable** for 118 of 254 values of N under the
   spec's floor shift (+126 instead of +127). Megan's B1 found this and rounds instead; C6
   confirmed the count. The spec and the model should adopt the rounding.
6. **Read noise and D2D aren't zero-mean.** Floor shifts bias every sample by about −0.5
   LSB. C1/C2 model tests found it; L3 measured −0.512 LSB. Rounding once costs nothing in
   hardware. This is a Lane B + C decision.
7. **The cell-hash seed only changes the population through 2 bits.** On a full tile,
   `cell_hash16(addr ^ seed16)` permutes the cells within one of 4 cosets. So the D2D
   histogram and the stuck count take at most 4 values over all 2³² seeds, and seed sweeps
   understate chip-to-chip spread. Found by L3 (C9): the seed band was exactly zero for
   adjacent seeds.
8. **mac-array-spec §12 test 10 can't pass as written.** IR per activation isn't
   bit-identical to IR per product once the `>> 8` is included: 299 of 300 random columns
   differ. Found at C2.
9. **The `ADC_BITS` full scale is set for 128 rows.** On a 32-row tile, `ADC_BITS = 4`
   reads 0 for every column whatever the input. Found when the L4 self-test couldn't
   perturb that case (C8); this agrees with `literature-survey.md` §5.3.
10. **Protocol §4.4 and §5 conflict on `READ_RESULT`'s range.** §4.4 says `TILE_COLS`; §5
    and the RTL use the configured `ACTIVE_COLS`. `count = 0` isn't specified (the RTL
    rejects it). Found at C5; the harness follows the RTL and §5.
11. **`cell-physics-derivation.md` §4.1's binning formula isn't the RTL's.** Round to
    nearest against N equal bins; 52 of 256 inputs differ at N = 8. Found at C6.
12. **`ACC_MAX_MAG` assumes \|w_n\| ≤ 254**, but −128 + noise −127 = −255. 24 bits still
    holds. Found at C2.

### Tooling

13. **The `sim` backend isn't `model_exact`.** It falls back to a float approximation:
    Gaussian noise, no quantization or stuck-at, `CYCLE_CNT` = rows. Found at C8. L4 and L3
    use the real model through `fecim_wire_model` instead.
14. **CI installed `./sw[test]`, but the extra is `[dev]`,** so pytest would never have
    been installed. Found at C7.

### The harnesses themselves: mutation tests

Every harness was checked by breaking the design or model on purpose:

| Harness | Mutations | Caught |
|---|---|---|
| C2 read path, model | 17 | 17 (16 by the vectors alone) |
| C3 cycle model | 14 | 13; the one miss was a mutation that changed nothing |
| C4 `run_l0_array`, RTL | 9 | 9 |
| C5 `run_top`, RTL | 8 | 8, after a directed argmax-tie case was added for the one first missed |
| C8 L4 script, self-test | 48 perturbed cases | 48 |

## 7. Robustness

The A8 soak evidence (`results/soak_test.log`, Zhiting's branch) is a **5-second software
loopback run**, not a board soak:

- 4,954 commands, 0 unexpected errors.
- It reports magic `0xC1FE`, byte-swapped from the protocol's `0xFEC1`, and build `0x2A`.
  Both come from the loopback stub, not the RTL. The byte swap is worth checking in the
  stub.
- A soak against a board remains to be done.

`run_top` does exercise the RTL's error recovery on every protocol path: bad CRC, unknown
command, bad lengths, oversize `LEN`, range errors. Every case resynchronizes and the next
frame succeeds.

## 8. Known limitations

These aren't apologies; they are the boundary of what's claimed.

- **L1, L2 and L4 are not passed.** The non-idealities aren't in RTL, and no board run
  exists. The harnesses are ready and need no change.
- **Vacuous passes:** L1 rows at D2D σ = 0, stuck 0 % and ADC 24 bits pass only because the
  RTL feature is absent.
- **IR drop** is a per-row attenuation, not a resistor-network solution.
- **D2D** is triangular (two hash bytes), not Gaussian. It has no tails beyond about
  ±2.45σ, and about −0.5 LSB of bias (§6.6).
- **Read noise** is bell-shaped but not a true Irwin–Hall: its four bytes come from one
  LFSR state. Measured moments are reported, not a theoretical form.
- **Seed sweeps** reach at most 4 D2D/stuck populations on a full tile (§6.7).
- **Set A is TCAD-simulated**, and its quantization level count (8) is a lower bound.
- **One clock** (50 MHz) and **one board model** (DE10-Lite). There's no timing-margin or
  multi-board evidence.
- **Not tested:** the inter-byte timeout (5 M cycles: too slow for the virtual UART at the
  default parameter), `ST_BUSY` (the request/response loop can't produce it over the UART),
  and manual compute from KEY1.

## 9. How to reproduce

From a clean clone with the four branches merged and Verilator 5.020:

```bash
cmake -S model -B build && cmake --build build && ./build/model_tests      # 135/135
tb/run_sims.sh                                                             # 12 testbenches
make -C model/cosim
./model/cosim/run_l0_array 1 1000                                          # L0 gate
python3 model/cosim/gen_top_stimulus.py --suite full -o stim.bin && ./model/cosim/run_top stim.bin
python sw/examples/check_hw_vs_model.py --backend sim                      # and --backend rtl
python sw/examples/check_hw_vs_model.py --port COM6                        # L4 on a board
python sw/examples/l3_validation.py                                        # L3 -> results/l3/
```

Record the commit (`git describe --dirty`) and the `BUILD_ID` from `IDENTIFY` with any
result you cite. The L4 script logs both.
