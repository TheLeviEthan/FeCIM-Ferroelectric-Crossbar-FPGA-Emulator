`timescale 1ns/1ps
//=============================================================================
// read_noise.sv -- Lane B. Per-lane cycle-to-cycle read noise.
// Spec: mac-array-spec.md §5. Bit-exact to fecim::read_noise_q() and
// tb/golden/read_noise/.
//
<<<<<<< HEAD
// Per-lane read-noise generator: 32-bit Galois LFSR, bell-shaped sum, READ_SIGMA/512 scale, +/-127 clamp.
// Spec: mac-array-spec.md Â§5
//
// SKELETON. Port list is provisional -- confirm against the spec and the
// frozen A/B seam (top-level-spec Â§7.1) before implementing. Outputs are
// tied to safe idle values so the top level elaborates and lints cleanly.
=======
//   lfsr    : 32-bit Galois, x^32 + x^22 + x^2 + x + 1 (LFSR_TAPS)
//   seed    : (NOISE_SEED ^ LANE_SALT_C*LANE_ID) | 1   -- never all-zero
//   ih_sum  = lfsr[7:0] + lfsr[15:8] + lfsr[23:16] + lfsr[31:24]   0..1020
//   ih9     = (ih_sum - 510) >>> 1                                 -255..+255
//   scaled  = (ih9 * {0, READ_SIGMA}) >>> 9        READ_SIGMA/512, NOT Q1.8
//   noise_q = clamp(scaled, -127, +127)            keeps w + noise 9 bits
//
// The four bytes are slices of ONE LFSR state, so they are linearly related:
// the sum is zero-centred, bell-shaped and bounded, but NOT a true Irwin-Hall
// distribution. The two floor shifts also bias the mean by about -0.5 LSB
// (tb/golden/read_noise/README.md). Report measured moments; claim neither
// Gaussian nor Irwin-Hall.
>>>>>>> fb591b2 (git apply _claude_xfer/lane-b-protected-files.patch)
//
// Timing (mac-array-spec §5.2, §5.5; alignment agreed with Lane C):
//   cycle N   : advance (= acc_en) high; LFSR steps on the closing edge
//   cycle N+1 : sum, scale, clamp from the NEW state; registered into noise_q
//   cycle N+2 : noise_q valid for the w_n add in mac_lane
// So row r's sample comes from the state AFTER row r's step.
//
// The LFSR advances ONLY on `advance`, never free-running, and whether or not
// NOISE_EN.read is set: otherwise results would depend on host idle time and
// on the enable history, and the RTL-vs-model gate could not hold. Only reset
// and `reseed` reload it; a new NOISE_SEED with no reseed changes nothing.
//
// Cost: one 9x9 signed multiply (half a block, pairs with a neighbour lane's).
//=============================================================================
module read_noise
    import fecim_pkg::*;
#(
    parameter int LANE_ID = 0
)(
    input  logic                       clk,
    input  logic                       rst_n,
    input  logic [31:0]                noise_seed,
    input  logic                       reseed,
    input  logic                       advance,     // acc_en ONLY -- never free-run
    input  logic [SIGMA_W-1:0]         sigma,       // {1'b0, READ_SIGMA[7:0]}, /512
    output logic signed [NOISE_W-1:0]  noise_q      // registered, clamped +/-NOISE_CLAMP
);
    // Elaboration-time constant: decorrelation costs no hardware.
    localparam logic [31:0] LANE_SALT = LANE_SALT_C * 32'(LANE_ID);

    logic [31:0] seed_eff;
    assign seed_eff = (noise_seed ^ LANE_SALT) | 32'd1;

    logic [31:0] lfsr;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n)       lfsr <= seed_eff;
        else if (reseed)  lfsr <= seed_eff;
        else if (advance) lfsr <= lfsr[0] ? ((lfsr >> 1) ^ LFSR_TAPS) : (lfsr >> 1);
    end

    //--- uniform bytes -> bell-shaped, 9 bits (§5.3) -------------------------
    logic [9:0]          ih_sum;
    logic signed [10:0]  ih_centered;
    logic signed [8:0]   ih9;

    assign ih_sum      = 10'(lfsr[7:0]) + 10'(lfsr[15:8]) + 10'(lfsr[23:16]) + 10'(lfsr[31:24]);
    assign ih_centered = $signed({1'b0, ih_sum}) - 11'sd510;
    assign ih9         = 9'(ih_centered >>> 1);                    // floor

    //--- scale by READ_SIGMA/512 and clamp (§5.3-5.4) -------------------------
    logic signed [17:0]  prod;
    logic signed [8:0]   scaled;                                   // -128..+127

    assign prod   = ih9 * $signed(sigma);                          // 9x9 signed
    assign scaled = 9'(prod >>> 9);                                // floor; |prod| <= 65,025

    // Quartus Standard can't parse -9'(x); precompute the clamp bounds.
    localparam logic signed [8:0] CLAMP9 = 9'(NOISE_CLAMP);
    localparam logic signed [7:0] CLAMP8 = 8'(NOISE_CLAMP);

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) noise_q <= '0;
        else        noise_q <= (scaled >  CLAMP9) ?  CLAMP8 :
                               (scaled < -CLAMP9) ? -CLAMP8 :
                                                    scaled[7:0];
    end

endmodule : read_noise
