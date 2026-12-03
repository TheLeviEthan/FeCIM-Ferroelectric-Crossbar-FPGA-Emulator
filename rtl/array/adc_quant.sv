`timescale 1ns/1ps
//=============================================================================
// adc_quant.sv -- Lane B. Shared ADC model at the drain-chain output.
// Spec: mac-array-spec.md §9. Bit-exact to fecim::adc_quantize() and
// tb/golden/adc/.
//
<<<<<<< HEAD
// Shared ADC model at the drain-chain output: round-to-nearest over ACC_USED_W.
// Spec: mac-array-spec.md Â§9
//
// SKELETON. Port list is provisional -- confirm against the spec and the
// frozen A/B seam (top-level-spec Â§7.1) before implementing. Outputs are
// tied to safe idle values so the top level elaborates and lints cleanly.
=======
//   sh      = adc_bits >= ACC_USED_W ? 0 : ACC_USED_W - adc_bits     0..24
//   adc_out = (!NOISE_EN.adc || sh == 0) ? acc
//           : ((acc + 2^(sh-1)) >>> sh) <<< sh          32-bit, wrapping
//
// Full scale is the USED accumulator range (ACC_USED_W = 24 at 128 rows),
// not the 32-bit container: quantizing over ACC_W would place full scale at
// +/-2^31 and collapse every result into one or two codes.
>>>>>>> fb591b2 (git apply _claude_xfer/lane-b-protected-files.patch)
//
// Round to nearest, never truncate: truncation is a systematic -1/2 LSB bias
// that grows with the accumulated terms and looks like a weight-mapping error.
// (x + half) >>> sh rounds exact negative halves up, toward +inf -- the model
// does the same.
//
// sh == 0 is guarded, so ADC_BITS >= ACC_USED_W (24..31 on this 5-bit port)
// is an exact no-op rather than a shift by -1. Only adc_bits[4:0] exists in
// hardware: a register value of 32 arrives as 0 and quantizes to one bit.
// Output keeps the LSB position (codes are multiples of 2^sh), so the result
// buffer and argmax see values on the accumulator's own scale.
//
// One instance, combinational, between the shift chain and the result buffer.
//=============================================================================
module adc_quant
    import fecim_pkg::*;
(
    input  noise_en_t           noise_en,        // uses .adc
    input  logic [4:0]          adc_bits,
    input  logic [ACC_W-1:0]    acc_in,          // signed, from lane 0
    output logic [ACC_W-1:0]    adc_out          // signed
);
    logic [4:0]               sh;
    logic signed [ACC_W-1:0]  half, sum, code;

    assign sh   = (adc_bits >= 5'(ACC_USED_W)) ? 5'd0 : 5'(ACC_USED_W) - adc_bits;
    assign half = (sh == 5'd0) ? '0 : (ACC_W'(1) << (sh - 5'd1));
    assign sum  = $signed(acc_in) + half;            // 32-bit wrap, as the model
    assign code = sum >>> sh;                        // floor

    assign adc_out = (noise_en.adc && sh != 5'd0) ? ACC_W'(code <<< sh) : acc_in;

    // (*unused* names are exempt from Verilator's UNUSEDSIGNAL; not a waiver.)
    logic unused_noise_en;
    assign unused_noise_en = ^{noise_en.quant, noise_en.d2d, noise_en.read,
                               noise_en.stuck, noise_en.ir};

endmodule : adc_quant
