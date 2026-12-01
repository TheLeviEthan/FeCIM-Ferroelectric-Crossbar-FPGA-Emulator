# L3 statistical validation: parameter set A

This is a **statistical** check of calibration, not an exact check of implementation. It's kept apart from L0–L2 and L4 on purpose: an L2 failure would be an RTL bug, an L3 failure a calibration problem.

Set A is **TCAD-simulated** (Chatterjee et al., IEEE TED 2022). Reproducing its σ shows fidelity to that paper, not to silicon.

Backend: model_exact (fecim_wire_model via FeCIMDriver), commit `9503ecd-dirty`, BUILD_ID 0x02, 2026-11-29T17:16:38. Registers from `dualport_fefet_mlc.yaml`: QUANT_LEVELS 8, QUANT_MULT 9326, D2D_SIGMA 18.

## Criteria (fixed before measuring)

| Check | Measurement | Pass if |
|---|---|---|
| `levels` | Level count, quant only N = 8, all 256 values written | exactly 8 distinct stored values; every step within 1 LSB of 255/7 = 36.43 |
| `d2d_sigma` | D2D spread, D2D only, D2D_SIGMA = 18, value 0 in all 16,384 cells | sigma within 3 % of the paper's 78.75 mV (the register realizes 77.8 mV) |
| `d2d_mean_phys` | D2D mean, same data, against the PHYSICAL target | mean within +/-0.2 LSB of 0 |
| `d2d_mean_spec` | D2D mean, same data, against the SPEC'S ARITHMETIC | mean within +/-0.2 LSB of the -0.51 LSB the floor shift predicts |
| `d2d_bound` | D2D shape, same data | no sample outside the triangular bound -18 .. +17 LSB |
| `stuck` | Stuck fraction, stuck only, 1 %, 5 %, 10 %, both modes, value 50 everywhere | within 3 binomial standard errors of STUCK_RATE / 65536 |
| `read_sigma` | Read-noise sigma, read only, READ_SIGMA 12 and 64, 1000 repeats, no reseed | sample sigma within 5 % of 0.1443 x READ_SIGMA LSB |
| `seeds` | Seed-to-seed spread of the D2D sigma, 10 random 32-bit seeds, full tile | reported as a range (the plot band) with the number of distinct populations; no pass criterion |

## Results

| Check | Setting | n | Measured | Expected | Result | Note |
|---|---|---|---|---|---|---|
| `levels` | N=8, all 256 inputs | 256 | 8 levels | 8 levels | **pass** | levels [-128, -92, -56, -19, 17, 54, 90, 127]; steps [36, 36, 37, 36, 37, 36, 37] |
| `d2d_sigma` | D2D_SIGMA=18, value 0 | 16,384 | 77.79 mV | 78.75 mV | **pass** | 7.346 LSB; register realizes 7.348 LSB = 77.81 mV |
| `d2d_mean_phys` | same data | 16,384 | -0.512 LSB | 0 LSB | **FAIL** | known: floor in (ih9 * D2D_SIGMA) >> 8 (write-path-spec §5.2); decision pending, Lanes B+C |
| `d2d_mean_spec` | same data | 16,384 | -0.512 LSB | -0.51 LSB | **pass** |  |
| `d2d_bound` | same data | 16,384 | [-18, 17] | [-18, +17] | **pass** |  |
| `d2d_saturation` | value +120 (clipped at +127) | 16,384 | 68.41 mV | < value-0 sigma | info | upper tail clipped at +7 LSB; 18.4 % of cells at the rail |
| `stuck` | 1% mode 0 (stuck at 0) | 16,384 | 0.891 % | 0.999 % | **pass** | 3 SE = 0.233 %; stuck values seen [0] |
| `stuck` | 1% mode 1 (stuck at +/-127) | 16,384 | 0.891 % | 0.999 % | **pass** | 3 SE = 0.233 %; stuck values seen [-127, 127] |
| `stuck` | 5% mode 0 (stuck at 0) | 16,384 | 4.791 % | 5.000 % | **pass** | 3 SE = 0.511 %; stuck values seen [0] |
| `stuck` | 5% mode 1 (stuck at +/-127) | 16,384 | 4.791 % | 5.000 % | **pass** | 3 SE = 0.511 %; stuck values seen [-127, 127] |
| `stuck` | 10% mode 0 (stuck at 0) | 16,384 | 9.741 % | 10.001 % | **pass** | 3 SE = 0.703 %; stuck values seen [0] |
| `stuck` | 10% mode 1 (stuck at +/-127) | 16,384 | 9.741 % | 10.001 % | **pass** | 3 SE = 0.703 %; stuck values seen [-127, 127] |
| `read_sigma` | READ_SIGMA=12 | 128,000 | 1.755 LSB | 1.732 LSB | **pass** | = 18.58 mV at set A's MW; mean -0.502 LSB (floor bias, see read_noise README) |
| `read_sigma` | READ_SIGMA=64 | 128,000 | 9.234 LSB | 9.235 LSB | **pass** | = 97.77 mV at set A's MW; mean -0.477 LSB (floor bias, see read_noise README) |
| `seeds` | D2D_SIGMA=18, 10 random seeds | 163,840 | 77.67-78.24 mV | band | info | LSB 7.336-7.390; 4 distinct populations among 10 seeds (at most 4 possible on a full tile: only hash-seed bits 15:14 change the multiset) |

Figures: `hist_d2d_setA.png`, `hist_d2d_saturation.png`, `hist_read_sigma12.png`, `hist_read_sigma64.png`. Data: `l3_measurements.csv`. Provenance: `l3_provenance.json`.
