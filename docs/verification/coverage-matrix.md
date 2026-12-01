# FeCIM coverage matrix (filled)

Filled from `model-verification-design.md` §6. **Every cell is evidence or an explained
gap, never a bare tick.** "Evidence" means a log under `results/` with the command that
produced it. The commits are listed in `results/README.md`.

**Status at the 29 Nov cutoff.** These are the claims of L0–L2 and L4: the RTL (or the
board) is bit-exactly `model_exact`. For each row the matrix shows:

- the **model side**: is the reference proven, with golden vectors replayed and unit tests?
- the **RTL side**: does the design match it?

The model side is complete for every row. On the RTL side, only the clean datapath and the
protocol have passed, and the full top fails even clean computes until B5 lands
(`act_buffer`, see below).

Legend:

- **PASS**: evidence linked.
- **FAIL**: run, and it disagrees; the cause is named.
- **vacuous**: passes only because the RTL feature is absent and the setting is a no-op.
- **—**: not run; the reason is given.

## 6.1 Matrix

Columns: Directed is golden vectors and directed tests. Random is `run_l0_array` (L0) and
`run_top` (L1/L2). Corner is §6.2 below. Hardware is the L4 script on a board.

| Config | Directed | Random | Corner | Hardware (L4) |
|---|---|---|---|---|
| **Clean, 128×128** | **RTL PASS (lane):** `tb_mac_lane` replays `tb/golden/mac_lane/` (`results/tb_run_sims_integration.log`). **Full top FAIL:** `results/cosim/run_top_clean_integration.log` (act_buffer) | **Array PASS ×1000:** `run_l0_array 1 1000`, 76.5 M checks (`results/cosim/run_l0_array_1000.log`). **Full top FAIL** (act_buffer); **PASS** with the B5 register added (`…clean_integration+act_buffer_fix.log`) | Array: rails PASS (`run_l0_array` "rails"). Full top: one-hot rows 0/127 and argmax ties FAIL (act_buffer); PASS with the fix | **—**: no board run yet. Predicted FAIL: the L4 script against the Verilated top fails 0/48 (`results/l4/pre-hardware/l4_rtl_*.log`), and the v0.2 bitstream is built from the same `act_buffer` |
| **Quant only**, N ∈ {2, 3, 5, 8, 255} | **Model PASS:** `tb/golden/write_path/` (6,560 cases, N ∈ {2, 3, 5, 8, 255}) replayed in `model_tests`. **RTL FAIL:** the `write_path` in `fecim_top` has no quantization; Megan's B1 isn't wired in (ports differ), and it rounds where the spec floors | FAIL: `run_top` L1 `quant N=*` (`…full_integration+act_buffer_fix.log`) | N = 2: model PASS (`quant_exactly_n_levels`, vectors); RTL FAIL | **—** |
| **D2D only**, σ ∈ {0, 8, 32, 255} | **Model PASS:** write-path vectors (`d2d_s*`) and `test_write_path_d2d_stuck.cpp`. **RTL FAIL:** no D2D stage | FAIL for σ ∈ {8, 32, 255}; σ = 0 **vacuous** | Saturation at ±127: model PASS (`d2d_saturates_never_wraps`); RTL — | **—** |
| **Read noise only** | **Model PASS:** `tb/golden/read_noise/` (noise table, LFSR sequences, 21 `mac_lane` cases) replayed. **RTL FAIL:** `read_noise` outputs 0 | FAIL: `run_top` L1 `read sigma=*` | `NOISE_SEED = 0` and the `\| 1` guard: model PASS (`read_noise_lane_sequence_from_seed`); RTL — | **—** |
| **Stuck only**, rate ∈ {0, 1 %, 10 %}, both modes | **Model PASS:** write-path vectors (`stuck0_*`, `stuckR_*`, strict `<` edge) and unit tests. **RTL FAIL:** no stuck stage | FAIL for 1 % and 10 %; 0 % **vacuous** | `STUCK_RATE = 0xFFFF`, every cell stuck: model PASS (vectors `stuck0_r65535`, `stuckR_r65535`); RTL — | **—** |
| **ADC only**, bits ∈ {4, 8, 16, 24} | **Model PASS:** `tb/golden/adc/` (1,330 cases) replayed. **RTL FAIL:** `adc_quant` passes values through | FAIL for 4, 8, 16; 24 **vacuous** | `ADC_BITS = ACC_USED_W` as an exact no-op: model PASS (`adc_no_op_at_and_above_used_width`); RTL vacuous | **—** |
| **IR only** | **Model PASS:** `tb/golden/ir_drop/` (exhaustive multiplier checksum, 7 profiles) replayed. **RTL FAIL:** `act_buffer` has no IR | FAIL: `run_top` L1 `ir ramp` | Reset table (255 isn't the identity): model PASS (`ir_properties`, `mvm` `ir_reset_coeffs`); RTL — | **—** |
| **All enabled** | **Model PASS:** `tb/golden/mvm/` (17 whole computes, including `all_six_128x128`) through both `compute()` and `step()` | FAIL: `run_top` L2, 100 random all-six configurations + 4 sizes | Max read noise with ±127 / −128 weights: model PASS (`model_worst_case_magnitude_no_overflow`); RTL — | **—** |
| **Tile 8×8, 32×32, 48×48, 128×128** | Model: `compute()` ≡ `step()` for 9 shapes × 8 enable sets (`step_equals_compute_every_configuration`) | **Array PASS:** 100 matrices at each of 8, 32, 48, 64 (`results/cosim/run_l0_array_sizes.log`) plus 1,000 at 128. **Full top:** FAIL at 8/32/48/128 (act_buffer); PASS with the fix (`size clean *`) | n/a | **—** |

**`ADC_BITS`.** The design doc's row read "{4, 8, 16, 32}". `ADC_BITS` reaches the ADC
through a 5-bit port and `config_regs` only accepts 4–24, so 32 can't be written. The row
uses {4, 8, 16, 24}.

## 6.2 Corner cases → named tests

| Corner | Model (reference) | RTL |
|---|---|---|
| All weights +127, activations 255, max positive noise: accumulator headroom | `clean_worst_case_magnitude_fits` (clean). With noise: `model_worst_case_magnitude_no_overflow`, which uses −128; the +127 side is the same bound | Clean: `run_l0_array` "rails" (+127 columns, all activations 255), PASS. With noise: — (no `read_noise` RTL) |
| Same with −128: negative overflow and sign | `model_worst_case_magnitude_no_overflow` (−128 + noise −127 = −255, fits 24 bits) | Clean: "rails" (−128 columns), PASS. With noise: — |
| All weights zero: argmax tie across every column | `argmax_matches_brute_force_with_ties_and_mask` (dense ties) | `run_top` "corner argmax: all weights zero": PASS on the integration as well, since a zero tile hides the act_buffer bug |
| Exactly two columns tied at maximum | as above | `run_top` "corner argmax: exactly two columns tied (3, 9)": FAIL on the integration (act_buffer), PASS with the fix. The `>=` mutation is caught (`model/cosim/README.md`) |
| One-hot activation at row 127: the last row is included | `identity_one_hot`; L3 read-back (`results/l3/`) uses every row as one-hot | `run_top` "corner one-hot activation rows 0 and 127": FAIL on the integration, PASS with the fix |
| One-hot at row 0: first row against the clear | `pipeline_acc_first_changes_at_n_plus_3` | same case; `run_l0` "priority" collisions (single lane), PASS |
| `stuck_rate = 0xFFFF`: every cell stuck | write-path vectors `stuck0_r65535`, `stuckR_r65535` (stuck enabled; only the cell with hash 0xFFFF escapes) | — (no stuck stage in RTL) |
| `QUANT_LEVELS = 2`: binary weights | `quant_exactly_n_levels`; vectors `quant_n2` | FAIL (no quant in the top) |
| `adc_bits = ACC_USED_W` (and larger): exact no-op | `adc_no_op_at_and_above_used_width`; `mvm` `adc31_32x128` | `run_top` L1 `adc bits=24`: vacuous |
| `NOISE_SEED = 0`: every lane LFSR still advances | `read_noise_lane_sequence_from_seed`; `read_noise/sequences.hex` seed 0 | — |
| Register reset state | `register_reset_defaults`, `config_reset_defaults_match_protocol` | `run_top` "protocol: … register defaults" (GET of 0x00–0x0C after reset): PASS |
| Max read noise with weights ±127: `w_n` stays within 9 bits signed | `read_noise_stays_inside_clamp`, `model_worst_case_magnitude_no_overflow` | — |

## Protocol (not in the §6.1 template, but exact and verified)

`run_top --suite protocol` on the integration: **PASS 3/3**
(`results/cosim/run_top_protocol_integration.log`). It covers:

- `IDENTIFY` at the reset baud rate;
- the `BAUD_INC` switch, whose reply comes at the new rate;
- every register's reset value;
- a bad CRC on a register write (not applied) and on a weight chunk (still streamed into
  memory);
- an unknown opcode;
- read-only and unmapped addresses;
- a wrong length for each command;
- `LEN > MAX_PAYLOAD`;
- all `READ_RESULT` range errors;
- the CRC error counter and the sticky `last_err`;
- register value filters and field masks;
- `CTRL` clear-results and soft reset.

It's checked against the model in CI on every push (blocking).

## What closes the RTL column

1. **B5: `act_buffer` second register stage.** With it, every clean full-top case passes
   (15/15), and so do L1 σ = 0 / 0 % / 24-bit.
2. **B1 wired into `fecim_top`.** Either Megan's ports or the top's must change, and the
   spec and model must adopt the rounding (`device-model.md` §7.1).
3. **B4 `read_noise`, IR in `act_buffer`, and `adc_quant`.**
4. **A board run of the L4 script** (C8), with its log committed under `results/l4/`.

Each of these turns FAIL cells into PASS cells with no change to the harnesses.
