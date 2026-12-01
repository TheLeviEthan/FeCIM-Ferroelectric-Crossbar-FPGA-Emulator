//=============================================================================
// write_path.sv -- Lane B. Programming-time non-idealities on weight writes.
// Spec: write-path-spec.md §3-6. Bit-exact to model/src/write_path.cpp and
// tb/golden/write_path/ (the vectors are the pass criterion).
//
// One shared instance upstream of every lane's weight-memory write port.
// Stage order mirrors the physical programming sequence (spec §3):
//
//   S1 capture + filter (TGT_WEIGHTS, in range)    hash round 1 operand
//   S2 level = (u * N) >> 8                        hash round 1 multiply
//   S3 u_q = (level * QUANT_MULT) >> 8   [quant]   hash round 2 multiply
//   S4 w + D2D offset, saturating        [d2d]
//   S5 stuck-at override                 [stuck]   lane decode, outputs
//
// Latency is 5 cycles from bulk_we to lane_we, IDENTICAL with every enable
// clear: each stage's bypass is a mux, never a shorter path (spec §6.1).
// addr travels with the data, so the parser's live address is never used at
// the write port. Bytes arrive ~4,340 cycles apart at 115200 baud; the
// pipeline is deep for timing, not throughput. Writes and COMPUTE never
// overlap (host lockstep), so no busy output is needed.
//
// Conventions fixed by the model (tb/golden/write_path/README.md):
//   * Quantization is ((level * QUANT_MULT) >> 8) - 128, NOT rounded. For
//     some N (10, 255) the top level is +126, not +127. Earlier revisions of
//     this file rounded (+128) to reach +127; that disagreed with model_exact.
//   * Hashes use the GLOBAL cell address (bulk_addr = col*TILE_ROWS + row)
//     and seed noise_seed[15:0] ^ SEED_D2D / SEED_STUCK.
//   * D2D: ih9 = h[7:0] + h[15:8] - 255 (triangular, Irwin-Hall n = 2), scaled
//     (ih9 * D2D_SIGMA) >>> 8, SATURATING add to +127 / -128, never wrap.
//     Triangular n = 2 replaced the earlier Irwin-Hall n = 4 deliberately:
//     16-bit hash rounds cost 1 multiplier block each, a 32-bit hash 4, and
//     16 bits give only two bytes. The report must disclose it (spec §5.1).
//   * Stuck-at: hit when h_stuck < STUCK_RATE[15:0] (strict). Mode [16]:
//     0 -> 0, 1 -> +/-127 with the sign from h_d2d[15] (1 = -127). The D2D
//     hash is computed for the sign even when NOISE_EN.d2d is clear. Stuck
//     overrides quantization and D2D.
//
// Multipliers (spec §8): u*N and ih9*sigma are 9x9 signed (pack 2/block);
// level*QUANT_MULT is 9x17 (1 block); the two hashes are 16x16 x2 each
// (4 blocks). Six blocks total. All operands signed or zero-extended to
// signed-positive -- the shared-signedness rule in fecim_pkg.
//=============================================================================
module write_path
    import fecim_pkg::*;
(
    input  logic                       clk,
    input  logic                       rst_n,

    // bulk stream from packet_parser
    input  logic                       bulk_we,
    input  bulk_target_e               bulk_target,
    input  logic [15:0]                bulk_addr,      // col*TILE_ROWS + row
    input  logic [7:0]                 bulk_data,      // int8 weight

    // config (register values; change only between writes)
    input  noise_en_t                  noise_en,       // uses .quant .d2d .stuck
    input  logic [7:0]                 quant_levels,   // N, 2..255
    input  logic [15:0]                quant_mult,     // round(255*256/(N-1)), Q8.8
    input  logic [SIGMA_W-1:0]         d2d_sigma,      // {1'b0, D2D_SIGMA[7:0]}, /256
    input  logic [15:0]                noise_seed_lo,  // NOISE_SEED[15:0]; [31:16] never reach here
    input  logic [16:0]                stuck_rate,     // [15:0] threshold /65536, [16] mode

    // to the lane array (mac-array-spec §10)
    output logic                       lane_we,
    output logic [LANE_AW-1:0]         lane_sel,       // col mod NUM_LANES
    output logic [SEQ_AW-1:0]          lane_waddr,     // {pass, row}
    output logic [WEIGHT_W-1:0]        lane_wdata      // int8, two's complement
);
    localparam int CELL_AW = ROW_AW + COL_AW;          // 14
    localparam int NCELLS  = TILE_ROWS * TILE_COLS;

    // ---- hash helpers: the two halves of fecim_pkg::cell_hash16 ----------
    // Split across S1->S2 and S2->S3 so no stage chains two 16x16 multiplies.
    function automatic logic [15:0] hash_round1(input logic [15:0] x);
        logic [15:0] h;
        h = x * HASH_C0;
        return h ^ (h >> 7);
    endfunction

    function automatic logic [15:0] hash_round2(input logic [15:0] x);
        logic [15:0] h;
        h = x * HASH_C1;
        return h ^ (h >> 9);
    endfunction

    //=========================================================================
    // S1: accept weights only, in range. Latch the write-time enables with
    // the data so a stage never mixes two configurations.
    //=========================================================================
    logic                v1;
    logic [CELL_AW-1:0]  a1;
    logic [7:0]          w1;
    logic                q1, d1, s1;
    logic [15:0]         hd1, hs1;                     // hash operands, addr ^ seed

    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) v1 <= 1'b0;
        else        v1 <= bulk_we && (bulk_target == TGT_WEIGHTS)
                                  && ({1'b0, bulk_addr} < 17'(NCELLS));

    always_ff @(posedge clk) begin
        a1  <= bulk_addr[CELL_AW-1:0];
        w1  <= bulk_data;
        q1  <= noise_en.quant;
        d1  <= noise_en.d2d;
        s1  <= noise_en.stuck;
        hd1 <= bulk_addr ^ (noise_seed_lo ^ SEED_D2D);
        hs1 <= bulk_addr ^ (noise_seed_lo ^ SEED_STUCK);
    end

    //=========================================================================
    // S2: level = (u * N) >> 8, u = w + 128 (flip the MSB: offset binary).
    //=========================================================================
    logic signed [8:0]  u9, n9;
    logic signed [17:0] lvl_full;                      // full product width: an
    assign u9       = $signed({1'b0, w1 ^ 8'h80});     // SV multiply is only as wide
    assign n9       = $signed({1'b0, quant_levels});   // as its context
    assign lvl_full = u9 * n9;                         // 0..65,025

    logic               v2, q2, d2, s2;
    logic [CELL_AW-1:0] a2;
    logic [7:0]         w2, lvl2;
    logic [15:0]        hd2, hs2;

    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) v2 <= 1'b0;
        else        v2 <= v1;

    always_ff @(posedge clk) begin
        a2   <= a1;  w2 <= w1;  q2 <= q1;  d2 <= d1;  s2 <= s1;
        lvl2 <= lvl_full[15:8];                        // 0..N-1
        hd2  <= hash_round1(hd1);
        hs2  <= hash_round1(hs1);
    end

    //=========================================================================
    // S3: u_q = (level * QUANT_MULT) >> 8, keep [7:0], back to int8.
    // A mismatched N / QUANT_MULT pair wraps exactly as the model does.
    //=========================================================================
    // Keep [7:0] of (level*mult) >> 8, i.e. product bits [15:8]. The higher
    // bits are non-zero only for a mismatched N / QUANT_MULT pair, which wraps
    // exactly as the model does.
    logic signed [25:0] sc_full;
    logic [7:0]         wq;
    assign sc_full = $signed({1'b0, lvl2}) * $signed({1'b0, quant_mult});
    assign wq      = sc_full[15:8] ^ 8'h80;            // u_q - 128

    logic               v3, d3, s3;
    logic [CELL_AW-1:0] a3;
    logic [7:0]         w3;
    logic [15:0]        h_d2d3, h_stuck3;

    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) v3 <= 1'b0;
        else        v3 <= v2;

    always_ff @(posedge clk) begin
        a3       <= a2;  d3 <= d2;  s3 <= s2;
        w3       <= q2 ? wq : w2;                      // bypass, latency-matched
        h_d2d3   <= hash_round2(hd2);
        h_stuck3 <= hash_round2(hs2);
    end

    //=========================================================================
    // S4: D2D offset. Triangular draw from two hash bytes, scaled by
    // D2D_SIGMA/256, saturating add (spec §5.1-5.2).
    //=========================================================================
    logic [8:0]         ih_sum;
    logic signed [8:0]  ih9;
    logic signed [17:0] d2d_prod;
    logic signed [9:0]  d2d_scaled;                    // -255..+254
    logic signed [10:0] w_sum;
    logic [7:0]         w_var;

    assign ih_sum     = {1'b0, h_d2d3[7:0]} + {1'b0, h_d2d3[15:8]};   // 0..510
    assign ih9        = $signed(ih_sum) - 9'sd255;                    // -255..+255
    assign d2d_prod   = ih9 * $signed(d2d_sigma);                     // 9x9 signed
    assign d2d_scaled = 10'(d2d_prod >>> 8);                          // floor
    assign w_sum      = 11'($signed(w3)) + 11'(d2d_scaled);
    assign w_var      = (w_sum >  11'sd127) ? 8'h7F :
                        (w_sum < -11'sd128) ? 8'h80 : w_sum[7:0];

    logic               v4, s4;
    logic [CELL_AW-1:0] a4;
    logic [7:0]         w4;
    logic [15:0]        h_stuck4;
    logic               rail_neg4;

    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) v4 <= 1'b0;
        else        v4 <= v3;

    always_ff @(posedge clk) begin
        a4        <= a3;  s4 <= s3;
        w4        <= d3 ? w_var : w3;                  // bypass, latency-matched
        h_stuck4  <= h_stuck3;
        rail_neg4 <= h_d2d3[15];                       // rail sign, d2d enable or not
    end

    //=========================================================================
    // S5: stuck-at override, lane-select decode, output registers.
    // Lane l owns columns {l, l+NUM_LANES, ...}: lane = col mod NUM_LANES,
    // pass = col div NUM_LANES -- wire slices, NUM_LANES being a power of two.
    //=========================================================================
    logic       stuck_hit;
    logic [7:0] w_stuck, w5;

    assign stuck_hit = h_stuck4 < stuck_rate[15:0];    // strict: rate 0 never hits
    assign w_stuck   = !stuck_rate[16] ? 8'h00 :       // mode 0: stuck-at-zero
                       rail_neg4       ? 8'h81 :       // mode 1: -127
                                         8'h7F;        //         +127
    assign w5        = (s4 && stuck_hit) ? w_stuck : w4;

    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) lane_we <= 1'b0;
        else        lane_we <= v4;

    always_ff @(posedge clk) begin
        lane_sel   <= a4[ROW_AW +: LANE_AW];
        lane_waddr <= {a4[CELL_AW-1 -: SEQ_AW-ROW_AW], a4[ROW_AW-1:0]};
        lane_wdata <= w5;
    end

<<<<<<< HEAD
    assign busy = v1 | v2 | v3 | v4 | (|wt_we);
=======
    // Read-time enables belong to the lanes, act_buffer and ADC, not here.
    // (Verilator exempts *unused* names from UNUSEDSIGNAL; no waiver needed.)
    // Product bits outside the kept slices are zero by range (or wrap, above).
    logic unused_bits;
    assign unused_bits = ^{noise_en.read, noise_en.ir, noise_en.adc,
                           lvl_full[17:16], lvl_full[7:0],
                           sc_full[25:16], sc_full[7:0]};
>>>>>>> fb591b2 (git apply _claude_xfer/lane-b-protected-files.patch)

endmodule : write_path
