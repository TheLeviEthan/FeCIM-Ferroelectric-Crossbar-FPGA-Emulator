//=============================================================================
// result_buffer.sv -- Lane B. Column results, written by the drain.
// Spec: result-buffer-spec.md §2-4.
//
<<<<<<< HEAD
// Result buffer (one M9K, 256x32): written by the drain, read by readout_ser.
// Spec: result-buffer-spec.md
//=============================================================================

=======
// One M9K in 256x32 mode (TILE_COLS x ACC_W used). Simple dual-port: the drain
// writes, readout_ser reads; the two never overlap.
//
// Write: during DRAIN, one post-ADC word per cycle at
//   waddr = {pass_idx, drain_cnt} = p*NUM_LANES + l        (control FSM)
// Read : registered, one cycle: rdata is mem[raddr] from the previous cycle.
//        At ~4,340 clocks per UART byte the latency is invisible (§6).
//
// results_valid: cleared by CTRL[1] (clear_results) and at the start of every
// COMPUTE (run_start), set on compute_done. A READ_RESULT against an invalid
// buffer still returns data; the host sees results_valid in STATUS. While a
// compute runs results_valid is 0, which is what lets the parser refuse a
// mid-compute read with ST_BUSY (see docs/lane-b-verification-results.md).
// CTRL[1] does not zero the memory: the flag is sufficient (§10 Q4).
//
// result_seq (§4, STATUS[15:8]) is not here yet: config_regs has no input for
// it, and an unconnected port would break the -Wall top-level lint.
//=============================================================================
>>>>>>> fb591b2 (git apply _claude_xfer/lane-b-protected-files.patch)
module result_buffer
    import fecim_pkg::*;
(
    input  logic                clk,
    input  logic                rst_n,
    input  logic                clear_results,   // CTRL[1] strobe
    input  logic                run_start,       // 1-cycle pulse, IDLE -> CLEAR
    input  logic                compute_done,    // 1-cycle pulse in DONE

    // write port (drain)
    input  logic                we,
    input  logic [COL_AW-1:0]   waddr,
    input  logic [ACC_W-1:0]    wdata,

    // read port (readout_ser)
    input  logic [COL_AW-1:0]   raddr,
    output logic [ACC_W-1:0]    rdata,

    output logic                results_valid
);
    (* ramstyle = "M9K" *) logic [ACC_W-1:0] mem [TILE_COLS];

<<<<<<< HEAD
    localparam int MEM_DEPTH = 1 << COL_AW;

    // Simple dual-port RAM
    logic [ACC_W-1:0] mem [0:MEM_DEPTH-1];

    always_ff @(posedge clk) begin
        if (we) begin
            mem[waddr] <= wdata;
        end
        rdata <= mem[raddr];
    end

    // results_valid tracking
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            results_valid <= 1'b0;
        end else if (clear_results || run_start) begin
            results_valid <= 1'b0;
        end else if (compute_done) begin
            results_valid <= 1'b1;
        end
=======
    always_ff @(posedge clk) begin
        if (we) mem[waddr] <= wdata;
        rdata <= mem[raddr];
    end

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n)                          results_valid <= 1'b0;
        else if (clear_results || run_start) results_valid <= 1'b0;
        else if (compute_done)               results_valid <= 1'b1;
>>>>>>> fb591b2 (git apply _claude_xfer/lane-b-protected-files.patch)
    end

endmodule : result_buffer
