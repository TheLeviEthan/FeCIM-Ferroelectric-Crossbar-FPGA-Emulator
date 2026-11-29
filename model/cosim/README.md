# model/cosim

Verilator co-simulation: steps the RTL and the C++ reference model together and
requires them to agree exactly. Owned by Lane C.

Three harnesses:

| Harness | DUT | Model side | Status |
|---|---|---|---|
| `run_top` | **all of `fecim_top`**, driven through its UART pins | `ModelExact` behind the host protocol, reply by reply | **L1 / L2 gate**: built and validated; see the status below |
| `run_l0_array` | `mac_array`: 64 lanes and the drain chain | `ModelExact::step()`, every cycle | **L0 gate, full array**: passes |
| `run_l0` | one `mac_lane` (`LANE_ID`, default 5) | stored weights through a small mirror, every cycle | single-lane slice, kept for lane-level edge cases |

## `run_top`: full top over a virtual UART (L1, L2)

The whole design, the way the board sees it. `gen_top_stimulus.py` writes request frames
with **the host package's own encoder** (`sw/fecim/protocol.py`, `build_packet`), so Lane D's
encoder is tested against the real parser. `run_top` then, for each frame:

1. bit-bangs it into `ARDUINO_IO0`: 8N1, LSB first, at the current `BAUD_INC`;
2. receives the reply on `ARDUINO_IO1`, sampling mid-bit;
3. decodes the same frame, applies it to `ModelExact` (`set_reg`, `write_*`,
   `start_compute` + `step`, `results`, `argmax`) and builds the expected reply;
4. compares the two byte for byte.

On a mismatch it names the case, the frame index, the command, the byte offset, the field
and both values. For `READ_RESULT` that includes the column and both int32 values:

```
FAIL  L0 clean 128x128                                                             86 frames
        first of 4 mismatching frames: frame 152 (READ_RESULT, case frame 77): byte 5
        (column 0 byte 1): rtl 0x59, model 0xE1; column 0: rtl -42634, model 57718
```

A failing case doesn't stop the run. Every case re-programs every register, its weights and
the LFSRs, so each case starts from scratch. The exit code is 1 if any case failed.

**Bring-up and ordering.** These follow the real driver:

- `IDENTIFY` at the reset rate (115200).
- Then `SET_CONFIG BAUD_INC = 32768`. That gives 32 clocks per bit, exact, about 13.5×
  faster. The RTL applies the new `BAUD_INC` before `packet_tx` starts, so the reply to that
  write comes back at the **new** rate. The harness handles this in one place: its receiver
  switches before the frame is sent and its transmitter after.
- Write-time settings go in before the weights they apply to.
- `CTRL[2]` reseed goes right before every `COMPUTE`.

**Reply fields the model can't know:**

| Field | Handling |
|---|---|
| `IDENTIFY` CRC error count | **predicted**: counted from the frames the stimulus sends with a bad CRC |
| `IDENTIFY` framing errors, timeouts | **predicted as 0**: the virtual UART is clean and never stalls mid-frame |
| `STATUS[5]` last error | **predicted**: the parser's `err_latched` is sticky from the first error reply until reset |
| `STATUS[15:8]` `result_seq` | **masked** (`kMaskResultSeq`): `config_regs` ties it to 0 because there's no port from the result buffer yet. Every masked read is counted and printed with the model's value. Delete the mask when the port lands. |

**Suites** (`gen_top_stimulus.py --suite …`):

| Suite | Contents | Cases | Run time |
|---|---|---|---|
| `full` | protocol + L0 128×128 + the §6.2 corners (argmax ties, one-hot rows 0/127) + every L1 row (`model-verification-design` §6.1) + L2 with 100 random all-six configurations + clean and all-six at 8×8 / 32×32 / 48×48 / 128×128 | 139 | 38 s, 86 M cycles |
| `protocol` | bring-up, baud switch, register map, every error path (a one-row compute for the partial-write rule) | 3 | 1 s |
| `ci` | protocol + short L0 + argmax ties + three L1 rows + 5 random L2 | 16 | 4 s |
| `clean` | protocol + every clean (`NOISE_EN = 0`) compute: 1×1 to 128×128, two-pass, odd sizes, the §6.2 corners | 15 | 5 s, 13 M cycles |
| `l0`, `l1`, `l2`, `sizes` | the parts on their own | | |

The protocol cases cover:

- link bring-up and the baud switch;
- register defaults;
- a bad CRC, both on a register write (not applied) and on a weight chunk (still streamed
  into memory, protocol §4.1);
- an unknown opcode;
- writes to `STATUS`, `CYCLE_CNT` and unmapped or reserved addresses;
- a wrong length for each command;
- `LEN > MAX_PAYLOAD`;
- every `READ_RESULT` range error;
- the CRC error counter and `last_err`;
- value filters and field masks;
- `CTRL` clear-results and soft reset.

```bash
make -C model/cosim run_top
python3 model/cosim/gen_top_stimulus.py --suite full -o stim.bin && ./model/cosim/run_top stim.bin
./model/cosim/run_top stim.bin --quiet      # only failing cases and the summary
./model/cosim/run_top stim.bin --stop       # stop at the first mismatch
```

### Status on 29 Nov 2026

`run_top` needs the whole design, which exists only by merging the four branches. It was
run against a **local integration**:

- `Ethan` `9503ecd` + `Zhiting` `abd44df` + `Natalie` `af05be9`;
- `write_path` taken from `Zhiting`, because Megan's B1 `write_path` (`8071075`) has
  different ports from what `fecim_top` instantiates: `wt_we` / `wt_addr` / `wt_data` /
  `busy` against `lane_*`, `d2d_sigma`, `stuck_rate`.

Results:

1. **`act_buffer` is one cycle early, and every compute with more than one row is wrong.**
   The `act_buffer` in `fecim_top` is still the skeleton plus a single register.
   activation-buffer-spec §4 and `mac_lane` need `act_bcast` in N+2, after an M9K read
   register and a broadcast register. So row r is multiplied by activation r+1, and the last
   row reuses its own. On the integration, the `clean` suite fails 10 of 15 cases: every
   multi-row compute. Five cases pass: the 1×1 case, the three protocol cases, and the
   all-zero argmax corner, where any activation gives zero. **The v0.2
   release bitstream is built from this RTL** (`0b6bbd5`).
2. **With that one register added** (scratch copy only; the fix belongs to Megan, B5), the
   `clean` suite passes 15/15: the protocol, every clean shape, both passes and the corners.
3. **`full`, with the register added: 16 pass, 123 fail.** Every failure is a non-ideality
   that isn't implemented in RTL on any branch: `read_noise` outputs 0, `adc_quant` passes
   values through, `act_buffer` has no IR, and the `write_path` in the top has no
   quantization, D2D or stuck-at. Every L1 row passes exactly where its setting is a no-op
   (D2D σ = 0, stuck 0 %, ADC 24 bits) and fails everywhere else. L1/L2 can't go green
   until B1 (merged and wired), B4, B5 and the ADC land.

**In CI** (`cosim` job):

- The `protocol` suite is **blocking**. It passes on the integration as it is.
- `clean` and `ci` run **non-blocking**, with dated comments, until the `act_buffer` fix
  and the Lane B non-idealities land.
- Then delete the two `continue-on-error` lines.

### Mutation check (full top)

Seven one-line bugs were injected into a scratch copy of the integration, with the
`act_buffer` register added, and `run_top` was run on the `clean` suite. All seven were
caught:

| Injected bug | First report |
|---|---|
| activation sign-extended in `mac_lane` (**the live demo**) | `L0 clean 128x128`, `READ_RESULT` column 0: rtl −42634, model 57718 |
| `READ_RESULT` bytes big-endian (`readout_ser`) | `protocol: register filters`, `READ_RESULT` column 0: rtl −1, model −128 |
| argmax ties keep the highest index | `corner argmax: five columns tied`: `READ_ARGMAX` `max_idx` rtl 4, model 0 |
| argmax ignores `ACTIVE_COLS` | `corner argmax: five columns tied`: `READ_ARGMAX` `max_idx` rtl 0x3C, model 0 |
| CRC error counter not incremented | `protocol: error paths`: `IDENTIFY` `crc_err_cnt` rtl 0, model 1 |
| `READ_RESULT` range check off by one | `READ_RESULT` status rtl 0x05, model 0x00 |
| pipeline hold one cycle short (`control_fsm`) | `protocol: register filters`, `READ_RESULT` column 0: rtl 0, model −128 |

The argmax-tie bug was missed at first: random tiles never tie exactly, which is why the
suites now include the directed tie cases.

## `run_l0_array`: the full-array L0 gate

Runs the Verilated `mac_array` in lockstep with `ModelExact::step()` on the clean datapath
(`NOISE_EN = 0`):

| Level | Compared | On mismatch prints |
|---|---|---|
| Every cycle, every lane | `w_n`, then `prod`, then `acc` (upstream first), plus `chain_out` | matrix, cycle, FSM state, `seq_cnt`, lane, signal, both values |
| Every COMPUTE | results drained from the RTL chain == `ModelExact::results()` == `model_ideal` (fed the weights as written) | matrix, column, all three values |

How it works:

- **The harness plays `control_fsm` and `act_buffer`.** It drives `seq_cnt`, `acc_clear`,
  `acc_en` and `shift_en` from `ModelExact::ctrl()` before each edge. It drives
  `act_bcast` itself, `kActDelay = 2` edges after the row was issued
  (activation-buffer-spec §4), and `0xA5` on every other cycle, which the lanes must
  ignore. So it tests the array, not the FSM or the activation buffer; that is C5. Don't
  read a green L0 as "the full design works".
- **Lane internals** are read through Verilator's `--public-flat-rw` scope table
  (`TOP.mac_array.g_lane[l].u_lane` → `w_n`, `prod`, `acc`). The RTL has no probe ports.
  If a signal or the generate block is renamed, the harness stops at start-up and names
  it.
- **Every matrix rewrites the whole physical tile** through `lane_we` / `lane_sel` /
  `lane_waddr` (16,384 writes), whatever the active size. The cells outside the active
  region then hold junk that must not leak in.
- **The stimulus** is:
  - rails: ±127/−128 × 255 over every row, alternating sign by column;
  - a column ramp: a distinct value per column, to expose drain order and lane-select
    slips;
  - then random tiles. Every fourth random tile keeps the weights and changes only the
    activations, to check retention.

### Run

```bash
make -C model/cosim run_l0_array
./model/cosim/run_l0_array [seed] [n] [rows] [cols]   # default: seed 1, 50 random, 128 x 128
./model/cosim/run_l0_array 1 1000                     # the C4 gate
./model/cosim/run_l0_array 7 100 48 48                # any active tile size
```

**Runtime** (Verilator 5.020, `-O2`, one core): build about 9 s. The full gate,
`run_l0_array 1 1000`, takes 12 s: 1,002 computes, 16.8 M cycles and 76.5 M checks. Most
of those cycles are the weight writes. 100 matrices at 8×8, 48×48 or 64×64 take about 1 s
each. CI runs 50 matrices at 128×128 and at 48×100.

### Mutation check

Nine bugs were injected one at a time into a scratch copy of the RTL, then
`run_l0_array 1 20` was run. Each was caught at the first cycle where it shows:

| Injected bug | Reported at |
|---|---|
| activation sign-extended (`act9 = {act[7], act}`) | `rails`, ACC, seq_cnt 3: lane 0 `prod` |
| `lane_sel` bits rotated in `mac_array`'s write address | `rails`, settle after programming: lane 1 `w_n` |
| pipeline one stage short (accumulate on `v2`) | `rails`, first DRAIN cycle: lane 0 `acc` |
| drain chain reversed | `rails`, DRAIN: lane 0 `acc` |
| pass bit dropped in the lane's write decode | `rails`, ACC pass 1 (seq_cnt 130): lane 0 `w_n` |
| weight alignment register skipped (`w_n` from `w_rd`) | `column ramp`, ACC: lane 0 `w_n` |
| product sampled on `v1` | `rails`, ACC seq_cnt 2: lane 0 `prod` |
| drain chain tail wraps instead of shifting in 0 | `rails`, DRAIN: lane 63 `acc` |
| lane decode off by one | `rails`, settle after programming: lane 0 `w_n` |

## `run_l0`: single lane

Verilates one `mac_lane` and checks it on the clean datapath at two levels:

| Level | Compared | On mismatch prints |
|---|---|---|
| Every clock cycle | DUT accumulator vs a model-side mirror: products from `model_exact`'s stored weights, retired `LANE_PIPE_DEPTH` cycles after issue, RTL priority clear > accumulate > shift | test, pass, cycle, both values |
| Every pass | DUT `acc_out` vs `model_exact::compute()` vs `model_ideal` (fed the weights as written) | test, pass, all three values |

What `run_l0_array` cannot reach lives here. The array harness drives the lane through a
real sequencer, so the following never happen there:

- clear/accumulate/shift collisions;
- idle gaps between issued rows;
- a shift load followed by a hold.

Tests:

- accumulator rails;
- a whole-tile write;
- a reread without rewriting;
- random weights, active rows and idle gaps;
- shift load and hold;
- the priority collisions above.

It was mutation-checked against seven injected `mac_lane` bugs; each failed with the
cycle named.

```bash
make -C model/cosim run_l0
./model/cosim/run_l0 [seed] [n]      # default seed 1, 200 random tests
make -C model/cosim clean && make -C model/cosim run_l0 LANE_ID=63
```

## Build notes

- `run_top` Verilates every module under `rtl/` except `rtl/demo/`, with `--top-module
  fecim_top`. It builds in about 9 s.
- The stimulus generator loads `sw/fecim/protocol.py` by path, so it needs only Python 3:
  no pyserial, no `pip install`.

- `make -C model/cosim` builds both. `make -C model/cosim VFLAGS=-Wno-fatal` keeps
  building while an RTL edit has lint warnings.
- Needs Verilator ≥ 5 and a C++17 compiler.
- If the checkout path contains a space (Verilator refuses to build there), the Makefile
  stages the sources to `$TMPDIR/fecim-cosim-$USER/<target>`, builds there and copies the
  binary back. Both harnesses do this.

## Next

- **B4:** when `read_noise` lands in `mac_lane`, add a noisy mode, with `NOISE_EN.read`
  and the LFSR compared per lane through `ModelExact::lane().lfsr`. `run_l0.cpp` needs
  updating in the same PR if the lane ports change.
- **`run_top` green:** once the Lane B blocks are merged and wired into `fecim_top`, run
  `--suite full`. When it passes, make the CI step blocking (C7).
