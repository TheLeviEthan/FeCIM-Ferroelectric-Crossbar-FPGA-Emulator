load_package flow
project_new fecim -overwrite

set_global_assignment -name FAMILY "MAX 10"
set_global_assignment -name DEVICE 10M50DAF484C7G
set_global_assignment -name TOP_LEVEL_ENTITY fecim_top
set_global_assignment -name VERILOG_INPUT_VERSION SYSTEMVERILOG_2005
set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files

# Package first
foreach f {
    fecim_pkg.sv fecim_pkg_checks.sv fecim_top.sv
    uart/baud_gen.sv uart/uart_rx.sv uart/uart_tx.sv
    packet/packet_parser.sv packet/packet_tx.sv
    control/reset_sync.sv control/config_regs.sv control/control_fsm.sv
    control/readout_ser.sv control/display_driver.sv
    write/write_path.sv
    array/act_buffer.sv array/mac_array.sv array/mac_lane.sv
    array/read_noise.sv array/adc_quant.sv
    result/result_buffer.sv result/argmax_unit.sv
} {
    set_global_assignment -name SYSTEMVERILOG_FILE ../../rtl/$f
}
set_global_assignment -name SDC_FILE fecim.sdc

execute_flow -compile
project_close
