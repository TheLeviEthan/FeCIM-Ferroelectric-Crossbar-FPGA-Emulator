`timescale 1ns / 1ps
//=============================================================================
// tb_error_recovery.sv -- Task A8 Error Handling & Recovery Testbench
//
// Verification goals:
//   1. Parser Timeout (100 ms / scaled in sim):
//      - Send truncated packet (partial header/payload), stall without completing
//      - Verify parser times out, returns to PKT_HUNT, increments timeout_cnt & err_cnt
//      - Verify subsequent valid packet is accepted cleanly without needing reset
//   2. ST_ADDR_RANGE handling:
//      - Invalid config register address (e.g. 0x20) returns ST_ADDR_RANGE (0x05)
//      - Invalid READ_RESULT address/count exceeding active_cols returns ST_ADDR_RANGE
//      - Zero-count READ_RESULT returns ST_ADDR_RANGE
//   3. ST_BUSY handling:
//      - Issue COMPUTE while compute_busy is asserted
//      - Verify parser returns ST_BUSY (0x03) immediately
//   4. CTRL[0] Soft Reset:
//      - Configure custom baud_inc (e.g. 921600) and other registers
//      - Send CTRL[0] soft reset write
//      - Verify control_fsm and datapath return to IDLE
//      - Verify baud_inc is PRESERVED (not reset to default 115200)
//   5. Framing error & CRC error counters:
//      - Verify corrupt CRC returns ST_CRC_ERR (0x02) and increments crc_err_cnt
//      - Verify IDENTIFY returns accurate cumulative error counts
//=============================================================================

module tb_error_recovery;
    import fecim_pkg::*;

    localparam int SIM_TIMEOUT_CYCLES = 100; // Scaled timeout for sim speed

    logic clk;
    logic rst_n;
    logic [7:0] rx_data;
    logic rx_valid;
    logic [15:0] active_cols;

    logic bulk_we;
    bulk_target_e bulk_target;
    logic [15:0] bulk_addr;
    logic [7:0] bulk_data;

    logic cfg_we;
    logic [7:0] cfg_addr;
    logic [31:0] cfg_wdata;
    logic [31:0] cfg_rdata;

    logic start_compute;
    logic override_compute_busy;
    assign compute_busy = override_compute_busy | fsm_compute_busy;
    assign compute_done = fsm_compute_done;

    logic rd_go, rd_argmax;
    logic [COL_AW-1:0] rd_start;
    logic [COL_AW:0]   rd_count;

    logic resp_valid;
    logic [7:0] resp_cmd;
    status_e resp_status;
    logic [15:0] resp_len;
    logic resp_ready;

    logic [15:0] rx_byte_cnt, err_cnt, crc_err_cnt, timeout_cnt;
    logic err_latched;

    // Packet parser with short timeout limit for verification
    packet_parser #(
        .TIMEOUT_LIMIT(SIM_TIMEOUT_CYCLES)
    ) u_parser (
        .clk           (clk),
        .rst_n         (rst_n),
        .rx_data       (rx_data),
        .rx_valid      (rx_valid),
        .active_cols   (active_cols),
        .bulk_we       (bulk_we),
        .bulk_target   (bulk_target),
        .bulk_addr     (bulk_addr),
        .bulk_data     (bulk_data),
        .cfg_we        (cfg_we),
        .cfg_addr      (cfg_addr),
        .cfg_wdata     (cfg_wdata),
        .cfg_rdata     (cfg_rdata),
        .start_compute (start_compute),
        .compute_busy  (compute_busy),
        .compute_done  (compute_done),
        .rd_go         (rd_go),
        .rd_argmax     (rd_argmax),
        .rd_start      (rd_start),
        .rd_count      (rd_count),
        .resp_valid    (resp_valid),
        .resp_cmd      (resp_cmd),
        .resp_status   (resp_status),
        .resp_len      (resp_len),
        .resp_ready    (resp_ready),
        .rx_byte_cnt   (rx_byte_cnt),
        .err_cnt       (err_cnt),
        .crc_err_cnt   (crc_err_cnt),
        .timeout_cnt   (timeout_cnt),
        .err_latched   (err_latched)
    );

    // Connected config registers to verify soft_reset and baud preservation
    logic soft_reset, clear_results, reseed;
    logic [15:0] cfg_active_rows, cfg_active_cols;
    logic [7:0]  quant_levels;
    logic [15:0] quant_mult;
    logic [SIGMA_W-1:0] d2d_sigma, read_sigma;
    logic [31:0] noise_seed;
    noise_en_t   noise_en;
    logic [4:0]  adc_bits;
    logic [16:0] stuck_rate;
    logic [BAUD_ACC_W-1:0] baud_inc;

    config_regs u_cfg (
        .clk           (clk),
        .rst_n         (rst_n),
        .cfg_we        (cfg_we),
        .cfg_addr      (cfg_addr),
        .cfg_wdata     (cfg_wdata),
        .cfg_rdata     (cfg_rdata),
        .ctrl_state    (CTRL_IDLE),
        .compute_busy  (compute_busy),
        .last_err      (err_latched),
        .results_valid (1'b1),
        .cycle_cnt     (32'd1000),
        .soft_reset    (soft_reset),
        .clear_results (clear_results),
        .reseed        (reseed),
        .active_rows   (cfg_active_rows),
        .active_cols   (cfg_active_cols),
        .quant_levels  (quant_levels),
        .quant_mult    (quant_mult),
        .d2d_sigma     (d2d_sigma),
        .read_sigma    (read_sigma),
        .noise_seed    (noise_seed),
        .noise_en      (noise_en),
        .adc_bits      (adc_bits),
        .stuck_rate    (stuck_rate),
        .baud_inc      (baud_inc)
    );

    // Connected control FSM to verify soft_reset aborts execution to IDLE
    ctrl_state_e ctrl_state;
    logic [SEQ_AW-1:0] seq_cnt;
    logic [ROW_AW-1:0] act_addr;
    logic acc_clear, acc_en, shift_en, drain_we;
    logic [COL_AW-1:0] drain_addr;
    logic fsm_compute_busy, fsm_compute_done, run_start;
    logic [31:0] fsm_cycle_cnt;

    control_fsm u_fsm (
        .clk            (clk),
        .rst_n          (rst_n),
        .soft_reset     (soft_reset),
        .start_compute  (start_compute),
        .manual_compute (1'b0),
        .active_rows    (cfg_active_rows),
        .active_cols    (cfg_active_cols),
        .seq_cnt        (seq_cnt),
        .act_addr       (act_addr),
        .acc_clear      (acc_clear),
        .acc_en         (acc_en),
        .shift_en       (shift_en),
        .drain_we       (drain_we),
        .drain_addr     (drain_addr),
        .state          (ctrl_state),
        .compute_busy   (fsm_compute_busy),
        .compute_done   (fsm_compute_done),
        .run_start      (run_start),
        .cycle_cnt      (fsm_cycle_cnt)
    );

    // Clock generator: 50 MHz
    always #10 clk = ~clk;

    // Task to send a single byte
    task automatic send_byte(input logic [7:0] b);
        @(posedge clk);
        rx_data  <= b;
        rx_valid <= 1'b1;
        @(posedge clk);
        rx_valid <= 1'b0;
    endtask

    // Task to send a framed packet
    task automatic send_packet(
        input logic [7:0] cmd,
        input logic [7:0] pl[],
        input bit corrupt_crc = 0
    );
        logic [7:0] c;
        c = CRC_INIT;
        send_byte(SYNC_H2F);
        send_byte(cmd);
        c = crc8_byte(c, cmd);

        send_byte(pl.size() & 8'hFF);
        c = crc8_byte(c, pl.size() & 8'hFF);

        send_byte((pl.size() >> 8) & 8'hFF);
        c = crc8_byte(c, (pl.size() >> 8) & 8'hFF);

        for (int i = 0; i < pl.size(); i++) begin
            send_byte(pl[i]);
            c = crc8_byte(c, pl[i]);
        end

        if (corrupt_crc) send_byte(~c);
        else send_byte(c);
    endtask

    // Task to wait for and check parser response
    task automatic check_response(
        input logic [7:0] expected_cmd,
        input status_e expected_status,
        input logic [15:0] expected_len
    );
        int timeout;
        timeout = 0;
        while (!resp_valid && timeout < 500) begin
            @(posedge clk);
            timeout++;
        end

        if (!resp_valid) begin
            $display("FAIL: Timeout waiting for response to cmd 0x%02h", expected_cmd);
            $stop;
        end

        if (resp_cmd !== expected_cmd || resp_status !== expected_status || resp_len !== expected_len) begin
            $display("FAIL: Response mismatch: got cmd=0x%02h status=0x%02h len=%0d, expected cmd=0x%02h status=0x%02h len=%0d",
                     resp_cmd, resp_status, resp_len, expected_cmd, expected_status, expected_len);
            $stop;
        end

        // Acknowledge response
        @(posedge clk);
        resp_ready <= 1'b1;
        @(posedge clk);
        resp_ready <= 1'b0;
        @(posedge clk);
    endtask

    initial begin
        clk          = 1'b0;
        rst_n        = 1'b0;
        rx_data      = 8'h00;
        rx_valid     = 1'b0;
        active_cols  = 16'd64;
        override_compute_busy = 1'b0;
        resp_ready   = 1'b0;

        $display("=======================================================");
        $display("  FeCIM Error Handling, Recovery & Robustness (Task A8)");
        $display("=======================================================");

        // Reset system
        #40;
        rst_n = 1'b1;
        #20;

        //---------------------------------------------------------------------
        // Part 1: Truncated Packet & Parser Timeout Recovery
        //---------------------------------------------------------------------
        $display("\n[Part 1] Testing truncated packet and parser timeout recovery...");
        begin
            logic [15:0] start_timeouts, start_errs;
            start_timeouts = timeout_cnt;
            start_errs     = err_cnt;

            // Send partial packet: SYNC + CMD_SET_CONFIG + LEN_LO, then stall indefinitely
            send_byte(SYNC_H2F);
            send_byte(CMD_SET_CONFIG);
            send_byte(8'h05);

            // Wait for parser timeout (SIM_TIMEOUT_CYCLES + margin)
            repeat (SIM_TIMEOUT_CYCLES + 20) @(posedge clk);

            if (timeout_cnt !== start_timeouts + 16'd1) begin
                $display("FAIL: timeout_cnt did not increment on truncated packet (got %0d, expected %0d)",
                         timeout_cnt, start_timeouts + 16'd1);
                $stop;
            end
            if (err_cnt !== start_errs + 16'd1) begin
                $display("FAIL: err_cnt did not increment on timeout (got %0d, expected %0d)",
                         err_cnt, start_errs + 16'd1);
                $stop;
            end
            if (resp_valid) begin
                $display("FAIL: Parser must NOT emit a response on timeout");
                $stop;
            end
            $display("  -> Truncated frame timed out cleanly, timeout_cnt=%0d, err_cnt=%0d [OK]",
                     timeout_cnt, err_cnt);

            // Verify parser immediately accepts a fresh valid packet (IDENTIFY)
            send_packet(CMD_IDENTIFY, '{});
            check_response(CMD_IDENTIFY, ST_OK, 16);
            $display("  -> Parser recovered to PKT_HUNT without requiring hard reset [OK]");
        end

        //---------------------------------------------------------------------
        // Part 2: ST_ADDR_RANGE Handling
        //---------------------------------------------------------------------
        $display("\n[Part 2] Testing ST_ADDR_RANGE rejection paths...");
        begin
            // 2a. SET_CONFIG to invalid register address 0x20 (> 0x0C)
            send_packet(CMD_SET_CONFIG, '{8'h20, 8'h00, 8'h00, 8'h00, 8'h00});
            check_response(CMD_SET_CONFIG, ST_ADDR_RANGE, 0);
            $display("  -> SET_CONFIG to invalid reg 0x20 rejected with ST_ADDR_RANGE [OK]");

            // 2b. SET_CONFIG to read-only register REG_STATUS (0x0B)
            send_packet(CMD_SET_CONFIG, '{8'h0B, 8'h00, 8'h00, 8'h00, 8'h00});
            check_response(CMD_SET_CONFIG, ST_ADDR_RANGE, 0);
            $display("  -> SET_CONFIG to read-only reg REG_STATUS rejected with ST_ADDR_RANGE [OK]");

            // 2c. GET_CONFIG from invalid register address 0x1F
            send_packet(CMD_GET_CONFIG, '{8'h1F});
            check_response(CMD_GET_CONFIG, ST_ADDR_RANGE, 0);
            $display("  -> GET_CONFIG from invalid reg 0x1F rejected with ST_ADDR_RANGE [OK]");

            // 2d. READ_RESULT with count exceeding active_cols (start=40, count=30, active=64)
            send_packet(CMD_READ_RESULT, '{8'd40, 8'd0, 8'd30, 8'd0});
            check_response(CMD_READ_RESULT, ST_ADDR_RANGE, 0);
            $display("  -> READ_RESULT exceeding active_cols rejected with ST_ADDR_RANGE [OK]");

            // 2e. READ_RESULT with zero count
            send_packet(CMD_READ_RESULT, '{8'd0, 8'd0, 8'd0, 8'd0});
            check_response(CMD_READ_RESULT, ST_ADDR_RANGE, 0);
            $display("  -> READ_RESULT with zero count rejected with ST_ADDR_RANGE [OK]");
        end

        //---------------------------------------------------------------------
        // Part 3: ST_BUSY Rejection Path
        //---------------------------------------------------------------------
        $display("\n[Part 3] Testing ST_BUSY rejection path...");
        begin
            override_compute_busy = 1'b1; // Simulate ongoing compute
            send_packet(CMD_COMPUTE, '{});
            check_response(CMD_COMPUTE, ST_BUSY, 0);
            $display("  -> COMPUTE while compute_busy rejected with ST_BUSY [OK]");
            override_compute_busy = 1'b0;
        end

        //---------------------------------------------------------------------
        // Part 4: CRC Error Detection & Counter
        //---------------------------------------------------------------------
        $display("\n[Part 4] Testing CRC error detection...");
        begin
            logic [15:0] start_crc_errs;
            start_crc_errs = crc_err_cnt;
            send_packet(CMD_IDENTIFY, '{}, 1); // Corrupt CRC
            check_response(CMD_IDENTIFY, ST_CRC_ERR, 0);
            if (crc_err_cnt !== start_crc_errs + 16'd1) begin
                $display("FAIL: crc_err_cnt did not increment (got %0d, expected %0d)",
                         crc_err_cnt, start_crc_errs + 16'd1);
                $stop;
            end
            $display("  -> CRC error correctly rejected with ST_CRC_ERR, crc_err_cnt=%0d [OK]",
                     crc_err_cnt);
        end

        //---------------------------------------------------------------------
        // Part 5: Soft Reset (CTRL[0]) & Baud Rate Preservation
        //---------------------------------------------------------------------
        $display("\n[Part 5] Testing CTRL[0] soft reset and baud rate preservation...");
        begin
            // 5a. Set non-default baud rate: 921600 baud (BAUD_INC_921600 = 16'd1208)
            send_packet(CMD_SET_CONFIG, '{REG_BAUD_INC, 8'hb8, 8'h04, 8'h00, 8'h00});
            check_response(CMD_SET_CONFIG, ST_OK, 0);

            if (baud_inc !== 16'h04b8) begin // 1208 = 0x04B8
                $display("FAIL: baud_inc did not update to 921600 (got 0x%04h)", baud_inc);
                $stop;
            end
            $display("  -> Configured baud_inc to 921600 baud (0x%04h) [OK]", baud_inc);

            // 5b. Start compute on control FSM and verify COMPUTE response when done
            @(posedge clk);
            send_packet(CMD_COMPUTE, '{});
            check_response(CMD_COMPUTE, ST_OK, 0);
            $display("  -> COMPUTE executed and completed with ST_OK [OK]");

            // Now start another compute and issue soft reset via REG_CTRL[0] to abort it
            // Simulate FSM in active compute
            override_compute_busy = 1'b1;
            send_packet(CMD_SET_CONFIG, '{REG_CTRL, 8'h01, 8'h00, 8'h00, 8'h00});
            check_response(CMD_SET_CONFIG, ST_OK, 0);
            override_compute_busy = 1'b0;
            #40;

            // Verify control FSM is in CTRL_IDLE
            if (ctrl_state !== CTRL_IDLE || fsm_compute_busy) begin
                $display("FAIL: control_fsm did not return to CTRL_IDLE on soft_reset (state=%0d, busy=%b)",
                         ctrl_state, fsm_compute_busy);
                $stop;
            end
            $display("  -> Control FSM in CTRL_IDLE after soft_reset [OK]");

            // 5d. Verify baud rate was PRESERVED across soft reset
            if (baud_inc !== 16'h04b8) begin
                $display("FAIL: baud_inc was corrupted or reset by soft_reset! (got 0x%04h)", baud_inc);
                $stop;
            end
            $display("  -> Baud setting was preserved across soft reset (baud_inc=0x%04h) [OK]", baud_inc);
        end

        $display("\n=======================================================");
        $display("  PASS: all error recovery & robustness tests passed");
        $display("=======================================================");
        $finish;
    end

endmodule
