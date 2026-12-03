`timescale 1ns/1ps
//=============================================================================
// tb_ab_integration.sv -- B7: the A/B seam with the REAL Lane B modules.
//
// B side (real RTL): write_path, act_buffer, mac_array (64 x mac_lane with
// read_noise), adc_quant, result_buffer, argmax_unit -- wired exactly as in
// rtl/fecim_top.sv.
//
// A side: control_fsm is still a Lane A skeleton, so the sequencing is driven
// here by `compute()`, written to control-fsm-spec §3-4 (one CLEAR cycle,
// active_rows issue cycles, LANE_PIPE_DEPTH hold, NUM_LANES drain cycles per
// pass with drain_addr = {pass, cnt}, run_start / compute_done pulses). When
// control_fsm lands, define USE_CONTROL_FSM and replace compute()'s body with
// a start_compute pulse; every check below stays as it is. The stub-based
// predecessor is kept, for reference only, as tb_ab_stub_integration.sv.
//
// Tests, in order (the golden cases need a freshly reset design: the
// per-lane LFSRs carry state from case to case):
//   1. tb/golden/mvm: 17 whole computes, every mix of the six non-idealities,
//      including all six on at 128x128 twice without reseed. Exact.
//   2. Clean MVMs, 48x48, 64x64, 128x128, random, vs sums computed here.
//      Argmax / runner-up checked against the same results.
//   3. Broadcast integrity (activation-buffer-spec §9.5): all-ones weights,
//      every column equals the sum of the activations.
//   4. Drain ordering (mac-array-spec §12 test 8): a distinct known value per
//      column lands at its own result-buffer address.
//   5. Pipeline alignment (activation-buffer-spec §9.3-9.4): identity weights,
//      one-hot activation swept over all 128 rows, including the last row.
//   6. IR factorization (§12 test 10, as amended in tb/golden/ir_drop/README):
//      RTL equals the attenuate-the-activation reference exactly; the
//      difference from the expensive per-product reference is measured.
//=============================================================================
module tb_ab_integration;
    import fecim_pkg::*;

    logic clk = 0, rst_n = 0;
    always #10 clk = ~clk;                          // 50 MHz

    //--- A-side drive (seam signals, top-level-spec §7.1) ---------------------
    logic                bulk_we = 0;
    bulk_target_e        bulk_target = TGT_WEIGHTS;
    logic [15:0]         bulk_addr = '0;
    logic [7:0]          bulk_data = '0;
    logic [SEQ_AW-1:0]   seq_cnt = '0;
    logic [ROW_AW-1:0]   act_addr = '0;
    logic                acc_clear = 0, acc_en = 0, shift_en = 0;
    logic                drain_we = 0;
    logic [COL_AW-1:0]   drain_addr = '0;
    logic                run_start = 0, compute_done = 0, clear_results = 0, reseed = 0;
    // config register values
    noise_en_t           noise_en = NOISE_NONE;
    logic [7:0]          quant_levels = 8'd255;
    logic [15:0]         quant_mult = 16'd257;
    logic [SIGMA_W-1:0]  d2d_sigma = '0, read_sigma = '0;
    logic [31:0]         noise_seed = '0;
    logic [4:0]          adc_bits = 5'(ACC_USED_W);
    logic [16:0]         stuck_rate = '0;
    logic [15:0]         active_rows = 16'(TILE_ROWS), active_cols = 16'(TILE_COLS);

    //--- B side: real modules, wired as fecim_top -----------------------------
    logic                lane_we;
    logic [LANE_AW-1:0]  lane_sel;
    logic [SEQ_AW-1:0]   lane_waddr;
    logic [WEIGHT_W-1:0] lane_wdata;
    logic [ACT_W-1:0]    act_bcast;
    logic [ACC_W-1:0]    chain_out, adc_out;
    logic [COL_AW-1:0]   result_raddr = '0;
    logic [ACC_W-1:0]    result_rdata;
    logic                results_valid;
    logic [COL_AW-1:0]   argmax_idx;
    logic [ACC_W-1:0]    argmax_val, argmax_second;

    write_path u_write_path (
        .clk, .rst_n, .bulk_we, .bulk_target, .bulk_addr, .bulk_data,
        .noise_en, .quant_levels, .quant_mult, .d2d_sigma,
        .noise_seed_lo(noise_seed[15:0]), .stuck_rate,
        .lane_we, .lane_sel, .lane_waddr, .lane_wdata
    );
    act_buffer u_act_buffer (
        .clk, .rst_n, .bulk_we, .bulk_target, .bulk_addr, .bulk_data,
        .noise_en, .act_addr, .act_bcast
    );
    mac_array u_mac_array (
        .clk, .rst_n, .lane_we, .lane_sel, .lane_waddr, .lane_wdata,
        .seq_cnt, .act_bcast, .noise_en, .read_sigma, .noise_seed, .reseed,
        .acc_clear, .acc_en, .shift_en, .chain_out
    );
    adc_quant u_adc_quant (.noise_en, .adc_bits, .acc_in(chain_out), .adc_out);
    result_buffer u_result_buffer (
        .clk, .rst_n, .clear_results, .run_start, .compute_done,
        .we(drain_we), .waddr(drain_addr), .wdata(adc_out),
        .raddr(result_raddr), .rdata(result_rdata), .results_valid
    );
    argmax_unit u_argmax (
        .clk, .rst_n, .clear(run_start), .active_cols,
        .in_valid(drain_we), .in_idx(drain_addr), .in_val(adc_out),
        .argmax_idx, .argmax_val, .argmax_second
    );

    int errors = 0;

    //=========================================================================
    // A-side tasks (drive on negedge; DUT samples on posedge)
    //=========================================================================
    task automatic bulk(bulk_target_e t, int a, int d);
        bulk_we = 1; bulk_target = t; bulk_addr = 16'(a); bulk_data = 8'(d);
        @(negedge clk);
        bulk_we = 0;
    endtask

    task automatic flush_writes();                  // write_path latency is 5
        repeat (8) @(negedge clk);
    endtask

    task automatic do_reseed();
        reseed = 1; @(negedge clk); reseed = 0;
    endtask

    // One COMPUTE, per control-fsm-spec §3-4.
    task automatic compute();
        int rows   = int'(active_rows);
        int passes = (int'(active_cols) + NUM_LANES - 1) / NUM_LANES;
        run_start = 1; @(negedge clk); run_start = 0;          // IDLE -> CLEAR
        for (int p = 0; p < passes; p++) begin
            acc_clear = 1; @(negedge clk); acc_clear = 0;      // CLEAR, 1 cycle
            for (int r = 0; r < rows; r++) begin               // ACC: issue rows
                seq_cnt  = SEQ_AW'(p * TILE_ROWS + r);
                act_addr = ROW_AW'(r);
                acc_en   = 1;
                @(negedge clk);
            end
            acc_en = 0;
            repeat (LANE_PIPE_DEPTH) @(negedge clk);           // ACC: pipeline hold
            for (int k = 0; k < NUM_LANES; k++) begin          // DRAIN
                // The write captures lane 0's value at the same edge that
                // shifts lane 1 into lane 0, so shift_en and drain_we are high
                // together for all NUM_LANES cycles.
                shift_en = 1; drain_we = 1;
                drain_addr = COL_AW'(p * NUM_LANES + k);
                @(negedge clk);
            end
            shift_en = 0; drain_we = 0;
        end
        compute_done = 1; @(negedge clk); compute_done = 0;    // DONE
    endtask

    // raddr driven at negedge E_c is latched at the next posedge, so rdata
    // at E_{c+1} is mem[c]: one cycle of read latency.
    task automatic read_results(int n, output int y [TILE_COLS]);
        for (int c = 0; c < n; c++) begin
            result_raddr = COL_AW'(c);
            @(negedge clk);
            y[c] = int'(result_rdata);
        end
    endtask

    // Compare results 0..n-1 and argmax against exp[].
    task automatic check(string name, int n, ref int exp_y [TILE_COLS]);
        int y [TILE_COLS];
        int emax = -2147483648, esec = -2147483648, eidx = 0, bad = 0;
        if (results_valid !== 1'b1) begin $display("ERROR %s: results_valid low", name); errors++; end
        read_results(n, y);
        for (int c = 0; c < n; c++)
            if (y[c] != exp_y[c]) begin
                if (bad < 4) $display("ERROR %s col %0d: got %0d exp %0d", name, c, y[c], exp_y[c]);
                bad++;
            end
        for (int c = 0; c < n; c++) if (exp_y[c] > emax) emax = exp_y[c];
        for (int c = n - 1; c >= 0; c--) if (exp_y[c] == emax) eidx = c;
        for (int c = 0; c < n; c++) if (c != eidx && exp_y[c] > esec) esec = exp_y[c];
        if (int'(argmax_idx) != eidx || int'(argmax_val) != emax || int'(argmax_second) != esec) begin
            $display("ERROR %s argmax: idx %0d val %0d sec %0d, exp %0d %0d %0d", name,
                     argmax_idx, $signed(argmax_val), $signed(argmax_second), eidx, emax, esec);
            bad++;
        end
        errors += bad;
        if (bad == 0) $display("PASS %s: %0d columns + argmax", name, n);
    endtask

    //=========================================================================
    // Reference data for the directed tests
    //=========================================================================
    int W [TILE_ROWS][TILE_COLS];
    int A [TILE_ROWS];
    int K [TILE_ROWS];

    task automatic load_tile(int rows, int cols);
        for (int c = 0; c < cols; c++)
            for (int r = 0; r < rows; r++) bulk(TGT_WEIGHTS, c*TILE_ROWS + r, W[r][c]);
        for (int r = 0; r < rows; r++) bulk(TGT_ACT, r, A[r]);
        flush_writes();
    endtask

    function automatic void ref_mvm(int rows, int cols, bit ir, ref int y [TILE_COLS]);
        for (int c = 0; c < cols; c++) begin
            y[c] = 0;
            for (int r = 0; r < rows; r++)
                y[c] += W[r][c] * (ir ? ((A[r] * K[r]) >> 8) : A[r]);
        end
    endfunction

    task automatic set_tile(int rows, int cols);
        active_rows = 16'(rows); active_cols = 16'(cols);
    endtask

    //=========================================================================
    // golden whole computes
    //=========================================================================
    localparam int MVM_N = 17;
    logic [31:0] mc [1 + MVM_N * 12];
    logic [31:0] md [1 + 34192];

    initial begin
        int y [TILE_COLS];
        $readmemh("tb/golden/mvm/cases.hex", mc);
        $readmemh("tb/golden/mvm/data.hex",  md);
        if (mc[0] != MVM_N || md[0] != 34192) $fatal(1, "FAIL golden mvm header mismatch");
        repeat (5) @(negedge clk);
        rst_n = 1;
        @(negedge clk);

        //--- 1. golden whole computes, fresh design ---------------------------
        begin
            int n_ok = 0;
            for (int i = 0; i < MVM_N; i++) begin
                int f  = 1 + i * 12;
                int rows = int'(mc[f+0]), cols = int'(mc[f+1]);
                logic [31:0] flags = mc[f+10];
                int d  = 1 + int'(mc[f+11]);
                int bad = 0;
                set_tile(rows, cols);
                noise_en     = noise_en_t'(mc[f+2][5:0]);
                quant_levels = mc[f+3][7:0];
                quant_mult   = mc[f+4][15:0];
                d2d_sigma    = {1'b0, mc[f+5][7:0]};
                read_sigma   = {1'b0, mc[f+6][7:0]};
                noise_seed   = mc[f+7];
                adc_bits     = mc[f+8][4:0];
                stuck_rate   = mc[f+9][16:0];
                @(negedge clk);
                if (flags[1]) begin
                    for (int c = 0; c < cols; c++)
                        for (int r = 0; r < rows; r++) bulk(TGT_WEIGHTS, c*TILE_ROWS + r, int'(md[d++][7:0]));
                end
                if (flags[2]) for (int r = 0; r < rows; r++)      bulk(TGT_ACT,   r, int'(md[d++][7:0]));
                if (flags[3]) for (int r = 0; r < TILE_ROWS; r++) bulk(TGT_ATTEN, r, int'(md[d++][7:0]));
                flush_writes();
                if (flags[0]) do_reseed();
                compute();
                read_results(cols, y);
                for (int c = 0; c < cols; c++)
                    if (y[c] != int'(md[d + c])) begin
                        if (bad < 3) $display("ERROR mvm case %0d col %0d: got %0d exp %0d", i, c, y[c], $signed(md[d+c]));
                        bad++;
                    end
                if (bad == 0) n_ok++; else errors += bad;
            end
            $display("%s golden mvm: %0d/%0d whole computes (all six non-idealities, model_exact)",
                     n_ok == MVM_N ? "PASS" : "FAIL", n_ok, MVM_N);
        end

        // Back to an ideal crossbar for the directed tests.
        noise_en = NOISE_NONE; adc_bits = 5'(ACC_USED_W);

        //--- 2. clean MVMs ----------------------------------------------------
        begin
            int sizes [3] = '{48, 64, 128};
            foreach (sizes[s]) begin
                int n = sizes[s];
                for (int r = 0; r < TILE_ROWS; r++) begin
                    A[r] = $urandom_range(255);
                    for (int c = 0; c < TILE_COLS; c++) W[r][c] = int'($urandom_range(255)) - 128;
                end
                set_tile(n, n);
                load_tile(n, n);
                compute();
                ref_mvm(n, n, 0, y);
                check($sformatf("clean %0dx%0d", n, n), n, y);
            end
        end

        //--- 3. broadcast integrity: all-ones weights ----------------------------
        set_tile(TILE_ROWS, TILE_COLS);
        for (int r = 0; r < TILE_ROWS; r++) begin
            A[r] = $urandom_range(255);
            for (int c = 0; c < TILE_COLS; c++) W[r][c] = 1;
        end
        load_tile(TILE_ROWS, TILE_COLS);
        compute();
        ref_mvm(TILE_ROWS, TILE_COLS, 0, y);
        for (int c = 1; c < TILE_COLS; c++)
            if (y[c] != y[0]) $fatal(1, "FAIL reference broken");
        check("broadcast integrity (all-ones weights, every column = sum of acts)", TILE_COLS, y);

        //--- 4. drain ordering: a distinct known value per column ----------------
        for (int r = 0; r < TILE_ROWS; r++) begin
            A[r] = (r == 0) ? 1 : 0;
            for (int c = 0; c < TILE_COLS; c++) W[r][c] = (r == 0) ? (c - 64) : 0;
        end
        load_tile(TILE_ROWS, TILE_COLS);
        compute();
        ref_mvm(TILE_ROWS, TILE_COLS, 0, y);
        check("drain ordering (column c holds c-64, both passes)", TILE_COLS, y);

        //--- 5. alignment: identity x one-hot, every row --------------------------
        begin
            int bad0 = errors;
            for (int r = 0; r < TILE_ROWS; r++)
                for (int c = 0; c < TILE_COLS; c++) W[r][c] = (r == c) ? 1 : 0;
            for (int c = 0; c < TILE_COLS; c++)
                for (int r = 0; r < TILE_ROWS; r++) bulk(TGT_WEIGHTS, c*TILE_ROWS + r, W[r][c]);
            for (int k = 0; k < TILE_ROWS; k++) begin
                int yy [TILE_COLS];
                for (int r = 0; r < TILE_ROWS; r++) begin A[r] = (r == k) ? 200 : 0; bulk(TGT_ACT, r, A[r]); end
                flush_writes();
                compute();
                read_results(TILE_COLS, yy);
                for (int c = 0; c < TILE_COLS; c++)
                    if (yy[c] != ((c == k) ? 200 : 0)) begin
                        if (errors - bad0 < 4) $display("ERROR one-hot k=%0d col %0d = %0d", k, c, yy[c]);
                        errors++;
                    end
            end
            if (errors == bad0) $display("PASS alignment: identity x one-hot, k = 0..%0d (last row included)", TILE_ROWS-1);
        end

        //--- 6. IR factorization ------------------------------------------------
        begin
            longint max_diff = 0;
            int y_pp [TILE_COLS];
            noise_en = NOISE_NONE; noise_en.ir = 1;
            for (int r = 0; r < TILE_ROWS; r++) begin
                A[r] = $urandom_range(255); K[r] = $urandom_range(128, 255);
                for (int c = 0; c < TILE_COLS; c++) W[r][c] = int'($urandom_range(255)) - 128;
            end
            load_tile(TILE_ROWS, TILE_COLS);
            for (int r = 0; r < TILE_ROWS; r++) bulk(TGT_ATTEN, r, K[r]);
            flush_writes();
            compute();
            ref_mvm(TILE_ROWS, TILE_COLS, 1, y);                     // attenuate the activation
            check("IR factorization vs attenuate-the-activation reference", TILE_COLS, y);
            for (int c = 0; c < TILE_COLS; c++) begin               // expensive per-product reference
                longint s = 0;
                for (int r = 0; r < TILE_ROWS; r++) s += (longint'(W[r][c]) * A[r] * K[r]) >>> 8;
                y_pp[c] = int'(s);
                if ((s - y[c] < 0 ? y[c] - s : s - y[c]) > max_diff) max_diff = (s - y[c] < 0 ? y[c] - s : s - y[c]);
            end
            $display("MOMENT IR factorization: RTL == attenuate-activation reference exactly; vs per-product reference max |diff| = %0d accumulator counts over %0d columns (floor placement, documented)",
                     max_diff, TILE_COLS);
            noise_en = NOISE_NONE;
        end

        //--- results_valid around a compute ------------------------------------
        clear_results = 1; @(negedge clk); clear_results = 0;
        if (results_valid !== 1'b0) begin $display("ERROR CTRL[1] did not clear results_valid"); errors++; end

        $display("==============================================");
        if (errors == 0) begin
            $display("PASS tb_ab_integration: real write_path, act_buffer, mac_array, adc_quant, result_buffer, argmax_unit");
            $display("NOTE A side is the spec sequencer in this tb; control_fsm is still a Lane A skeleton");
            $finish;
        end else $fatal(1, "FAIL tb_ab_integration: %0d errors", errors);
    end

    initial begin
        #200_000_000;
        $fatal(1, "FAIL TIMEOUT");
    end
endmodule : tb_ab_integration
