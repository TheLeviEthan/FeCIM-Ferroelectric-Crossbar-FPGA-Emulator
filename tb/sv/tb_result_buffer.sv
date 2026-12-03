//=============================================================================
// tb_result_buffer.sv -- B6: result_buffer + argmax_unit (result-buffer-spec §9).
//
//   1. Mapping: a distinct value per column lands at its address and reads
//      back with one cycle of latency (§9.1).
//   2. Multi-pass: pass 1 writes 64..127 and leaves pass 0 untouched (§9.2).
//   3. results_valid: 0 at reset, cleared by run_start and by clear_results
//      (CTRL[1]), set by compute_done, low for the whole compute; contents
//      persist across re-reads (§9.7).
//   4. argmax vs a reference over 10,000 random vectors with forced ties,
//      runner-up value, masking at active_cols = 48 and 1 (§9.3-9.5).
// The drain order through the real shift chain is tb_ab_integration's job
// (mac-array-spec §12 test 8).
//=============================================================================
`timescale 1ns/1ps
module tb_result_buffer;
    import fecim_pkg::*;

    logic clk = 1'b0, rst_n = 1'b0;
    always #10 clk = ~clk;

    logic              clear_results = 0, run_start = 0, compute_done = 0;
    logic              we = 0;
    logic [COL_AW-1:0] waddr = '0, raddr = '0;
    logic [ACC_W-1:0]  wdata = '0, rdata;
    logic              results_valid;
    logic [15:0]       active_cols = 16'(TILE_COLS);
    logic [COL_AW-1:0] argmax_idx;
    logic [ACC_W-1:0]  argmax_val, argmax_second;

    result_buffer u_rb (.clk, .rst_n, .clear_results, .run_start, .compute_done,
                        .we, .waddr, .wdata, .raddr, .rdata, .results_valid);
    argmax_unit   u_am (.clk, .rst_n, .clear(run_start), .active_cols,
                        .in_valid(we), .in_idx(waddr), .in_val(wdata),
                        .argmax_idx, .argmax_val, .argmax_second);

    int errors = 0;

    task automatic pulse(ref logic s);
        s = 1; @(negedge clk); s = 0;
    endtask

    task automatic drain(int first, int n, ref int vals [TILE_COLS]);
        for (int c = first; c < first + n; c++) begin
            we = 1; waddr = COL_AW'(c); wdata = 32'(vals[c]);
            @(negedge clk);
        end
        we = 0;
    endtask

    task automatic read_word(int a, output int v);
        raddr = COL_AW'(a);
        @(negedge clk);                 // registered read: one cycle
        v = int'(rdata);
    endtask

    initial begin
        int vals [TILE_COLS];
        int v;
        repeat (3) @(negedge clk); rst_n = 1; @(negedge clk);

        //--- 3a. reset state -------------------------------------------------
        if (results_valid !== 1'b0) begin $display("ERROR results_valid after reset"); errors++; end

        //--- 1 + 2. mapping and multi-pass ----------------------------------
        foreach (vals[c]) vals[c] = 32'h1000_0000 + c * 32'h0001_0101 - (c[0] ? 32'h2000_0000 : 0);
        pulse(run_start);
        if (results_valid !== 1'b0) begin $display("ERROR results_valid during compute"); errors++; end
        drain(0, NUM_LANES, vals);                         // pass 0
        if (results_valid !== 1'b0) begin $display("ERROR results_valid during drain"); errors++; end
        drain(NUM_LANES, NUM_LANES, vals);                 // pass 1
        pulse(compute_done);
        if (results_valid !== 1'b1) begin $display("ERROR results_valid not set by compute_done"); errors++; end
        for (int c = 0; c < TILE_COLS; c++) begin
            read_word(c, v);
            if (v != vals[c]) begin $display("ERROR col %0d read %08h exp %08h", c, v, vals[c]); errors++; end
        end
        // persistence: read again, same data, still valid
        for (int c = TILE_COLS-1; c >= 0; c -= 7) begin
            read_word(c, v);
            if (v != vals[c]) begin $display("ERROR re-read col %0d", c); errors++; end
        end
        if (results_valid !== 1'b1) begin $display("ERROR results_valid dropped on read"); errors++; end
        if (errors == 0) $display("PASS mapping: %0d distinct columns, both passes, re-read persistent", TILE_COLS);

        //--- 3b. clear and run_start -------------------------------------------
        pulse(clear_results);
        if (results_valid !== 1'b0) begin $display("ERROR CTRL[1] did not clear results_valid"); errors++; end
        pulse(run_start); pulse(compute_done);
        if (results_valid !== 1'b1) begin $display("ERROR valid after second compute"); errors++; end
        pulse(run_start);
        if (results_valid !== 1'b0) begin $display("ERROR run_start did not clear results_valid"); errors++; end
        pulse(compute_done);
        if (errors == 0) $display("PASS results_valid: reset, run_start, CTRL[1], compute_done");

        //--- 4. argmax ------------------------------------------------------
        for (int t = 0; t < 10_000; t++) begin
            int ac   = (t % 5 == 0) ? 48 : (t % 97 == 0) ? 1 : TILE_COLS;
            int emax = -2147483648, esec = -2147483648, eidx = 0;
            int range_ = (t % 3 == 0) ? 7 : 2_000_000;      // small range -> many ties
            active_cols = 16'(ac);
            foreach (vals[c]) vals[c] = int'($urandom_range(2*range_)) - range_;
            if (t % 11 == 0) begin                          // forced tie for first place
                int a = $urandom_range(ac - 1), b = $urandom_range(ac - 1);
                vals[a] = range_ + 5; vals[b] = range_ + 5;
            end
            if (ac < TILE_COLS)                             // garbage beyond active_cols
                for (int c = ac; c < TILE_COLS; c++) vals[c] = 2147483647;
            // Independent reference: max, its FIRST index (numpy.argmax),
            // then the largest value after removing one copy of the max.
            for (int c = 0; c < ac; c++) if (vals[c] > emax) emax = vals[c];
            for (int c = ac - 1; c >= 0; c--) if (vals[c] == emax) eidx = c;
            for (int c = 0; c < ac; c++) if (c != eidx && vals[c] > esec) esec = vals[c];
            pulse(run_start);
            drain(0, TILE_COLS, vals);
            if (int'(argmax_idx) != eidx || int'(argmax_val) != emax || int'(argmax_second) != esec) begin
                if (errors < 10) $display("ERROR argmax t=%0d ac=%0d: idx %0d val %0d sec %0d, exp %0d %0d %0d",
                    t, ac, argmax_idx, $signed(argmax_val), $signed(argmax_second), eidx, emax, esec);
                errors++;
            end
        end
        if (errors == 0) $display("PASS argmax: 10,000 vectors, ties (lowest index), runner-up, masking at 48 and 1");

        if (errors == 0) begin $display("PASS tb_result_buffer"); $finish; end
        else $fatal(1, "FAIL tb_result_buffer: %0d errors", errors);
    end
endmodule : tb_result_buffer
