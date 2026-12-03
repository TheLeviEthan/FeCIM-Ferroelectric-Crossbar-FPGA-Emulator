//=============================================================================
// lane_b_synth_top.sv -- SYNTHESIS MEASUREMENT WRAPPER ONLY (not for the board)
//
// Lane B datapath (write_path, act_buffer, mac_array, adc_quant,
// result_buffer, argmax_unit) wired exactly as in fecim_top's A/B seam, but
// every Lane A control/config signal is a top-level port. With all ports set
// as VIRTUAL_PIN in Quartus, nothing is constant-folded away, so the fitter
// reports the real Lane B resource cost and Fmax while Lane A is still stubs.
//=============================================================================
module lane_b_synth_top
    import fecim_pkg::*;
(
    input  logic                  clk,
    input  logic                  rst_n,

    // bulk write bus (packet_parser)
    input  logic                  bulk_we,
    input  bulk_target_e          bulk_target,
    input  logic [15:0]           bulk_addr,
    input  logic [7:0]            bulk_data,

    // config (config_regs)
    input  noise_en_t             noise_en,
    input  logic [7:0]            quant_levels,
    input  logic [15:0]           quant_mult,
    input  logic [SIGMA_W-1:0]    d2d_sigma,
    input  logic [SIGMA_W-1:0]    read_sigma,
    input  logic [31:0]           noise_seed,
    input  logic [16:0]           stuck_rate,
    input  logic [4:0]            adc_bits,
    input  logic [15:0]           active_cols,
    input  logic                  reseed,
    input  logic                  clear_results,

    // sequencing (control_fsm)
    input  logic [SEQ_AW-1:0]     seq_cnt,
    input  logic [ROW_AW-1:0]     act_addr,
    input  logic                  acc_clear,
    input  logic                  acc_en,
    input  logic                  shift_en,
    input  logic                  drain_we,
    input  logic [COL_AW-1:0]     drain_addr,
    input  logic                  run_start,
    input  logic                  compute_done,

    // readout (readout_ser)
    input  logic [COL_AW-1:0]     result_raddr,
    output logic [ACC_W-1:0]      result_rdata,
    output logic                  results_valid,
    output logic [COL_AW-1:0]     argmax_idx,
    output logic [ACC_W-1:0]      argmax_val,
    output logic [ACC_W-1:0]      argmax_second
);

    logic                  lane_we;
    logic [LANE_AW-1:0]    lane_sel;
    logic [SEQ_AW-1:0]     lane_waddr;
    logic [WEIGHT_W-1:0]   lane_wdata;
    logic [ACT_W-1:0]      act_bcast;
    logic [ACC_W-1:0]      chain_out, adc_out;

    write_path u_write_path (
        .clk(clk), .rst_n(rst_n),
        .bulk_we(bulk_we), .bulk_target(bulk_target), .bulk_addr(bulk_addr), .bulk_data(bulk_data),
        .noise_en(noise_en), .quant_levels(quant_levels), .quant_mult(quant_mult),
        .d2d_sigma(d2d_sigma), .noise_seed_lo(noise_seed[15:0]), .stuck_rate(stuck_rate),
        .lane_we(lane_we), .lane_sel(lane_sel), .lane_waddr(lane_waddr), .lane_wdata(lane_wdata)
    );

    act_buffer u_act_buffer (
        .clk(clk), .rst_n(rst_n),
        .bulk_we(bulk_we), .bulk_target(bulk_target), .bulk_addr(bulk_addr), .bulk_data(bulk_data),
        .noise_en(noise_en), .act_addr(act_addr), .act_bcast(act_bcast)
    );

    mac_array u_mac_array (
        .clk(clk), .rst_n(rst_n),
        .lane_we(lane_we), .lane_sel(lane_sel), .lane_waddr(lane_waddr), .lane_wdata(lane_wdata),
        .seq_cnt(seq_cnt), .act_bcast(act_bcast),
        .noise_en(noise_en), .read_sigma(read_sigma), .noise_seed(noise_seed), .reseed(reseed),
        .acc_clear(acc_clear), .acc_en(acc_en), .shift_en(shift_en),
        .chain_out(chain_out)
    );

    adc_quant u_adc_quant (
        .noise_en(noise_en), .adc_bits(adc_bits), .acc_in(chain_out), .adc_out(adc_out)
    );

    result_buffer u_result_buffer (
        .clk(clk), .rst_n(rst_n),
        .clear_results(clear_results), .run_start(run_start), .compute_done(compute_done),
        .we(drain_we), .waddr(drain_addr), .wdata(adc_out),
        .raddr(result_raddr), .rdata(result_rdata), .results_valid(results_valid)
    );

    argmax_unit u_argmax_unit (
        .clk(clk), .rst_n(rst_n), .clear(run_start), .active_cols(active_cols),
        .in_valid(drain_we), .in_idx(drain_addr), .in_val(adc_out),
        .argmax_idx(argmax_idx), .argmax_val(argmax_val), .argmax_second(argmax_second)
    );

endmodule : lane_b_synth_top
