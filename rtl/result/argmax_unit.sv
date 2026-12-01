//=============================================================================
<<<<<<< HEAD
// argmax_unit.sv -- Lane A / Lane B seam
//
// Streaming argmax / runner-up over drained columns.
// Spec: result-buffer-spec.md §5
//
// Tracks max_idx, max_val and second_val as the drain writes the result
// buffer, over active columns only. Columns at or beyond active_cols are
// masked out. Ties resolve to the lowest index, matching numpy.argmax.
//=============================================================================

=======
// argmax_unit.sv -- Lane B. Streaming argmax and runner-up over drained columns.
// Spec: result-buffer-spec.md §5.
//
// Values stream past one per cycle during DRAIN (post-ADC, §5.3), so the
// comparison needs no extra pass: two signed comparators and an index.
//
//   * Only columns < active_cols compete. The sequencer rounds the pass count
//     up and drains whole lane groups, so columns at or beyond active_cols
//     hold garbage; masking here is required, not defensive (§5.1).
//   * Strict '>' keeps the LOWEST index on a tie, matching numpy.argmax.
//   * argmax_second is the second-largest VALUE (decision margin = max -
//     second, §5.2). If the top two are equal, second == max.
//   * clear (run_start) loads the most negative int32 into both, so with a
//     single active column second stays at -2^31.
//=============================================================================
>>>>>>> fb591b2 (git apply _claude_xfer/lane-b-protected-files.patch)
module argmax_unit
    import fecim_pkg::*;
(
    input  logic                clk,
    input  logic                rst_n,
    input  logic                clear,           // run_start
<<<<<<< HEAD
    input  logic [15:0]         active_cols,
    input  logic                in_valid,
    input  logic [COL_AW-1:0]   in_idx,
    input  logic [ACC_W-1:0]    in_val,          // signed
=======
    input  logic [15:0]         active_cols,     // TILE_CFG[31:16]
    input  logic                in_valid,        // drain_we
    input  logic [COL_AW-1:0]   in_idx,          // drain_addr
    input  logic [ACC_W-1:0]    in_val,          // signed, post-ADC
>>>>>>> fb591b2 (git apply _claude_xfer/lane-b-protected-files.patch)
    output logic [COL_AW-1:0]   argmax_idx,
    output logic [ACC_W-1:0]    argmax_val,      // signed
    output logic [ACC_W-1:0]    argmax_second    // signed
);
    localparam logic signed [ACC_W-1:0] MOST_NEG = {1'b1, {(ACC_W-1){1'b0}}};

<<<<<<< HEAD
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            argmax_idx    <= '0;
            argmax_val    <= 32'sh8000_0000;
            argmax_second <= 32'sh8000_0000;
        end else if (clear) begin
            argmax_idx    <= '0;
            argmax_val    <= 32'sh8000_0000;
            argmax_second <= 32'sh8000_0000;
        end else if (in_valid && (16'(in_idx) < active_cols)) begin
            if ($signed(in_val) > $signed(argmax_val)) begin
                argmax_second <= argmax_val;
                argmax_val    <= in_val;
                argmax_idx    <= in_idx;
            end else if ($signed(in_val) > $signed(argmax_second)) begin
                argmax_second <= in_val;
            end
        end
    end
=======
    logic signed [ACC_W-1:0] max_v, second_v, v;
    logic                    take;

    assign v    = $signed(in_val);
    assign take = in_valid && (16'(in_idx) < active_cols);

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            max_v      <= MOST_NEG;
            second_v   <= MOST_NEG;
            argmax_idx <= '0;
        end else if (clear) begin
            max_v      <= MOST_NEG;
            second_v   <= MOST_NEG;
            argmax_idx <= '0;
        end else if (take) begin
            if (v > max_v) begin
                second_v   <= max_v;
                max_v      <= v;
                argmax_idx <= in_idx;
            end else if (v > second_v) begin
                second_v   <= v;
            end
        end
    end

    assign argmax_val    = max_v;
    assign argmax_second = second_v;
>>>>>>> fb591b2 (git apply _claude_xfer/lane-b-protected-files.patch)

endmodule : argmax_unit
