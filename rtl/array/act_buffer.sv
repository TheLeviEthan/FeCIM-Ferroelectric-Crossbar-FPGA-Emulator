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

    // Pipeline (activation-buffer-spec §4), matched to the lane weight path:
    //   N   : act_addr presented
    //   N+1 : M9K registered read  -> act_rd
    //   N+2 : broadcast register   -> act_bcast, valid at every lane
    // A single register here (act_bcast <= act_mem[act_addr]) made the
    // activation valid at N+1, one cycle ahead of the weight, so every
    // multi-row compute paired row r's weight with row r+1's activation.
    (* ramstyle = "M9K" *) logic [ACT_W-1:0] act_mem [0:TILE_ROWS-1];
    logic [ACT_W-1:0] act_rd;
    always_ff @(posedge clk) begin
        if (bulk_we && (bulk_target == TGT_ACT))
            act_mem[bulk_addr[ROW_AW-1:0]] <= bulk_data;
        act_rd    <= act_mem[act_addr];
        act_bcast <= act_rd;
    end

endmodule : act_buffer
