//=============================================================================
// tb_write_path.sv -- B1 + B3: write_path against tb/golden/write_path/.
//
//   1. cell_hash16 (package function) vs hash_seed0.hex, all 16,384 cells,
//      and the 16 order-dependent checksums over all 65,536 addresses.
//   2. All 6,560 golden cases (35 configs: bypass, quant N in {2,3,5,8,255},
//      D2D, stuck-at zero/rail, combined), written back to back.
//   3. Structural: only TGT_WEIGHTS written, out-of-range dropped, lane
//      decode across lane/pass boundaries, exact latency, busy.
//   4. Quantized sweeps N in {2,3,5,6,8,10,16,255}: N distinct monotonic
//      levels from -128, even spacing (independent of the golden files).
//
// Stimulus and checks on negedge; a scoreboard checks every write in order.
//=============================================================================
`timescale 1ns/1ps
module tb_write_path;
    import fecim_pkg::*;
    `include "write_path_vectors.svh"

    localparam int WR_LAT = 5;

    logic clk = 1'b0, rst_n = 1'b0;
    always #10 clk = ~clk;

    logic                 bulk_we = 1'b0;
    bulk_target_e         bulk_target = TGT_WEIGHTS;
    logic [15:0]          bulk_addr = '0;
    logic [7:0]           bulk_data = '0;
    noise_en_t            noise_en  = NOISE_NONE;
    logic [7:0]           quant_levels = 8'd255;
    logic [15:0]          quant_mult   = 16'd257;
    logic [SIGMA_W-1:0]   d2d_sigma    = '0;
    logic [15:0]          noise_seed_lo = '0;
    logic [16:0]          stuck_rate   = '0;
    logic                 lane_we;
    logic [LANE_AW-1:0]   lane_sel;
    logic [SEQ_AW-1:0]    lane_waddr;
    logic [WEIGHT_W-1:0]  lane_wdata;

    write_path dut (.*);

    int errors = 0;

    //--- golden files ---------------------------------------------------------
    logic [31:0] cfg [WPV_CFG_DEPTH];
    logic [31:0] cs  [WPV_CASE_DEPTH];
    logic [31:0] hs  [WPV_HASH_DEPTH];
    logic [31:0] sm  [WPV_SUMS_DEPTH];

    //--- scoreboard -----------------------------------------------------------
    int exp_addr_q[$], exp_data_q[$];
    int obs[int];                                  // addr -> stored weight
    int n_checked = 0;
    int cur_cfg = -1;

    always @(negedge clk) if (rst_n && lane_we) begin
        if (exp_addr_q.size() == 0) begin
            $display("ERROR unexpected write: sel %0d waddr %0d", lane_sel, lane_waddr); errors++;
        end else begin
            automatic int ea  = exp_addr_q.pop_front();
            automatic int ed  = exp_data_q.pop_front();
            automatic int col = ea / TILE_ROWS, row = ea % TILE_ROWS;
            automatic int e_sel   = col % NUM_LANES;
            automatic int e_waddr = (col / NUM_LANES) * TILE_ROWS + row;
            if (int'(lane_sel) != e_sel || int'(lane_waddr) != e_waddr) begin
                $display("ERROR decode addr %0d: sel %0d waddr %0d, exp %0d %0d",
                         ea, lane_sel, lane_waddr, e_sel, e_waddr); errors++;
            end
            if (int'(lane_wdata) != (ed & 8'hFF)) begin
                if (errors < 20)
                    $display("ERROR data cfg %0d addr %0d: got %02h exp %02h", cur_cfg, ea, lane_wdata, ed & 8'hFF);
                errors++;
            end
            obs[ea] = int'($signed(lane_wdata));
            n_checked++;
        end
    end

    //--- stimulus helpers -----------------------------------------------------
    task automatic write(int addr, int w, int expect_w, bit expect_it = 1);
        bulk_we = 1; bulk_addr = 16'(addr); bulk_data = 8'(w);
        if (expect_it) begin
            exp_addr_q.push_back(addr);
            exp_data_q.push_back(expect_w);
        end
        @(negedge clk);
        bulk_we = 0;
    endtask

    task automatic drain();
        bulk_we = 0; bulk_target = TGT_WEIGHTS;
        repeat (WR_LAT + 2) @(negedge clk);
        if (exp_addr_q.size() != 0) begin
            $display("ERROR %0d expected writes never arrived", exp_addr_q.size()); errors++;
            exp_addr_q.delete(); exp_data_q.delete();
        end
        if (dut.v1 | dut.v2 | dut.v3 | dut.v4 | lane_we) begin $display("ERROR pipeline not empty"); errors++; end
    endtask

    task automatic set_cfg(int i);
        noise_en      = noise_en_t'(cfg[1 + i*WPV_CFG_WORDS + 0][5:0]);
        quant_levels  = cfg[1 + i*WPV_CFG_WORDS + 1][7:0];
        quant_mult    = cfg[1 + i*WPV_CFG_WORDS + 2][15:0];
        d2d_sigma     = {1'b0, cfg[1 + i*WPV_CFG_WORDS + 3][7:0]};
        noise_seed_lo = cfg[1 + i*WPV_CFG_WORDS + 4][15:0];
        stuck_rate    = cfg[1 + i*WPV_CFG_WORDS + 5][16:0];
    endtask

    // model recipe, for the structural sweep only
    function automatic int mult_of(int n);
        return (65280 + (n-1)/2) / (n-1);
    endfunction
    function automatic int quant_ref(int w, int n, int mult);
        int lvl = ((w + 128) * n) >> 8;
        return (((lvl * mult) >> 8) & 255) - 128;
    endfunction

    task automatic check_levels(int n);
        int lv[$];
        int dmin = 1 << 30, dmax = 0;
        lv.delete();                               // queue is not re-initialized per call in this simulator
        for (int i = 0; i < 256; i++) begin
            if (!obs.exists(i)) begin $display("ERROR N=%0d: addr %0d missing", n, i); errors++; return; end
            if (i > 0 && obs[i] < obs[i-1]) begin $display("ERROR N=%0d: not monotonic at %0d", n, i); errors++; end
            if (lv.size() == 0 || obs[i] != lv[$]) lv.push_back(obs[i]);
        end
        for (int k = 1; k < lv.size(); k++) begin
            dmin = (lv[k]-lv[k-1] < dmin) ? lv[k]-lv[k-1] : dmin;
            dmax = (lv[k]-lv[k-1] > dmax) ? lv[k]-lv[k-1] : dmax;
        end
        if (lv.size() != n) begin $display("ERROR N=%0d: %0d distinct levels", n, lv.size()); errors++; end
        if (lv[0] != -128)  begin $display("ERROR N=%0d: bottom level %0d", n, lv[0]); errors++; end
        // Top level is +127 or +126 (no rounding in the model's recipe)
        if (lv[$] < 126)    begin $display("ERROR N=%0d: top level %0d", n, lv[$]); errors++; end
        if (n > 2 && dmax - dmin > 1) begin $display("ERROR N=%0d: uneven spacing %0d..%0d", n, dmin, dmax); errors++; end
    endtask

    initial begin
        $readmemh("tb/golden/write_path/configs.hex",        cfg);
        $readmemh("tb/golden/write_path/cases.hex",          cs);
        $readmemh("tb/golden/write_path/hash_seed0.hex",     hs);
        $readmemh("tb/golden/write_path/hash_checksums.hex", sm);
        if (cfg[0] != WPV_N_CONFIGS || cs[0] != WPV_N_CASES || hs[0] != WPV_N_HASH || sm[0] != WPV_N_SUMS)
            $fatal(1, "FAIL golden file headers do not match write_path_vectors.svh");

        //--- 1. hash first: nothing downstream can match if it is wrong -------
        for (int a = 0; a < WPV_N_HASH; a++) begin
            if (cell_hash16(16'(a), SEED_D2D)   != hs[1+a][15:0] ||
                cell_hash16(16'(a), SEED_STUCK) != hs[1+a][31:16]) begin
                if (errors < 5) $display("ERROR hash at addr %0d", a);
                errors++;
            end
        end
        for (int k = 0; k < WPV_N_SUMS; k++) begin
            logic [31:0] c = 32'h811C9DC5;
            logic [15:0] sd = sm[1+k*3+0][15:0] ^ sm[1+k*3+1][15:0];
            for (int a = 0; a < 65536; a++)
                c = (c ^ {16'h0, cell_hash16(16'(a), sd)}) * 32'h01000193;
            if (c != sm[1+k*3+2]) begin $display("ERROR hash checksum %0d", k); errors++; end
        end
        if (errors == 0) $display("PASS hash: %0d cells x 2 salts, %0d checksums", WPV_N_HASH, WPV_N_SUMS);

        repeat (3) @(negedge clk);
        rst_n = 1;
        @(negedge clk);

        //--- 2. golden cases, back to back within each config ----------------
        begin
            int cur = -1;
            for (int j = 0; j < WPV_N_CASES; j++) begin
                int c = int'(cs[1 + j*WPV_CASE_WORDS + 0]);
                if (c != cur) begin drain(); set_cfg(c); cur = c; cur_cfg = c; @(negedge clk); end
                write(int'(cs[1 + j*WPV_CASE_WORDS + 1]),
                      int'(cs[1 + j*WPV_CASE_WORDS + 2][7:0]),
                      int'(cs[1 + j*WPV_CASE_WORDS + 3][7:0]));
            end
            drain();
            if (n_checked != WPV_N_CASES) begin
                $display("ERROR checked %0d of %0d golden cases", n_checked, WPV_N_CASES); errors++;
            end else if (errors == 0)
                $display("PASS golden: %0d write_path vectors, %0d configs", WPV_N_CASES, WPV_N_CONFIGS);
        end

        //--- 3. structural ----------------------------------------------------
        noise_en = NOISE_NONE; d2d_sigma = '0; stuck_rate = '0; noise_seed_lo = '0;
        quant_levels = 8'd255; quant_mult = 16'd257;

        bulk_target = TGT_ACT;   write(10, 5, 0, 0);           // only TGT_WEIGHTS
        bulk_target = TGT_ATTEN; write(11, 5, 0, 0);
        drain();
        write(TILE_ROWS*TILE_COLS, 1, 0, 0);                   // out of range
        write(16'hFFFF, 1, 0, 0);
        drain();
        begin                                                  // lane/pass boundaries
            int cols[6] = '{0, 1, NUM_LANES-1, NUM_LANES, NUM_LANES+1, TILE_COLS-1};
            foreach (cols[k]) begin
                write(cols[k]*TILE_ROWS + 0, k, k);
                write(cols[k]*TILE_ROWS + TILE_ROWS-1, -k, -k);
            end
        end
        drain();
        begin                                                  // exact latency
            int n = 0;
            exp_addr_q.push_back(3); exp_data_q.push_back(7);
            bulk_we = 1; bulk_addr = 16'd3; bulk_data = 8'd7;
            do begin @(negedge clk); bulk_we = 0; n++; end while (!lane_we && n < 20);
            if (n != WR_LAT) begin $display("ERROR latency %0d, expected %0d", n, WR_LAT); errors++; end
            drain();
        end
        // Latency must not depend on the enables (spec §6.1)
        noise_en.quant = 1; noise_en.d2d = 1; noise_en.stuck = 1;
        begin
            int n = 0;
            bulk_we = 1; bulk_addr = 16'd3; bulk_data = 8'd7;
            exp_addr_q.push_back(3); exp_data_q.push_back(quant_ref(7, 255, 257));
            do begin @(negedge clk); bulk_we = 0; n++; end while (!lane_we && n < 20);
            if (n != WR_LAT) begin $display("ERROR latency with enables %0d", n); errors++; end
            drain();
        end

        //--- 4. independent quantizer sweep ------------------------------------
        noise_en = NOISE_NONE; noise_en.quant = 1;
        begin
            int ns[8] = '{2, 3, 5, 6, 8, 10, 16, 255};
            foreach (ns[k]) begin
                quant_levels = 8'(ns[k]); quant_mult = 16'(mult_of(ns[k]));
                obs.delete();
                for (int i = 0; i < 256; i++) write(i, i - 128, quant_ref(i - 128, ns[k], mult_of(ns[k])));
                drain();
                check_levels(ns[k]);
            end
        end

        if (errors == 0) begin $display("PASS tb_write_path"); $finish; end
        else $fatal(1, "FAIL tb_write_path: %0d errors", errors);
    end
endmodule : tb_write_path
