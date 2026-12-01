//=============================================================================
// tb_adc_quant.sv -- B5 / mac-array-spec §12 test 9.
//
//   1. tb/golden/adc/cases.hex: all 1,330 cases (bits 0..31, enable on/off,
//      in-range and wrap-pinning out-of-range accumulators). Exact.
//   2. Sweep adc_bits 4..ACC_USED_W over every 97th value of the used range
//      (+/-ACC_MAX_MAG): output equals ((v + 2^(sh-1)) >> sh) << sh exactly,
//      is a multiple of 2^sh, |error| <= 2^(sh-1), and the mean error is
//      +1/2 accumulator count (the exact mean of round-half-up over uniform
//      residues), i.e. 2^-(sh+1) LSB; truncation would be -(2^sh - 1)/2.
//   3. adc_bits = ACC_USED_W .. 31 are exact no-ops; enable clear is a no-op
//      for every adc_bits.
//=============================================================================
`timescale 1ns/1ps
module tb_adc_quant;
    import fecim_pkg::*;
    `include "adc_vectors.svh"

    noise_en_t         noise_en = NOISE_NONE;
    logic [4:0]        adc_bits = 5'(ACC_USED_W);
    logic [ACC_W-1:0]  acc_in   = '0;
    logic [ACC_W-1:0]  adc_out;

    adc_quant dut (.*);

    int errors = 0;
    logic [31:0] cs [ADCV_DEPTH];

    initial begin
        $readmemh("tb/golden/adc/cases.hex", cs);
        if (cs[0] != ADCV_N_CASES) $fatal(1, "FAIL golden header mismatch");

        //--- 1. golden ------------------------------------------------------
        for (int k = 0; k < ADCV_N_CASES; k++) begin
            acc_in      = cs[1 + k*4 + 0];
            adc_bits    = cs[1 + k*4 + 1][4:0];
            noise_en    = NOISE_NONE;
            noise_en.adc = cs[1 + k*4 + 2][0];
            #1;
            if (adc_out !== cs[1 + k*4 + 3]) begin
                if (errors < 10) $display("ERROR adc case %0d: acc %0d bits %0d en %0d -> %0d exp %0d",
                    k, $signed(acc_in), adc_bits, noise_en.adc, $signed(adc_out), $signed(cs[1+k*4+3]));
                errors++;
            end
        end
        if (errors == 0) $display("PASS golden adc: %0d cases", ADCV_N_CASES);

        //--- 2. rounding sweep ------------------------------------------------
        noise_en = NOISE_NONE; noise_en.adc = 1;
        for (int b = 4; b <= ACC_USED_W; b++) begin
            int sh = ACC_USED_W - b;
            longint half = (sh == 0) ? 0 : (64'sd1 <<< (sh - 1));
            real sum_err = 0; int n = 0; longint worst = 0;
            adc_bits = 5'(b);
            for (int v = -ACC_MAX_MAG; v <= ACC_MAX_MAG; v += 97) begin
                longint e;
                acc_in = 32'(v); #1;
                e = longint'($signed(adc_out)) - longint'(v);
                if (sh > 0 && longint'($signed(adc_out)) != (((longint'(v) + half) >>> sh) <<< sh)) begin
                    if (errors < 10) $display("ERROR bits %0d: %0d -> %0d, not round-half-up", b, v, $signed(adc_out));
                    errors++;
                end
                if (sh > 0 && (adc_out & ((32'd1 << sh) - 1)) != 0) begin
                    if (errors < 10) $display("ERROR bits %0d: %0d not a multiple of 2^%0d", b, $signed(adc_out), sh);
                    errors++;
                end
                if (e > half || e < -half) begin
                    if (errors < 10) $display("ERROR bits %0d: |err| %0d > half LSB %0d at %0d", b, e, half, v);
                    errors++;
                end
                if ((e < 0 ? -e : e) > worst) worst = (e < 0 ? -e : e);
                sum_err += real'(e); n++;
            end
            // Round-half-up over uniform residues has mean error exactly +1/2
            // count (errors span -(half-1) .. +half). Allow 1 count for
            // sampling; truncation would be -(2^sh - 1)/2 counts.
            if (sum_err / n > 1.0 || sum_err / n < -1.0) begin
                $display("ERROR bits %0d: mean error %0.4f counts is biased", b, sum_err / n); errors++;
            end
            if (b == 4 || b == 8 || b == 12 || b == 16 || b == 20 || b == 23 || b == ACC_USED_W)
                $display("MOMENT adc bits=%0d sh=%0d mean_err=%0.4f counts (%0.5f LSB) max|err|=%0d (half LSB %0d) n=%0d",
                         b, sh, sum_err/n, sh > 0 ? (sum_err/n) / real'(64'sd1 <<< sh) : 0.0, worst, half, n);
        end
        if (errors == 0) $display("PASS rounding sweep: bits 4..%0d, exact round-half-up, mean error +0.5 count (no truncation bias)", ACC_USED_W);

        //--- 3. no-ops --------------------------------------------------------
        for (int b = ACC_USED_W; b < 32; b++) begin
            adc_bits = 5'(b);
            for (int t = 0; t < 2000; t++) begin
                acc_in = $urandom; #1;
                if (adc_out !== acc_in) begin $display("ERROR bits %0d not a no-op", b); errors++; break; end
            end
        end
        noise_en = NOISE_NONE;
        for (int b = 0; b < 32; b++) begin
            adc_bits = 5'(b);
            acc_in = $urandom; #1;
            if (adc_out !== acc_in) begin $display("ERROR enable clear not a no-op at bits %0d", b); errors++; end
        end
        if (errors == 0) $display("PASS no-ops: adc_bits %0d..31 exact, enable clear exact", ACC_USED_W);

        if (errors == 0) begin $display("PASS tb_adc_quant"); $finish; end
        else $fatal(1, "FAIL tb_adc_quant: %0d errors", errors);
    end
endmodule : tb_adc_quant
