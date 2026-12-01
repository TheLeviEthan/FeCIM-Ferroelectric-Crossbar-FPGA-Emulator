//=============================================================================
// tb_cycle_count.sv -- full-tile COMPUTE latency of the real control_fsm.
//
// Pulses start_compute with active_rows = active_cols = 128 and measures
//   (a) testbench clock edges from the start_compute edge to compute_done
//   (b) control_fsm's own cycle_cnt (the value REG_CYCLE_CNT returns on HW)
// Latency is set entirely by control_fsm's schedule (CLEAR, row issue,
// LANE_PIPE_DEPTH hold, drain per pass), so the datapath is not needed here.
//=============================================================================
`timescale 1ns/1ps
module tb_cycle_count;
    import fecim_pkg::*;

    logic clk = 0, rst_n = 0;
    always #10 clk = ~clk;                       // 50 MHz

    logic        start_compute = 0;
    logic [15:0] active_rows = 16'(TILE_ROWS), active_cols = 16'(TILE_COLS);
    logic [SEQ_AW-1:0] seq_cnt;  logic [ROW_AW-1:0] act_addr;
    logic acc_clear, acc_en, shift_en, drain_we, compute_busy, compute_done, run_start;
    logic [COL_AW-1:0] drain_addr;  ctrl_state_e state;  logic [31:0] cycle_cnt;

    control_fsm dut (
        .clk, .rst_n, .soft_reset(1'b0), .start_compute, .manual_compute(1'b0),
        .active_rows, .active_cols, .seq_cnt, .act_addr, .acc_clear, .acc_en,
        .shift_en, .drain_we, .drain_addr, .state, .compute_busy, .compute_done,
        .run_start, .cycle_cnt
    );

    int edges, drains;
    always @(posedge clk) if (drain_we) drains++;

    initial begin
        repeat (3) @(negedge clk); rst_n = 1;
        repeat (3) @(negedge clk);
        start_compute = 1; @(negedge clk); start_compute = 0;
        edges = 1;                                // the edge that sampled start
        while (!compute_done) begin
            @(negedge clk); edges++;
            if (edges > 10000) begin $display("FAIL: compute_done never asserted"); $finish; end
        end
        @(negedge clk);                           // cycle_cnt updates with compute_done
        $display("tile %0dx%0d, %0d lanes, LANE_PIPE_DEPTH=%0d", TILE_ROWS, TILE_COLS, NUM_LANES, LANE_PIPE_DEPTH);
        $display("start_compute -> compute_done : %0d cycles = %0.2f us @ 50 MHz", edges, edges*0.02);
        $display("control_fsm cycle_cnt (REG_CYCLE_CNT): %0d", cycle_cnt);
        if (drains == TILE_COLS) $display("PASS tb_cycle_count: %0d columns drained", drains);
        else                     $display("FAIL tb_cycle_count: drained %0d columns, expected %0d", drains, TILE_COLS);
        $finish;
    end
endmodule
