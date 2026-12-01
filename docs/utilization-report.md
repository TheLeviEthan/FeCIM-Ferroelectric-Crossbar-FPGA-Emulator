# Utilization report (B9)

**Status: template, waiting for the fit.** Lane B's RTL is complete and passes simulation
(see [`lane-b-verification-results.md`](lane-b-verification-results.md)), but no Quartus fit
of this version has been run yet. Every "Actual" cell below is empty until A5/A7's final fit.
Do not quote predictions as results.

Device: MAX 10 10M50DAF484C7G (DE10-Lite). 49,760 LEs, 182 M9K, 144 embedded multiplier
blocks (each one 18×18 or two 9×9).

## How to fill it in

1. Compile `fecim_top` in Quartus Prime Lite (the version pinned in the README).
2. From `output_files/fecim.fit.rpt`, copy:
   - **Fitter Resource Usage Summary**: total logic elements, registers, M9K blocks,
     embedded multiplier 9-bit elements.
   - **Fitter Resource Utilization by Entity**: per-module LEs, registers, M9Ks and DSP
     elements for the rows below. Quartus reports by instance (`u_write_path`,
     `u_mac_array|g_lane[*]`, ...), so sum the 64 lanes or quote one lane × 64.
3. Copy the report into `quartus/reports/` (top-level-spec §8.2).
4. Check multiplier packing **first**: about 136+ blocks instead of about 72 means 9×9
   pairing failed. Check operand widths and signedness before anything else
   (top-level-spec §8.3, mac-array-spec §12 test 11).

## Per-module table

Predictions are taken from mac-array-spec §11, write-path-spec §8 and top-level-spec §9.
"Multiplier blocks" counts 18×18-equivalent blocks: two 9×9 multiplies make one block.

| Module | Pred. LEs | Pred. M9K | Pred. mult blocks | Actual LEs | Actual regs | Actual M9K | Actual mult (9-bit elements) | Note |
|---|---|---|---|---|---|---|---|---|
| `write_path` | 380 | 0 | 6 | | | | | Hashes 4 (16×16 ×2 each), level·QUANT_MULT 1, u·N + D2D 1 |
| `act_buffer` (incl. IR) | 70 + 80 | 1 | 1 (½ used) | | | | | **Likely over:** see note A |
| `mac_lane` ×64 | 15,296 (239 each) | 64 | 64 | | | | | Per lane: MAC 9×9 + noise 9×9 = 1 block |
| `adc_quant` | 160 | 0 | 0 | | | | | One 32-bit barrel shifter |
| `result_buffer` + `argmax_unit` | 180 | 1 | 0 | | | | | Two 32-bit comparators |
| **Lane B total** | **~16,166** | **66** | **71–72** | | | | | |
| Whole design | ~18,580 (37%) | 66 (36%) | 71–72 (49–50%) | | | | | Against 49,760 / 182 / 144 |

### Notes for the explanation column

- **A: IR attenuation table.** `atten_rom` sits in flops so it can reset to all 255
  (activation-buffer-spec §6.2). That is 128 × 8 = 1,024 registers plus a 128:1 × 8-bit read
  mux, probably 300–400 LEs, against the 80 the spec predicted. If the area matters, put the
  table in an M9K with a 128-cycle reset sweep. The table would then reset to 255 after a
  short delay instead of instantly.
- **Hash pipelining.** `write_path` splits each `cell_hash16` across two stages (one 16×16
  multiply per stage). That adds about 64 flops over the spec's estimate but uses no extra
  multipliers.
- **Read noise is already in the budget.** The noise-scale multiply is the second half of
  each lane's block. If the fitter reports two blocks per lane, the MAC and noise multiplies
  did not pair: they must both be signed 9×9.
- **If §3.1 of the verification results is adopted** (advance the LFSR 32 steps per
  `acc_en`), expect a few dozen extra LEs per lane, about 2,000 across the array, and no
  multipliers.

## Explain any gap

| Resource | Predicted | Actual | Gap | Explanation |
|---|---|---|---|---|
| LEs | ~18,580 | | | |
| Registers | — | | | |
| M9K | 66 | | | |
| Multiplier blocks | 71–72 | | | |
| Fmax (50 MHz target) | ≥ 50 MHz | | | Tightest path: noise add + MAC multiply in cycle N+2 (activation-buffer-spec §4.2). Fallback: `LANE_PIPE_DEPTH = 4`. |
