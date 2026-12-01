//=============================================================================
// tb_mac_lane.sv -- mac_lane, clean and with read noise (B4).
//
//   1. Directed clean tests on lane 0 (headroom, one-hot first/last row,
//      random both passes, idle gap, lane select, hold/shift/clear).
//   2. tb/golden/mac_lane: all 261 clean vectors, noise off, act_bcast = 0xA5
//      when no row is in flight (a misaligned lane picks up garbage).
//   3. tb/golden/read_noise lane cases on lanes 0, 5 and 63, run in file
//      order without reset (LFSR state carries over), with reseed and
//      NOISE_EN.read from each case's flags.
//   4. Permanent assertion (mac-array-spec §12 test 6): w_n == w + noise
//      computed wide, and inside 9 bits signed, on every cycle of every lane.
//   5. mac-array-spec §12 test 7, accumulator headroom at the exact worst
//      case: noise forced to -127 / +127 on every row (an LFSR cannot be made
//      to produce that), weights -128 / +127, act 255, all 128 rows, same
//      sign. Results -8,323,200 and +8,290,560: no overflow, and inside the
//      ADC's ACC_USED_W = 24-bit signed full scale.
//
// Stimulus on negedge; DUT samples on posedge. act_bcast reaches the lane two
// cycles behind w_addr, as the activation M9K + broadcast register do.
//=============================================================================
`timescale 1ns/1ps
module tb_mac_lane;
    import fecim_pkg::*;
    `include "mac_lane_vectors.svh"
    `include "read_noise_vectors.svh"

    localparam int NL = 3;
    localparam int IDS [NL] = '{0, 5, 63};
    localparam logic [7:0] GARBAGE = 8'hA5;

    logic clk = 1'b0, rst_n = 1'b0;
    always #10 clk = ~clk;                          // 50 MHz

    // per-instance stimulus
    logic                       wt_we     [NL];
    logic [ROW_AW+COL_AW-1:0]   wt_addr   [NL];
    logic signed [WEIGHT_W-1:0] wt_data   [NL];
    logic [SEQ_AW-1:0]          w_addr    [NL];
    logic                       acc_clear [NL], acc_en [NL], shift_en [NL], reseed [NL];
    noise_en_t                  noise_en  [NL];
    logic [SIGMA_W-1:0]         read_sigma[NL];
    logic [31:0]                noise_seed[NL];
    logic signed [ACC_W-1:0]    shift_in  [NL], acc_out [NL];
    // activation for the row issued this cycle; delayed 2 cycles to the lane
    logic                       act_v     [NL];
    logic [ACT_W-1:0]           act_now   [NL];
    logic                       act_v1    [NL];
    logic [ACT_W-1:0]           act_d1    [NL], act_bcast [NL];

    int errors = 0;

    for (genvar g = 0; g < NL; g++) begin : g_dut
        mac_lane #(.LANE_ID(IDS[g])) dut (
            .clk, .rst_n,
            .wt_we(wt_we[g]), .wt_addr(wt_addr[g]), .wt_data(wt_data[g]),
            .w_addr(w_addr[g]), .act_bcast(act_bcast[g]),
            .noise_en(noise_en[g]), .read_sigma(read_sigma[g]),
            .noise_seed(noise_seed[g]), .reseed(reseed[g]),
            .acc_clear(acc_clear[g]), .acc_en(acc_en[g]),
            .shift_en(shift_en[g]), .shift_in(shift_in[g]), .acc_out(acc_out[g])
        );

        always_ff @(posedge clk) begin
            act_v1[g]    <= act_v[g];
            act_d1[g]    <= act_now[g];
            act_bcast[g] <= act_v1[g] ? act_d1[g] : GARBAGE;
        end

        // §12 test 6: w_n is exactly w + noise and never leaves 9 bits signed.
        always @(posedge clk) if (rst_n) begin
            automatic int w    = int'(dut.w_align);
            automatic int nz   = int'(dut.noise_term);
            automatic int sum  = w + nz;
            if (sum != int'(dut.w_n) || sum < -256 || sum > 255) begin
                $display("ERROR lane %0d: w_n %0d != w %0d + noise %0d (9-bit range violated)",
                         IDS[g], dut.w_n, w, nz);
                errors++;
            end
        end
    end

    //--- helpers (all take the instance index g) -----------------------------
    task automatic write_w(int g, int col, int row, int val);
        wt_we[g] = 1; wt_addr[g] = (ROW_AW+COL_AW)'(col*TILE_ROWS + row); wt_data[g] = WEIGHT_W'(val);
        @(negedge clk);
        wt_we[g] = 0;
    endtask

    task automatic clear(int g);
        acc_clear[g] = 1; @(negedge clk); acc_clear[g] = 0;
    endtask

    // Issue rows[0..n-1] of pass p; acts[] gives each row's activation.
    task automatic issue(int g, int p, int n, ref logic [7:0] acts [TILE_ROWS], input int gap_at = -1);
        for (int r = 0; r < n; r++) begin
            if (r == gap_at) begin acc_en[g] = 0; act_v[g] = 0; repeat (5) @(negedge clk); end
            w_addr[g] = SEQ_AW'(p*TILE_ROWS + r);
            acc_en[g] = 1; act_v[g] = 1; act_now[g] = acts[r];
            @(negedge clk);
        end
        acc_en[g] = 0; act_v[g] = 0;
        repeat (LANE_PIPE_DEPTH) @(negedge clk);    // exact depth: catches off-by-one
    endtask

    //=========================================================================
    // 1. Directed clean tests, lane 0 (unchanged intent from week 2)
    //=========================================================================
    int         w_ref   [PASSES][TILE_ROWS];
    logic [7:0] act_vec [TILE_ROWS];

    task automatic load_weights();
        for (int p = 0; p < PASSES; p++)
            for (int r = 0; r < TILE_ROWS; r++)
                write_w(0, p*NUM_LANES, r, w_ref[p][r]);
    endtask

    function automatic longint expected(int p);
        longint s = 0;
        for (int r = 0; r < TILE_ROWS; r++)
            s += longint'(w_ref[p][r]) * longint'(int'(act_vec[r]));  // act is unsigned
        return s;
    endfunction

    task automatic run_and_check(string name, int gap_at = -1);
        for (int p = 0; p < PASSES; p++) begin
            clear(0);
            issue(0, p, TILE_ROWS, act_vec, gap_at);
            if (longint'(acc_out[0]) !== expected(p)) begin
                $error("%s pass %0d: got %0d, expected %0d", name, p, acc_out[0], expected(p));
                errors++;
            end
        end
    endtask

    task automatic fill(int w0, int w1, int a);
        for (int r = 0; r < TILE_ROWS; r++) begin
            w_ref[0][r] = w0; w_ref[1][r] = w1; act_vec[r] = 8'(a);
        end
    endtask

    //=========================================================================
    // golden files
    //=========================================================================
    logic [31:0] mc [MACV_CASES_DEPTH];
    logic [31:0] mr [MACV_ROWS_DEPTH];
    logic [31:0] nc [RNV_CASES_DEPTH];
    logic [31:0] nr [RNV_ROWS_DEPTH];

    initial begin
        for (int g = 0; g < NL; g++) begin
            wt_we[g] = 0; acc_clear[g] = 0; acc_en[g] = 0; shift_en[g] = 0; reseed[g] = 0;
            wt_addr[g] = '0; wt_data[g] = '0; w_addr[g] = '0; shift_in[g] = '0;
            noise_en[g] = NOISE_NONE; read_sigma[g] = '0; noise_seed[g] = '0;
            act_v[g] = 0; act_now[g] = '0;
        end
        foreach (act_vec[r]) act_vec[r] = '0;
        $readmemh("tb/golden/mac_lane/cases.hex",         mc);
        $readmemh("tb/golden/mac_lane/rows.hex",          mr);
        $readmemh("tb/golden/read_noise/lane_cases.hex",  nc);
        $readmemh("tb/golden/read_noise/lane_rows.hex",   nr);
        if (mc[0] != MACV_N_CASES || nc[0] != RNV_N_CASES) $fatal(1, "FAIL golden header mismatch");
        repeat (3) @(negedge clk); rst_n = 1; @(negedge clk);

        //--- 1. directed ------------------------------------------------------
        // Accumulator headroom: +127 x 255 x 128 = 4,145,280; -128 -> -4,177,920
        fill(127, -128, 255); load_weights(); run_and_check("extremes");
        for (int t = 0; t < 2; t++) begin                // one-hot first/last row
            automatic int k = (t == 0) ? 0 : TILE_ROWS-1;
            fill(100, -77, 0); act_vec[k] = 8'd255;
            load_weights(); run_and_check($sformatf("one-hot row %0d", k));
        end
        for (int t = 0; t < 50; t++) begin               // random, both passes
            for (int r = 0; r < TILE_ROWS; r++) begin
                w_ref[0][r] = int'($urandom_range(255)) - 128;
                w_ref[1][r] = int'($urandom_range(255)) - 128;
                act_vec[r]  = 8'($urandom_range(255));
            end
            load_weights(); run_and_check($sformatf("random %0d", t));
        end
        run_and_check("gap", 64);                        // idle gap mid-stream
        for (int r = 0; r < TILE_ROWS; r++) begin        // lane 1's columns: not ours
            write_w(0, 1, r, 55); write_w(0, NUM_LANES+1, r, 55);
        end
        run_and_check("lane select");
        repeat (10) @(negedge clk);                      // hold, shift, clear
        if (longint'(acc_out[0]) !== expected(PASSES-1)) begin $error("hold"); errors++; end
        shift_in[0] = 32'sd12345; shift_en[0] = 1; @(negedge clk); shift_en[0] = 0;
        if (acc_out[0] !== 32'sd12345) begin $error("shift"); errors++; end
        clear(0);
        if (acc_out[0] !== '0) begin $error("clear"); errors++; end
        if (errors == 0) $display("PASS directed clean tests");

        //--- 2. golden clean vectors, lane 0, noise off ----------------------
        begin
            int n_ok = 0;
            for (int i = 0; i < MACV_N_CASES; i++) begin
                int base = int'(mc[1 + i*5 + 0]);
                int n    = int'(mc[1 + i*5 + 1]);
                int p    = int'(mc[1 + i*5 + 2]);
                logic [31:0] flags = mc[1 + i*5 + 3];
                logic [7:0]  acts [TILE_ROWS];
                foreach (acts[r]) acts[r] = 8'h00;
                for (int r = 0; r < n; r++) acts[r] = mr[1 + (base+r)*3 + 1][7:0];
                if (flags & MACV_FLAG_WRITE)
                    for (int r = 0; r < n; r++)
                        write_w(0, p*NUM_LANES + IDS[0], r, int'($signed(mr[1 + (base+r)*3 + 0][7:0])));
                clear(0);
                issue(0, p, n, acts);
                if (acc_out[0] !== mc[1 + i*5 + 4]) begin
                    if (errors < 10) $display("ERROR golden mac_lane case %0d: got %0d exp %0d",
                                              i, acc_out[0], $signed(mc[1 + i*5 + 4]));
                    errors++;
                end else n_ok++;
            end
            $display("%s %0d/%0d golden vectors", n_ok == MACV_N_CASES ? "PASS" : "FAIL", n_ok, MACV_N_CASES);
        end

        //--- 3. golden read-noise lane cases, lanes 0/5/63 ---------------------
        begin
            int n_ok = 0;
            for (int i = 0; i < RNV_N_CASES; i++) begin
                int lane  = int'(nc[1 + i*8 + 0]);
                int p     = int'(nc[1 + i*8 + 1]);
                logic [31:0] flags = nc[1 + i*8 + 2];
                int base  = int'(nc[1 + i*8 + 5]);
                int n     = int'(nc[1 + i*8 + 6]);
                int g     = -1;
                logic [7:0] acts [TILE_ROWS];
                foreach (IDS[k]) if (IDS[k] == lane) g = k;
                if (g < 0) $fatal(1, "FAIL no instance for lane %0d", lane);
                noise_seed[g] = nc[1 + i*8 + 3];
                read_sigma[g] = {1'b0, nc[1 + i*8 + 4][7:0]};
                noise_en[g]   = NOISE_NONE;
                noise_en[g].read = flags[1];
                if (flags[0]) begin reseed[g] = 1; @(negedge clk); reseed[g] = 0; end
                foreach (acts[r]) acts[r] = 8'h00;
                for (int r = 0; r < n; r++) begin
                    acts[r] = nr[1 + (base+r)*5 + 1][7:0];
                    write_w(g, p*NUM_LANES + lane, r, int'($signed(nr[1 + (base+r)*5 + 0][7:0])));
                end
                clear(g);
                issue(g, p, n, acts);
                if (acc_out[g] !== nc[1 + i*8 + 7]) begin
                    if (errors < 10) $display("ERROR noise lane case %0d (lane %0d): got %0d exp %0d",
                                              i, lane, acc_out[g], $signed(nc[1 + i*8 + 7]));
                    errors++;
                end else n_ok++;
            end
            $display("%s %0d/%0d read-noise lane cases (lanes 0, 5, 63)",
                     n_ok == RNV_N_CASES ? "PASS" : "FAIL", n_ok, RNV_N_CASES);
        end

        //--- 5. accumulator headroom, worst case constructed exactly -------------
        begin
            logic [7:0] acts [TILE_ROWS];
            int ws [2]  = '{-128, 127};
            int nzs [2] = '{-127, 127};
            longint lim = longint'(1) <<< (ACC_USED_W - 1);
            foreach (acts[r]) acts[r] = 8'd255;
            for (int k = 0; k < 2; k++) begin
                longint expv = longint'(ws[k] + nzs[k]) * 255 * TILE_ROWS;
                for (int r = 0; r < TILE_ROWS; r++) write_w(0, IDS[0], r, ws[k]);
                noise_en[0] = NOISE_NONE; noise_en[0].read = 1;
                force g_dut[0].dut.noise_q = 8'(nzs[k]);
                clear(0);
                issue(0, 0, TILE_ROWS, acts);
                release g_dut[0].dut.noise_q;
                if (longint'(acc_out[0]) != expv || longint'(acc_out[0]) >= lim || longint'(acc_out[0]) < -lim) begin
                    $display("ERROR headroom k=%0d: acc %0d, exp %0d, ADC full scale +/-%0d", k, acc_out[0], expv, lim);
                    errors++;
                end else
                    $display("PASS test7 headroom: w %0d + noise %0d, act 255, %0d rows -> %0d (|acc| < 2^%0d)",
                             ws[k], nzs[k], TILE_ROWS, acc_out[0], ACC_USED_W-1);
            end
            noise_en[0] = NOISE_NONE;
        end

        if (errors == 0) $display("PASS tb_mac_lane");
        else             $display("FAIL tb_mac_lane: %0d errors", errors);
        $finish;
    end
endmodule : tb_mac_lane
