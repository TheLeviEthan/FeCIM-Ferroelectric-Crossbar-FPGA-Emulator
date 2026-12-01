//=============================================================================
// tb_act_buffer.sv -- B2: act_buffer + IR attenuation against tb/golden/ir_drop/.
//
//   1. Reset: atten_rom is all 255 (readback through the hierarchy, and
//      functionally: IR on with an unwritten table gives (a*255)>>8).
//   2. atten.hex: 576 (act, coeff) -> act_atten entries through the real
//      write ports and broadcast path, plus table readback.
//   3. atten_checksum.hex: all 65,536 (act, coeff) pairs through the RTL,
//      folded in the generator's order (act outer, coeff inner).
//   4. profiles.hex: 7 whole-buffer profiles, IR on and off.
//   5. No transform: every other NOISE_EN bit set, activations exact.
//   6. Out-of-range bulk_addr dropped; TGT_WEIGHTS ignored.
//   7. Latency: act_bcast for act_addr at cycle N is valid at N+2, streaming.
//=============================================================================
`timescale 1ns/1ps
module tb_act_buffer;
    import fecim_pkg::*;
    `include "ir_drop_vectors.svh"

    logic clk = 1'b0, rst_n = 1'b0;
    always #10 clk = ~clk;

    logic              bulk_we = 0;
    bulk_target_e      bulk_target = TGT_ACT;
    logic [15:0]       bulk_addr = '0;
    logic [7:0]        bulk_data = '0;
    noise_en_t         noise_en = NOISE_NONE;
    logic [ROW_AW-1:0] act_addr = '0;
    logic [ACT_W-1:0]  act_bcast;

    act_buffer dut (.*);

    int errors = 0;

    task automatic wr(bulk_target_e t, int a, int d);
        bulk_we = 1; bulk_target = t; bulk_addr = 16'(a); bulk_data = 8'(d);
        @(negedge clk);
        bulk_we = 0;
    endtask

    // Stream rows 0..n-1, one address per cycle (driven on negedge E_t).
    // Row t's broadcast value is visible at E_{t+2}, i.e. at the end of loop
    // iteration t+1: two posedges (M9K read, broadcast register).
    task automatic read_rows(int n, output int got [TILE_ROWS]);
        for (int t = 0; t <= n; t++) begin
            if (t < n) act_addr = ROW_AW'(t);
            @(negedge clk);
            if (t >= 1) got[t-1] = int'(act_bcast);
        end
    endtask

    logic [31:0] at [IRV_ATTEN_DEPTH];
    logic [31:0] ck [2];
    logic [31:0] pr [IRV_PROFILE_DEPTH];

    initial begin
        int got [TILE_ROWS];
        $readmemh("tb/golden/ir_drop/atten.hex",          at);
        $readmemh("tb/golden/ir_drop/atten_checksum.hex", ck);
        $readmemh("tb/golden/ir_drop/profiles.hex",       pr);
        if (at[0] != IRV_N_ATTEN || pr[0] != IRV_N_PROFILES) $fatal(1, "FAIL golden header mismatch");
        repeat (3) @(negedge clk); rst_n = 1; @(negedge clk);

        //--- 1. reset table --------------------------------------------------
        for (int r = 0; r < TILE_ROWS; r++)
            if (dut.atten_rom[r] !== 8'hFF) begin $display("ERROR reset atten[%0d] = %02h", r, dut.atten_rom[r]); errors++; end
        for (int r = 0; r < TILE_ROWS; r++) wr(TGT_ACT, r, 255 - r);
        noise_en.ir = 1;
        read_rows(TILE_ROWS, got);
        for (int r = 0; r < TILE_ROWS; r++)
            if (got[r] != ((255 - r) * 255) >> 8) begin $display("ERROR reset IR row %0d: %0d", r, got[r]); errors++; end
        if (errors == 0) $display("PASS reset: atten_rom = 255 everywhere, IR on scales by 255/256");

        //--- 2. atten.hex, in batches of TILE_ROWS -----------------------------
        for (int b = 0; b < IRV_N_ATTEN; b += TILE_ROWS) begin
            int n = (IRV_N_ATTEN - b < TILE_ROWS) ? IRV_N_ATTEN - b : TILE_ROWS;
            for (int k = 0; k < n; k++) begin
                wr(TGT_ACT,   k, int'(at[1 + (b+k)*3 + 0]));
                wr(TGT_ATTEN, k, int'(at[1 + (b+k)*3 + 1]));
            end
            for (int k = 0; k < n; k++)
                if (dut.atten_rom[k] !== at[1 + (b+k)*3 + 1][7:0]) begin
                    $display("ERROR readback atten[%0d]", k); errors++; end
            read_rows(n, got);
            for (int k = 0; k < n; k++)
                if (got[k] != int'(at[1 + (b+k)*3 + 2])) begin
                    if (errors < 10) $display("ERROR atten entry %0d: act %0d coeff %0d -> %0d exp %0d",
                        b+k, at[1+(b+k)*3], at[1+(b+k)*3+1], got[k], at[1+(b+k)*3+2]);
                    errors++;
                end
        end
        if (errors == 0) $display("PASS golden atten: %0d entries, table readback exact", IRV_N_ATTEN);

        //--- 3. exhaustive checksum through the RTL ----------------------------
        begin
            logic [31:0] c = 32'h811C9DC5;
            for (int a = 0; a < 256; a++) begin
                for (int r = 0; r < TILE_ROWS; r++) wr(TGT_ACT, r, a);
                for (int h = 0; h < 2; h++) begin
                    for (int r = 0; r < TILE_ROWS; r++) wr(TGT_ATTEN, r, h*TILE_ROWS + r);
                    read_rows(TILE_ROWS, got);
                    for (int r = 0; r < TILE_ROWS; r++)
                        c = (c ^ 32'(got[r])) * 32'h01000193;
                end
            end
            if (c !== ck[0]) begin $display("ERROR exhaustive checksum %08h exp %08h", c, ck[0]); errors++; end
            else $display("PASS exhaustive: all 65,536 (act, coeff) pairs, checksum %08h", c);
        end

        //--- 4. profiles ----------------------------------------------------
        for (int p = 0; p < IRV_N_PROFILES; p++) begin
            int base = 1 + p * IRV_PROFILE_WORDS;
            for (int r = 0; r < TILE_ROWS; r++) wr(TGT_ATTEN, r, int'(pr[base + 1 + r]));
            for (int r = 0; r < TILE_ROWS; r++) wr(TGT_ACT,   r, int'(pr[base + 1 + TILE_ROWS + r]));
            noise_en = NOISE_NONE; noise_en.ir = pr[base][0];
            read_rows(TILE_ROWS, got);
            for (int r = 0; r < TILE_ROWS; r++)
                if (got[r] != int'(pr[base + 1 + 2*TILE_ROWS + r])) begin
                    if (errors < 10) $display("ERROR profile %0d row %0d: %0d exp %0d", p, r, got[r], pr[base+1+2*TILE_ROWS+r]);
                    errors++;
                end
        end
        if (errors == 0) $display("PASS golden profiles: %0d x %0d rows", IRV_N_PROFILES, TILE_ROWS);

        //--- 5. no transform with every non-IR enable set -----------------------
        noise_en = '1; noise_en.ir = 0;
        for (int r = 0; r < TILE_ROWS; r++) wr(TGT_ACT, r, (r * 37 + 11) & 255);
        read_rows(TILE_ROWS, got);
        for (int r = 0; r < TILE_ROWS; r++)
            if (got[r] != ((r * 37 + 11) & 255)) begin $display("ERROR transform applied row %0d", r); errors++; end

        //--- 6. filtering ----------------------------------------------------
        wr(TGT_ACT, TILE_ROWS, 1);  wr(TGT_ACT, 16'hFFFF, 1);       // dropped
        wr(TGT_ATTEN, TILE_ROWS, 1);
        wr(TGT_WEIGHTS, 0, 1);                                       // not ours
        read_rows(1, got);
        if (got[0] != 11) begin $display("ERROR out-of-range or weight write reached row 0: %0d", got[0]); errors++; end
        if (errors == 0) $display("PASS no-transform and filtering");

        //--- 7. latency: exactly two cycles, streaming -------------------------
        noise_en = NOISE_NONE;
        for (int r = 0; r < TILE_ROWS; r++) wr(TGT_ACT, r, r ^ 8'h5A);
        begin
            int seen [$];
            for (int t = 0; t < 10; t++) begin
                act_addr = ROW_AW'(t);
                @(negedge clk);
                seen.push_back(int'(act_bcast));
            end
            // seen[t] is sampled at E_{t+1}: it must be the row driven at E_{t-1}
            for (int t = 1; t < 10; t++)
                if (seen[t] != ((t - 1) ^ 8'h5A)) begin
                    $display("ERROR latency: negedge %0d saw %0d, exp row %0d", t, seen[t], t-1); errors++; end
        end
        if (errors == 0) $display("PASS latency: act_bcast is act_addr delayed 2 posedges");

        if (errors == 0) begin $display("PASS tb_act_buffer"); $finish; end
        else $fatal(1, "FAIL tb_act_buffer: %0d errors", errors);
    end
endmodule : tb_act_buffer
