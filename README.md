# FeCIM: Ferroelectric Crossbar FPGA Emulator

A digital RTL emulator of an analog ferroelectric (FeFET) compute-in-memory crossbar, built on a Terasic DE10-Lite (Intel MAX 10). It performs the same matrix-vector multiply a physical crossbar performs, with each device non-ideality injected into the datapath where it physically occurs and calibrated against published FeFET characterization data.

Computer Engineering capstone, University of Florida (CEN 4907C / 4908C), Fall 2026 – Spring 2027.

> **Status: pre-alpha (semester 1).** The architecture, protocol and component specs are frozen. The UART, packet parser/transmitter and a single MAC lane are implemented and pass their testbenches; one MAC lane is bit-exact against the C++ reference model in co-simulation; the rest of the RTL hierarchy is wired with skeleton modules. See [Current state](#current-state) for detail.

---

## Why

Analog crossbars compute a matrix-vector product in place, in the memory array, which avoids the data movement that bottlenecks von Neumann accelerators for neural-network inference. Real ferroelectric devices are imperfect: they hold a finite number of states, vary from cell to cell, read back noisily and sometimes fail stuck.

Device-aware crossbar *simulation* is a mature field. This project contributes two things on top of it:

- **A hardware implementation with independently switchable non-idealities.** Every effect can be enabled or masked on its own through the `NOISE_EN` register, so accuracy loss can be attributed to a specific physical mechanism instead of reported as one aggregate number.
- **Calibration across multiple published processes.** Running the same network against parameter sets from different fabs and nodes measures how much device variability alone changes accuracy. Every parameter traces to a citation.

## Architecture

```
   CP2102          ┌──────────────────────────────────────────────┐
   dongle          │  MAX 10                                      │
     │             │  ┌──────┐  ┌──────────┐  ┌───────────────┐   │
  TX─┼────────────►│  │ UART │─►│  Packet  │─►│  Control FSM  │   │
  RX◄┼─────────────│  │      │◄─│  Parser  │◄─│  + Config     │   │
     │             │  └──────┘  └────┬─────┘  └───┬───────┬───┘   │
                   │                 │            │       │       │
                   │          ┌──────▼──────┐ ┌───▼─────┐ │       │
                   │          │ Write Path  │ │ Act Buf │ │       │
                   │          │ quant / D2D │ │ + IR    │ │       │
                   │          │ / stuck-at  │ │ atten   │ │       │
                   │          └──────┬──────┘ └───┬─────┘ │       │
                   │                 │            │ a[r]  │       │
                   │  ┌──────────────▼────────────▼───────▼────┐  │
                   │  │        MAC LANE ARRAY (×64)            │  │
                   │  │   M9K → +noise → 9×9 → ACC32 → shift   │  │
                   │  └────────────────┬───────────────────────┘  │
                   │                   │                          │
                   │          ┌────────▼────────┐   ┌──────────┐  │
                   │          │ ADC → Result    │   │ HEX / LED│  │
                   │          │ Buffer + Argmax │   │ display  │  │
                   │          └─────────────────┘   └──────────┘  │
                   └──────────────────────────────────────────────┘
```

**Geometry.** 128×128 tile, 64 MAC lanes, 2 passes. Lane `l` computes column `p·64 + l` on pass `p`. One full matrix-vector multiply takes 392 cycles, **7.8 µs at 50 MHz** (derived from clear, issue, pipeline drain and readout cycles, not issue cycles alone).

**Non-idealities, organized by timescale.** Each effect is injected where it has to be recomputed:

| Timescale | Injection site | Effects |
|---|---|---|
| Permanent (fixed when a cell is written) | Write path | Conductance quantization, device-to-device variation, stuck-at faults |
| Per access | Lane read path | Cycle-to-cycle read noise (per-lane LFSR) |
| Per operation | Accumulation | IR drop, ADC quantization |

The reset state is an ideal crossbar (`NOISE_EN = 0`), so the clean datapath can be proven bit-exact before any noise is turned on.

**The 9-bit rule.** Each MAX 10 multiplier block is either one 18×18 or two 9×9 multipliers. Every multiply in the design is kept at 9×9 signed so two lanes share a block; that is what makes 64 lanes fit in half the device's 144 blocks. The consequences (9-bit operands, read noise clamped to ±127, 16-bit cell-hash rounds, triangular rather than Gaussian D2D variation) are documented in [`fecim_pkg.sv`](rtl/fecim_pkg.sv) and enforced by elaboration checks in [`fecim_pkg_checks.sv`](rtl/fecim_pkg_checks.sv).

**Projected resources (semester 1 target, 64 lanes):** ~18,300 LEs (37%), 66 M9K (36%), 72 multiplier blocks (50%).

## Current state

As of the pre-alpha (early November 2026):

| Area | Status |
|---|---|
| Plan, protocol, RTL conventions, component specs | **Done.** Plan rev 4; register map reconciled across specs, package, RTL and model |
| `rtl/fecim_pkg.sv` (shared parameters, types, protocol enums, hash/CRC functions) | **Done** (rev 4.1) |
| RTL top level (`fecim_top.sv`) | **Wired.** Full hierarchy instantiated, A/B seam connected. Full-design lint fails until `mac_array` is updated for `mac_lane`'s new ports (Lane B) |
| UART (`baud_gen`, `uart_rx`, `uart_tx`) | **Implemented.** Fractional baud generator; `tb_uart` (260-byte loopback at 921600) passes; `tb_uart_edge` needs updating for `baud_gen`'s `baud_inc` port |
| Packet layer (`packet_parser`, `packet_tx`) | **Implemented.** CRC-8, length/range checks, timeout; `tb_packet_parser` and `tb_packet_tx` pass; `-Wall` lint cleanup pending |
| MAC lane (`mac_lane`) | **Implemented, clean datapath.** 9×9 signed multiply, 32-bit accumulator, drain shift; `tb_mac_lane` passes and the L0 co-sim harness agrees with the model every cycle |
| 9×9 multiplier packing | **Verified** in Quartus 25.1std: two signed 9×9 multiplies share one embedded multiplier block ([`quartus/reports/`](quartus/reports)) |
| Other RTL leaves (control FSM, config, write path, array, result buffer, …) | **Skeletons.** Ports defined, outputs tied off |
| A/B seam | Integration testbench drives Lane A and Lane B stubs through the frozen signal list; passes |
| C++ reference model | **Done for semester 1.** Primitives (cell hash, CRC-8, LFSR, lane seeding), `model_ideal`, and `model_exact` with all six non-idealities; the cycle-accurate `step()` (sequencer, 64-lane pipeline, drain, result buffer, argmax with runner-up, `CYCLE_CNT`) and the register interface (`set_reg` / `get_reg`). `compute()` and `step()` agree on every configuration tested; **135/135 unit tests pass** |
| Golden vectors, write path | **Done.** 6,560 cases over 35 register configurations (quant, D2D, stuck-at, combinations), plus an exhaustive `cell_hash16` table; independent Python generator cross-checked against `model_exact`, regeneration checked in CI |
| Golden vectors, read path | **Done.** Read noise (noise table, LFSR sequences, 21 `mac_lane` cases with noise), IR drop (exhaustive multiplier checksum, 7 `act_buffer` profiles), ADC (1,330 cases), and 17 whole computes mixing all six non-idealities up to the full 128×128 tile; independent Python generator cross-checked against `model_exact`, regeneration checked in CI |
| Golden vectors, single `mac_lane` (clean datapath) | **Done.** 261 directed and random cases, cross-checked against `model_exact`, regeneration checked in CI |
| Verilator co-simulation | **L0 passes at array level; full-top harness built.** `model/cosim/run_l0_array`: Verilated `mac_array` vs `ModelExact::step()`, all 64 lanes every cycle, RTL == `model_exact` == `model_ideal`, 1,000 random 128×128 matrices. `model/cosim/run_top` (C5): all of `fecim_top` over a bit-accurate virtual UART, every reply byte against the model. On the merged branches the protocol passes; every multi-row compute fails until `act_buffer` gets its second register (B5); L1/L2 wait on the Lane B non-idealities. See [`docs/reports/verification-report.md`](docs/reports/verification-report.md) |
| Device calibration | **Set A documented** (`device-model.md` §7.1): the traceable chain from Chatterjee et al. (IEEE TED 2022, TCAD) to `QUANT_LEVELS` 8, `QUANT_MULT` 9326, `D2D_SIGMA` 18, with swept ranges for what the paper doesn't report. **L3-validated** (`results/l3/`): D2D σ 77.8 mV against the paper's 78.75 mV. `gf28_hkmg` (Soliman et al., Nat. Commun. 2023) extracted, not yet documented |
| Python host package | **In progress.** Packet codec (CRC-8, framing), response decoder, loopback transport, weight mapping and sweep scaffolding with tests; packaging (`pyproject.toml`) and backends not yet |
| Quartus | Pin constraints and the DSP-packing experiment in repo; board build project script pending |
| Verification evidence | Coverage matrix with linked evidence for every cell ([`docs/verification/coverage-matrix.md`](docs/verification/coverage-matrix.md)); logs and how they were produced in [`results/`](results/README.md) |

**Next milestones**

1. **Hardware gate:** UART loopback and `IDENTIFY` response from the board at 921600 baud.
2. **L0 co-simulation gate:** Verilated RTL and `model_exact` agree cycle for cycle on the clean datapath (single lane and full array: done; through the real `control_fsm` and `act_buffer`: next, C5).
3. **MVP demo:** 64×64 tile, 32 lanes, quantization + D2D + stuck-at + read noise, digit classifier running on hardware.
4. **Semester 1 target:** full 128×128 tile with all six non-idealities, calibrated against at least one published parameter set.
5. **Semester 2:** multi-tile support, differential-pair modelling, retention drift, and a cross-process comparison across three published FeFET datasets.

## Repository layout

```
├── rtl/
│   ├── fecim_pkg.sv        single source of truth: parameters, types, encodings
│   ├── fecim_top.sv        top level, the only module that touches pins
│   ├── uart/ packet/ control/   host interface (Lane A)
│   └── array/ write/ result/    crossbar datapath (Lane B)
├── model/                  C++17 reference model, no dependencies (Lane C)
│   ├── include/fecim/      params, primitives, write path, model_ideal, model_exact
│   ├── src/  tests/
│   ├── examples/           fecim_demo (pre-alpha model demo)
│   └── cosim/              Verilator co-simulation: L0 (single lane, full array), full top (run_top)
├── tb/golden/              shared test fixtures, consumed by RTL, C++ and Python tests
├── sw/                     Python host package (Lane D)
│   └── fecim/parameter_sets/   one YAML per published device source
├── quartus/                Quartus project, constraints, reports
├── docs/plans and specs/   plan, protocol, per-lane specs, calibration notes
└── .github/workflows/ci.yml
```

## Building and testing

**C++ reference model** (requires CMake ≥ 3.16 and a C++17 compiler):

```bash
cmake -S model -B build
cmake --build build
./build/model_tests        # unit tests
./build/fecim_demo         # demo: clean path bit-exact, then quantization error at N levels
```

**Golden vectors** (Python 3, standard library only):

```bash
python3 tb/golden/mac_lane/gen_mac_lane_vectors.py --check   # verify committed files are current
python3 tb/golden/mac_lane/gen_mac_lane_vectors.py           # regenerate
python3 tb/golden/gen_read_path_vectors.py --check           # read noise, IR drop, ADC, whole computes
```

**RTL lint** (Verilator; the package must be listed first):

```bash
verilator --lint-only -Wall --top-module fecim_top \
  rtl/fecim_pkg.sv $(find rtl -name '*.sv' -not -name 'fecim_pkg.sv')
```

**RTL testbenches** (Verilator ≥ 5 for `--timing`; CI uses 5.020):

```bash
tb/run_sims.sh                 # all self-checking testbenches
tb/run_sims.sh tb_mac_lane     # or just one
```

**Co-simulation** (Verilated RTL against the C++ model; details in [`model/cosim/README.md`](model/cosim/README.md)):

```bash
make -C model/cosim                    # builds run_l0, run_l0_array and run_top
./model/cosim/run_l0_array 1 1000      # full-array L0 gate: [seed] [n] [rows] [cols]
./model/cosim/run_l0                   # single lane: [seed] [n_random]
python3 model/cosim/gen_top_stimulus.py --suite full -o stim.bin
./model/cosim/run_top stim.bin         # full top over a virtual UART: L0/L1/L2 + protocol
```

**Hardware against the model (L4)** and **calibration statistics (L3)**. Both need the host
package and the bit-exact reference behind the wire protocol
(`cmake --build build --target fecim_wire_model`):

```bash
python sw/examples/check_hw_vs_model.py --port COM6         # board vs model_exact, bit for bit
python sw/examples/check_hw_vs_model.py --backend rtl       # same check against the Verilated top
python sw/examples/check_hw_vs_model.py --backend sim       # self-check; add --mismatch to see a failure
python sw/examples/l3_validation.py                         # set A statistics -> results/l3/
```

The L4 script sends the same configuration, weights and inputs to both sides, through the
same driver. It compares every result column, `READ_ARGMAX` and `CYCLE_CNT`. It prints a
per-column table on any difference and logs to `results/l4/` with the commit and
`BUILD_ID`.

CI runs on every push and pull request:

- lint of the full design and of each module on its own;
- every testbench registered in `tb/run_sims.sh`;
- the model tests and every golden-vector freshness check;
- short L0 runs (array and single lane);
- the full-top protocol suite;
- the Python tests.

All of it is blocking except two full-top steps (clean computes, short L1/L2). Those are
non-blocking with a dated comment until the `act_buffer` fix and the Lane B non-idealities
land.

The full-top protocol step and the Python job need Zhiting's and Natalie's branches merged:
`packet_parser`/`readout_ser` and `sw/pyproject.toml` respectively.

## Hardware setup

- **Board:** Terasic DE10-Lite, MAX 10 `10M50DAF484C7G`, single 50 MHz clock domain.
- **Serial link:** the DE10-Lite's USB port is JTAG only, so a CP2102 or CH340 USB-UART dongle connects to the Arduino header:

  | Dongle | DE10-Lite | FPGA pin |
  |---|---|---|
  | TXD | `ARDUINO_IO[0]` (FPGA rxd) | `PIN_AB5` |
  | RXD | `ARDUINO_IO[1]` (FPGA txd) | `PIN_AB6` |
  | GND | GND | — |

  > ⚠️ **The header is 3.3 V.** Many dongles ship jumpered for 5 V, which can damage a MAX 10 I/O pin. Check the jumper and meter the idle TX line before connecting.

- **On-board controls:** `KEY[0]` reset, `KEY[1]` triggers a compute without a host; state is shown on the HEX displays and LEDs.

## Host protocol

8N1 UART, 115200 baud on reset, raisable at runtime (up to 921600). All multi-byte fields are little-endian.

```
Host → FPGA:  [0xA5][CMD:1][LEN:2][PAYLOAD:LEN][CRC-8]
FPGA → Host:  [0x5A][STATUS:1][LEN:2][PAYLOAD:LEN][CRC-8]
```

CRC-8/ATM (poly `0x07`, init `0x00`) over everything except the sync byte. Commands: `WRITE_WEIGHTS`, `WRITE_ACT`, `WRITE_ATTEN`, `SET_CONFIG`, `GET_CONFIG`, `COMPUTE`, `READ_RESULT`, `READ_ARGMAX`, `IDENTIFY`. The full specification, including the config register map, is in [`protocol.md`](docs/plans%20and%20specs/01-contract/protocol.md).

The planned Python API exposes the board and the C++ model through the same interface, with bit-identical results at a matched seed:

```python
xbar = Crossbar(backend="fpga", port="/dev/ttyUSB0")   # real board
xbar = Crossbar(backend="sim")                          # C++ reference model via pybind11
```

## Team

| Lane | Area | Owner |
|---|---|---|
| A | Host interface RTL: UART, packet parser, control FSM, integration | Zhiting Li |
| B | Array RTL: write path, MAC lanes, result buffer | Megan Mendez |
| C | Model and verification: C++ reference model, co-simulation, calibration | Ethan Ruddell |
| D | Host stack and application: Python driver, sweep harness, calibration | Natalie Poche |

## Documentation

- [Project plan](docs/plans%20and%20specs/00-plan/fecim-plan.md): architecture, schedule, risk register
- [Host protocol](docs/plans%20and%20specs/01-contract/protocol.md) and [RTL conventions](docs/plans%20and%20specs/01-contract/rtl-conventions.md)
- [Hardware verification errata](docs/plans%20and%20specs/01-contract/hardware-verification-errata.md): design figures checked against the DE10-Lite and MAX 10 manuals
- Component specs: [Lane A](docs/plans%20and%20specs/02-lane-a-interface), [Lane B](docs/plans%20and%20specs/03-lane-b-array)
- [Model and verification design](docs/plans%20and%20specs/04-lane-c-verification/model-verification-design.md)
- [Host driver](docs/plans%20and%20specs/05-lane-d-host/host-driver-spec.md) and [application](docs/plans%20and%20specs/05-lane-d-host/application-spec.md) specs
- Calibration: [device model](docs/plans%20and%20specs/06-physics-calibration/device-model.md), [cell physics derivation](docs/plans%20and%20specs/06-physics-calibration/cell-physics-derivation.md), [literature survey](docs/plans%20and%20specs/06-physics-calibration/literature-survey.md)

## Troubleshooting & Resolved Bugs

- [] **Golden Vector Fixture Format & Loader Drift**
  - *Symptom*: `tb/golden/packet_vectors.bin.hex` contained legacy pre-freeze format specs (CRC-16-CCITT, old opcodes, no LEN field) while test loader scripts incorrectly parsed comment lines or label tokens (e.g., `1B`, `2B`, `4B`) as hex bytes, silently disabling cross-language validation checks.
  - *Root Cause*: Outdated fixture encodings combined with lax string-parsing logic in `test_packet_vectors_integrity` / `test_transport_golden.py`.
  - *Resolution*: Updated vector files and parser loader scripts to enforce frozen protocol framing (`[A5][CMD][LEN:2][PAYLOAD][CRC-8/ATM]`) and properly skip non-hex comment lines and structural tokens.

- [x] **RTL `mac_array.sv` Port Mapping & CI Lint Failure**
  - *Symptom*: Full-design CI lint failed with 8 `PINNOTFOUND` errors, turning the `main` branch red for all developers.
  - *Root Cause*: `mac_array.sv` was wired to legacy skeleton signals (`lane_we`, `lane_sel`, `lane_waddr`, `lane_wdata`, `act`, `read_sigma`, `noise_seed`, `reseed`) instead of the updated `mac_lane` interface signals (`wt_we`, `wt_addr`, `wt_data`, `act_bcast`).
  - *Resolution*: Applied a port mapping fix in `mac_array.sv` to correctly connect the new `mac_lane` interface signals, restoring green CI status.

## License

[MIT](LICENSE) © 2026 Ethan Ruddell
