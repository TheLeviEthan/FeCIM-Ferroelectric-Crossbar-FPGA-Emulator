`timescale 1ns/1ps
//=============================================================================
// act_buffer.sv -- Lane B. Activation buffer + shared IR-drop attenuation.
// Spec: activation-buffer-spec.md §4, §6; mac-array-spec.md §8.
// Bit-exact to fecim::ir_attenuate() and tb/golden/ir_drop/.
//
<<<<<<< HEAD
// Activation buffer (M9K) plus shared IR-drop attenuation multiply in the broadcast path.
// Spec: activation-buffer-spec.md, mac-array-spec.md Â§8
//
// SKELETON. Port list is provisional -- confirm against the spec and the
// frozen A/B seam (top-level-spec Â§7.1) before implementing. Outputs are
// tied to safe idle values so the top level elaborates and lints cleanly.
=======
// Storage
//   act_mem   : TILE_ROWS x 8, unsigned 0..255, M9K. Written by WRITE_ACT
//               (bulk_target = TGT_ACT, bulk_addr = row) with NO transform:
//               activations are drive voltages, not stored conductance.
//   atten_rom : TILE_ROWS x 8, Q0.8, in flops so it can reset to all 255.
//               Written by WRITE_ATTEN (TGT_ATTEN = 2, bulk_addr = row).
//               255 is 0.996, NOT the identity; the identity is NOISE_EN.ir = 0.
//   Out-of-range bulk_addr is dropped (the parser range-checks, this is belt
//   and braces).
//
// Pipeline (activation-buffer-spec §4 -- matches the weight path):
//   N   : act_addr -> act M9K address; row registered alongside
//   N+1 : M9K out; IR multiply; broadcast register
//   N+2 : act_bcast valid at all lanes (2 cycles behind the weight address)
>>>>>>> fb591b2 (git apply _claude_xfer/lane-b-protected-files.patch)
//
// IR drop is applied ONCE here, to the activation, instead of to each of the
// 64 products: one shared 9x9 multiply instead of 64 (mac-array-spec §8):
//   act_atten = NOISE_EN.ir ? (act * atten_rom[row]) >> 8 : act
// It sits inside the existing N+1 stage, so LANE_PIPE_DEPTH is unchanged.
// If it ever fails timing, add a register on BOTH the activation and weight
// paths and raise LANE_PIPE_DEPTH -- never on one path alone (spec §6.2).
//
// "Algebraically identical" to per-product attenuation holds before the
// >> 8 floor, not after: w*((a*k)>>8) != (w*a*k)>>8 in the low bits. The
// model and the golden vectors attenuate the activation, as here; the report
// must describe it that way (tb/golden/ir_drop/README.md).
//=============================================================================
module act_buffer
    import fecim_pkg::*;
(
    input  logic                clk,
    input  logic                rst_n,

    // bulk stream (TGT_ACT, TGT_ATTEN)
    input  logic                bulk_we,
    input  bulk_target_e        bulk_target,
    input  logic [15:0]         bulk_addr,
    input  logic [7:0]          bulk_data,

    input  noise_en_t           noise_en,        // uses .ir
    input  logic [ROW_AW-1:0]   act_addr,        // cycle N, with seq_cnt
    output logic [ACT_W-1:0]    act_bcast        // cycle N+2, to every lane
);
    logic in_range;
    assign in_range = (bulk_addr < 16'(TILE_ROWS));

<<<<<<< HEAD
    (* ramstyle = "M9K" *) logic [ACT_W-1:0] act_mem [0:TILE_ROWS-1];
    always_ff @(posedge clk) begin
        if (bulk_we && (bulk_target == TGT_ACT))
            act_mem[bulk_addr[ROW_AW-1:0]] <= bulk_data;
        act_bcast <= act_mem[act_addr];
    end
=======
    //--- activation M9K: registered read, cycle N -> N+1 ---------------------
    (* ramstyle = "M9K" *) logic [ACT_W-1:0] act_mem [TILE_ROWS];
    logic [ACT_W-1:0]  act_rd;
    logic [ROW_AW-1:0] row_d1;

    always_ff @(posedge clk) begin
        if (bulk_we && bulk_target == TGT_ACT && in_range)
            act_mem[bulk_addr[ROW_AW-1:0]] <= bulk_data;
        act_rd <= act_mem[act_addr];
        row_d1 <= act_addr;
    end

    //--- attenuation table: flops, reset to all 255 --------------------------
    logic [7:0] atten_rom [TILE_ROWS];
    logic       atten_we;
    assign atten_we = bulk_we && (bulk_target == TGT_ATTEN) && in_range;

    genvar r;
    generate
    for (r = 0; r < TILE_ROWS; r = r + 1) begin : g_atten
        always_ff @(posedge clk or negedge rst_n) begin
            if (!rst_n)                                              atten_rom[r] <= 8'hFF;
            else if (atten_we && bulk_addr[ROW_AW-1:0] == ROW_AW'(r)) atten_rom[r] <= bulk_data;
        end
    end
    endgenerate

    //--- N+1: shared IR multiply, then the broadcast register ----------------
    // Both operands zero-extended to signed-positive: signed x signed, the
    // shared-signedness rule (fecim_pkg header). Product 0..65,025.
    logic signed [17:0] ir_prod;
    logic [7:0]         act_atten;

    assign ir_prod   = $signed({1'b0, act_rd}) * $signed({1'b0, atten_rom[row_d1]});
    assign act_atten = ir_prod[15:8];                  // floor, unsigned

    // Plain register with high fanout: Quartus duplicates it during fitting
    // (activation-buffer-spec §5). No reset, so it can be duplicated freely.
    always_ff @(posedge clk)
        act_bcast <= noise_en.ir ? act_atten : act_rd;

    // Bits that are zero by range, and enables that belong to other blocks.
    // (*unused* names are exempt from Verilator's UNUSEDSIGNAL; not a waiver.)
    logic unused_bits;
    assign unused_bits = ^{ir_prod[17:16], ir_prod[7:0],
                           noise_en.quant, noise_en.d2d, noise_en.read,
                           noise_en.stuck, noise_en.adc};
>>>>>>> fb591b2 (git apply _claude_xfer/lane-b-protected-files.patch)

endmodule : act_buffer
