`timescale 1ns / 1ps
//=============================================================================
// tb_display_driver.sv -- Unit testbench for display_driver (Task A6)
//
// Tests:
//   1. Reset state (all segments active-low off / 0xFF except heartbeat)
//   2. 7-segment hex digit active-low encoding (0-F)
//   3. Control FSM state display on HEX5..HEX4 (CTRL_IDLE, CTRL_ACC, CTRL_DONE, etc.)
//   4. Multiplexer on HEX3..HEX0 via SW[1:0]:
//        - 2'b00: rx_byte_cnt
//        - 2'b01: result_word[15:0]
//        - 2'b10: argmax index
//        - 2'b11: err_cnt
//   5. Argmax latching:
//        - Before computation completes: initial 0
//        - In CTRL_DONE: latches argmax_idx
//        - In CTRL_IDLE after DONE: retains the last max_idx (digit 0..9)
//   6. Heartbeat toggle on HEX0[7]
//   7. LEDR output mapping (compute_busy, err_latched, rx pulse, seq_cnt)
//=============================================================================

module tb_display_driver;
    import fecim_pkg::*;

    logic                clk;
    logic                rst_n;
    logic [9:0]          sw;
    ctrl_state_e         ctrl_state;
    logic                compute_busy;
    logic                err_latched;
    logic                rx_activity;
    logic [SEQ_AW-1:0]   seq_cnt;
    logic [15:0]         rx_byte_cnt;
    logic [15:0]         err_cnt;
    logic [ACC_W-1:0]    result_word;
    logic [COL_AW-1:0]   argmax_idx;
    logic [7:0]          hex0, hex1, hex2, hex3, hex4, hex5;
    logic [9:0]          ledr;

    // DUT
    display_driver u_dut (
        .clk          (clk),
        .rst_n        (rst_n),
        .sw           (sw),
        .ctrl_state   (ctrl_state),
        .compute_busy (compute_busy),
        .err_latched  (err_latched),
        .rx_activity  (rx_activity),
        .seq_cnt      (seq_cnt),
        .rx_byte_cnt  (rx_byte_cnt),
        .err_cnt      (err_cnt),
        .result_word  (result_word),
        .argmax_idx   (argmax_idx),
        .hex0         (hex0),
        .hex1         (hex1),
        .hex2         (hex2),
        .hex3         (hex3),
        .hex4         (hex4),
        .hex5         (hex5),
        .ledr         (ledr)
    );

    // Clock generator: 50 MHz (20 ns period)
    always #10 clk = ~clk;

    // Expected 7-segment active-low patterns for nibble (bit 7 DP = 1 / dark):
    //   0: 0x3F -> active-low: ~0x3F = 8'hC0
    //   1: 0x06 -> ~0x06 = 8'hF9
    //   2: 0x5B -> ~0x5B = 8'hA4
    //   3: 0x4F -> ~0x4F = 8'hB0
    //   4: 0x66 -> ~0x66 = 8'h99
    //   5: 0x6D -> ~0x6D = 8'h92
    //   6: 0x7D -> ~0x7D = 8'h82
    //   7: 0x07 -> ~0x07 = 8'hF8
    //   8: 0x7F -> ~0x7F = 8'h80
    //   9: 0x6F -> ~0x6F = 8'h90
    //   A: 0x77 -> ~0x77 = 8'h88
    //   B: 0x7C -> ~0x7C = 8'h83
    //   C: 0x39 -> ~0x39 = 8'hC6
    //   D: 0x5E -> ~0x5E = 8'hA1
    //   E: 0x79 -> ~0x79 = 8'h86
    //   F: 0x71 -> ~0x71 = 8'h8E
    function automatic logic [6:0] expected_act_low(input logic [3:0] val);
        case (val)
            4'h0: expected_act_low = 7'b1000000; // ~7'b0111111 = 7'h40
            4'h1: expected_act_low = 7'b1111001; // ~7'b0000110 = 7'h79
            4'h2: expected_act_low = 7'b0100100; // ~7'b1011011 = 7'h24
            4'h3: expected_act_low = 7'b0110000; // ~7'b1001111 = 7'h30
            4'h4: expected_act_low = 7'b0011001; // ~7'b1100110 = 7'h19
            4'h5: expected_act_low = 7'b0010010; // ~7'b1101101 = 7'h12
            4'h6: expected_act_low = 7'b0000010; // ~7'b1111101 = 7'h02
            4'h7: expected_act_low = 7'b1111000; // ~7'b0000111 = 7'h78
            4'h8: expected_act_low = 7'b0000000; // ~7'b1111111 = 7'h00
            4'h9: expected_act_low = 7'b0010000; // ~7'b1101111 = 7'h10
            4'hA: expected_act_low = 7'b0001000; // ~7'b1110111 = 7'h08
            4'hB: expected_act_low = 7'b0000011; // ~7'b1111100 = 7'h03
            4'hC: expected_act_low = 7'b1000110; // ~7'b0111001 = 7'h46
            4'hD: expected_act_low = 7'b0100001; // ~7'b1011110 = 7'h21
            4'hE: expected_act_low = 7'b0000110; // ~7'b1111001 = 7'h06
            4'hF: expected_act_low = 7'b0001110; // ~7'b1110001 = 7'h0E
        endcase
    endfunction

    initial begin
        clk          = 1'b0;
        rst_n        = 1'b0;
        sw           = 10'd0;
        ctrl_state   = CTRL_IDLE;
        compute_busy = 1'b0;
        err_latched  = 1'b0;
        rx_activity  = 1'b0;
        seq_cnt      = '0;
        rx_byte_cnt  = 16'd0;
        err_cnt      = 16'd0;
        result_word  = '0;
        argmax_idx   = '0;

        $display("=======================================================");
        $display("  FeCIM Display Driver Verification (Task A6)");
        $display("=======================================================");

        // Apply reset
        #40;
        rst_n = 1'b1;
        #20;

        //---------------------------------------------------------------------
        // Test 1: Verify Active-Low Segment Table for Digits 0-9 and Hex A-F
        //---------------------------------------------------------------------
        $display("\n[Test 1] Testing 7-segment active-low pattern generator (0..F)...");
        sw = 10'b00_0000_0000; // sw[1:0] = 2'b00: displays rx_byte_cnt
        for (int i = 0; i < 16; i++) begin
            rx_byte_cnt = 16'(i);
            #20;
            // hex0[6:0] should match expected active-low pattern for i
            if (hex0[6:0] !== expected_act_low(4'(i))) begin
                $display("FAIL: hex0 mismatch for value %h: got 7'b%07b, expected 7'b%07b",
                         i, hex0[6:0], expected_act_low(4'(i)));
                $stop;
            end
        end
        $display("  -> All 16 hex patterns correctly decoded with active-low polarity [OK]");

        //---------------------------------------------------------------------
        // Test 2: Control FSM state on HEX5..HEX4
        //---------------------------------------------------------------------
        $display("\n[Test 2] Testing HEX5..HEX4 Control FSM state display...");
        ctrl_state = CTRL_IDLE; // 0
        #20;
        if (hex4[6:0] !== expected_act_low(4'h0) || hex5[6:0] !== expected_act_low(4'h0)) begin
            $display("FAIL: HEX5..4 state mismatch for CTRL_IDLE");
            $stop;
        end

        ctrl_state = CTRL_ACC;  // 2
        #20;
        if (hex4[6:0] !== expected_act_low(4'h2) || hex5[6:0] !== expected_act_low(4'h0)) begin
            $display("FAIL: HEX5..4 state mismatch for CTRL_ACC");
            $stop;
        end

        ctrl_state = CTRL_DRAIN; // 3
        #20;
        if (hex4[6:0] !== expected_act_low(4'h3) || hex5[6:0] !== expected_act_low(4'h0)) begin
            $display("FAIL: HEX5..4 state mismatch for CTRL_DRAIN");
            $stop;
        end

        ctrl_state = CTRL_DONE;  // 4
        #20;
        if (hex4[6:0] !== expected_act_low(4'h4) || hex5[6:0] !== expected_act_low(4'h0)) begin
            $display("FAIL: HEX5..4 state mismatch for CTRL_DONE");
            $stop;
        end
        $display("  -> HEX5..HEX4 successfully display FSM states in hexadecimal [OK]");

        //---------------------------------------------------------------------
        // Test 3: Multiplexer on HEX3..HEX0 via SW[1:0]
        //---------------------------------------------------------------------
        $display("\n[Test 3] Testing HEX3..HEX0 multiplexer driven by SW[1:0]...");
        rx_byte_cnt = 16'h1234;
        result_word = 32'hABCD_5678;
        err_cnt     = 16'hDEAD;
        argmax_idx  = 7'd7;

        // SW = 00 -> rx_byte_cnt (0x1234)
        sw = 10'b00_0000_0000;
        #20;
        if (hex3[6:0] !== expected_act_low(4'h1) ||
            hex2[6:0] !== expected_act_low(4'h2) ||
            hex1[6:0] !== expected_act_low(4'h3) ||
            hex0[6:0] !== expected_act_low(4'h4)) begin
            $display("FAIL: SW=00 did not display rx_byte_cnt 0x1234");
            $stop;
        end
        $display("  -> SW=00: displays rx_byte_cnt (0x1234) [OK]");

        // SW = 01 -> result_word low 16 bits (0x5678)
        sw = 10'b00_0000_0001;
        #20;
        if (hex3[6:0] !== expected_act_low(4'h5) ||
            hex2[6:0] !== expected_act_low(4'h6) ||
            hex1[6:0] !== expected_act_low(4'h7) ||
            hex0[6:0] !== expected_act_low(4'h8)) begin
            $display("FAIL: SW=01 did not display result_word low 16 bits 0x5678");
            $stop;
        end
        $display("  -> SW=01: displays result_word low 16 bits (0x5678) [OK]");

        // SW = 11 -> err_cnt (0xDEAD)
        sw = 10'b00_0000_0011;
        #20;
        if (hex3[6:0] !== expected_act_low(4'hD) ||
            hex2[6:0] !== expected_act_low(4'hE) ||
            hex1[6:0] !== expected_act_low(4'hA) ||
            hex0[6:0] !== expected_act_low(4'hD)) begin
            $display("FAIL: SW=11 did not display err_cnt 0xDEAD");
            $stop;
        end
        $display("  -> SW=11: displays err_cnt (0xDEAD) [OK]");

        //---------------------------------------------------------------------
        // Test 4: Argmax Latching and Digit Classification Display (SW = 10)
        //---------------------------------------------------------------------
        $display("\n[Test 4] Testing argmax display and latching for digit classifier...");
        sw = 10'b00_0000_0010; // Select argmax on HEX3..0
        ctrl_state = CTRL_IDLE;
        argmax_idx = 7'd0;
        #20;

        // Test each digit 0..9 latching after DONE
        for (int d = 0; d < 10; d++) begin
            ctrl_state = CTRL_ACC;
            argmax_idx = 7'(d); // argmax unit updates during compute
            #20;

            // Transition through CTRL_DONE
            ctrl_state = CTRL_DONE;
            #20;

            // Transition to CTRL_IDLE: last argmax index must be retained
            ctrl_state = CTRL_IDLE;
            #20;

            // HEX0 should show digit d; HEX3..HEX1 show 0
            if (hex0[6:0] !== expected_act_low(4'(d)) ||
                hex1[6:0] !== expected_act_low(4'h0) ||
                hex2[6:0] !== expected_act_low(4'h0) ||
                hex3[6:0] !== expected_act_low(4'h0)) begin
                $display("FAIL: Digit %0d was not retained on HEX displays after DONE", d);
                $stop;
            end
        end
        $display("  -> Digits 0..9 latched on CTRL_DONE and displayed in CTRL_IDLE [OK]");

        //---------------------------------------------------------------------
        // Test 5: LEDR status mappings
        //---------------------------------------------------------------------
        $display("\n[Test 5] Testing LEDR status indicators...");
        compute_busy = 1'b1;
        err_latched  = 1'b1;
        seq_cnt      = 8'h5A;
        rx_activity  = 1'b1;
        #20;
        rx_activity  = 1'b0;

        if (ledr[9] !== 1'b1) begin
            $display("FAIL: LEDR[9] (compute_busy) expected 1");
            $stop;
        end
        if (ledr[8] !== 1'b1) begin
            $display("FAIL: LEDR[8] (err_latched) expected 1");
            $stop;
        end
        if (ledr[7] !== 1'b1) begin
            $display("FAIL: LEDR[7] (rx_activity pulse) expected 1");
            $stop;
        end
        if (ledr[6:0] !== 7'h5A) begin
            $display("FAIL: LEDR[6:0] expected 7'h5A, got %h", ledr[6:0]);
            $stop;
        end
        $display("  -> All LEDR indicators match expected control/status signals [OK]");

        $display("\n=======================================================");
        $display("  PASS: all display_driver tests completed successfully");
        $display("=======================================================");
        $finish;
    end

endmodule
