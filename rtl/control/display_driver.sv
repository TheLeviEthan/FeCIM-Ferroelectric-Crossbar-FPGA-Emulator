//=============================================================================
// display_driver.sv -- Lane A
//
// HEX0-5 / LEDR status display. HEX segments are ACTIVE LOW.
// Spec: top-level-spec.md §6
//
// Active-low segment mapping:
//   Segment bit order: bit 0 = a, bit 1 = b, bit 2 = c, bit 3 = d,
//                      bit 4 = e, bit 5 = f, bit 6 = g, bit 7 = dp.
//   Common anode displays: 0 = illuminated, 1 = dark.
//
// Display multiplexing:
//   HEX5..HEX4: Control FSM state (hex), from ctrl_state_e
//   HEX3..HEX0: Selected by SW[1:0]:
//     2'b00: RX byte count (16 bits hex)
//     2'b01: result_word (low 16 bits hex)
//     2'b10: Argmax index (hex)
//     2'b11: Error counter (16 bits hex)
//   HEX0[7] (DP): Heartbeat - toggles once per second (50M clk cycles / period)
//
// LEDR:
//   LEDR[9]:   Compute busy
//   LEDR[8]:   Error latched since reset
//   LEDR[7]:   UART RX activity (stretched to be human-visible)
//   LEDR[6:0]: pass_idx and row counter activity (from seq_cnt)
//=============================================================================

module display_driver
    import fecim_pkg::*;
(
    input  logic                clk,
    input  logic                rst_n,
    input  logic [9:0]          sw,              // synchronized
    input  ctrl_state_e         ctrl_state,
    input  logic                compute_busy,
    input  logic                err_latched,
    input  logic                rx_activity,
    input  logic [SEQ_AW-1:0]   seq_cnt,
    input  logic [15:0]         rx_byte_cnt,
    input  logic [15:0]         err_cnt,
    input  logic [ACC_W-1:0]    result_word,
    input  logic [COL_AW-1:0]   argmax_idx,
    output logic [7:0]          hex0, hex1, hex2, hex3, hex4, hex5,
    output logic [9:0]          ledr
);

    // Suppress unused high bits of inputs cleanly without coarse module-level waivers
    logic _unused_ok;
    assign _unused_ok = &{1'b0,
                          sw[9:2],
                          seq_cnt[SEQ_AW-1:7],
                          result_word[ACC_W-1:16],
                          1'b0};

    //-------------------------------------------------------------------------
    // 7-segment active-high pattern table (abcdefg)
    // DE10-Lite pinout: bit 0 = a, 1 = b, 2 = c, 3 = d, 4 = e, 5 = f, 6 = g
    // Anode active-low drive: out = ~{dp, seg_pattern(val)}
    //-------------------------------------------------------------------------
    function automatic logic [6:0] seg_pattern(input logic [3:0] val);
        case (val)
            4'h0: seg_pattern = 7'b0111111; // 0x3F
            4'h1: seg_pattern = 7'b0000110; // 0x06
            4'h2: seg_pattern = 7'b1011011; // 0x5B
            4'h3: seg_pattern = 7'b1001111; // 0x4F
            4'h4: seg_pattern = 7'b1100110; // 0x66
            4'h5: seg_pattern = 7'b1101101; // 0x6D
            4'h6: seg_pattern = 7'b1111101; // 0x7D
            4'h7: seg_pattern = 7'b0000111; // 0x07
            4'h8: seg_pattern = 7'b1111111; // 0x7F
            4'h9: seg_pattern = 7'b1101111; // 0x6F
            4'hA: seg_pattern = 7'b1110111; // 0x77
            4'hB: seg_pattern = 7'b1111100; // 0x7C
            4'hC: seg_pattern = 7'b0111001; // 0x39
            4'hD: seg_pattern = 7'b1011110; // 0x5E
            4'hE: seg_pattern = 7'b1111001; // 0x79
            4'hF: seg_pattern = 7'b1110001; // 0x71
        endcase
    endfunction

    //-------------------------------------------------------------------------
    // Latch last argmax index when inference completes
    // Shows the digit 0-9 after digits inference
    //-------------------------------------------------------------------------
    logic [COL_AW-1:0] last_argmax_idx_q;
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            last_argmax_idx_q <= '0;
        end else if (ctrl_state == CTRL_DONE) begin
            last_argmax_idx_q <= argmax_idx;
        end
    end

    // Use current argmax_idx while active, or latched last index once done
    logic [15:0] argmax_display_val;
    assign argmax_display_val = 16'(last_argmax_idx_q);

    //-------------------------------------------------------------------------
    // HEX3..HEX0 multiplexer driven by sw[1:0]
    // 00: rx_byte_cnt
    // 01: result_word[15:0]
    // 10: argmax_display_val
    // 11: err_cnt
    //-------------------------------------------------------------------------
    logic [15:0] hex_val_low;
    always_comb begin
        case (sw[1:0])
            2'b00: hex_val_low = rx_byte_cnt;
            2'b01: hex_val_low = result_word[15:0];
            2'b10: hex_val_low = argmax_display_val;
            2'b11: hex_val_low = err_cnt;
        endcase
    end

    //-------------------------------------------------------------------------
    // Heartbeat: 1 Hz blink on HEX0 decimal point (bit 7)
    // 50 MHz clock -> 25,000,000 cycles per half-second toggle (1 Hz full period)
    //-------------------------------------------------------------------------
    localparam logic [25:0] HEARTBEAT_HALF_SEC = 26'd25_000_000 - 26'd1;
    logic [25:0] hb_cnt;
    logic        heartbeat;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            hb_cnt    <= '0;
            heartbeat <= 1'b0;
        end else if (hb_cnt == HEARTBEAT_HALF_SEC) begin
            hb_cnt    <= '0;
            heartbeat <= ~heartbeat;
        end else begin
            hb_cnt    <= hb_cnt + 26'd1;
        end
    end

    // Active-low display segment outputs: ~{dp, seg_pattern(nibble)}
    assign hex0 = ~{heartbeat, seg_pattern(hex_val_low[3:0])};
    assign hex1 = ~{1'b0,      seg_pattern(hex_val_low[7:4])};
    assign hex2 = ~{1'b0,      seg_pattern(hex_val_low[11:8])};
    assign hex3 = ~{1'b0,      seg_pattern(hex_val_low[15:12])};

    // HEX5..HEX4: Control FSM state (hex byte)
    // ctrl_state_e is 3 bits: [2:0]
    assign hex4 = ~{1'b0,      seg_pattern({1'b0, ctrl_state})};
    assign hex5 = ~{1'b0,      seg_pattern(4'h0)};

    //-------------------------------------------------------------------------
    // Pulse stretcher for UART RX activity LED (~50 ms visible pulse)
    // 50 MHz * 0.05s = 2,500,000 cycles
    //-------------------------------------------------------------------------
    localparam logic [21:0] RX_STRETCH_CYCLES = 22'd2_500_000;
    logic [21:0] rx_pulse_cnt;
    logic        rx_led;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            rx_pulse_cnt <= '0;
            rx_led       <= 1'b0;
        end else if (rx_activity) begin
            rx_pulse_cnt <= RX_STRETCH_CYCLES;
            rx_led       <= 1'b1;
        end else if (rx_pulse_cnt != '0) begin
            rx_pulse_cnt <= rx_pulse_cnt - 22'd1;
            rx_led       <= 1'b1;
        end else begin
            rx_led       <= 1'b0;
        end
    end

    //-------------------------------------------------------------------------
    // LEDR mapping:
    // LEDR[9]:   compute_busy
    // LEDR[8]:   err_latched
    // LEDR[7]:   rx_led (stretched)
    // LEDR[6:0]: pass_idx and row counter activity from seq_cnt
    //-------------------------------------------------------------------------
    assign ledr[9]   = compute_busy;
    assign ledr[8]   = err_latched;
    assign ledr[7]   = rx_led;
    assign ledr[6:0] = seq_cnt[6:0];

endmodule : display_driver
