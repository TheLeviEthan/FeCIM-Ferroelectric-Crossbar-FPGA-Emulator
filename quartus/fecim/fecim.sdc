<<<<<<< HEAD
create_clock -name clk -period 20.000 [get_ports MAX10_CLK1_50]
derive_clock_uncertainty

# Asynchronous inputs — no timing relationship to clk
set_false_path -from [get_ports ARDUINO_IO0]
set_false_path -from [get_ports {KEY[*]}]
set_false_path -from [get_ports {SW[*]}]

# Outputs with no external timing requirement
set_false_path -to [get_ports {LEDR[*]}]
set_false_path -to [get_ports {HEX0[*]}]
set_false_path -to [get_ports {HEX1[*]}]
set_false_path -to [get_ports {HEX2[*]}]
set_false_path -to [get_ports {HEX3[*]}]
set_false_path -to [get_ports {HEX4[*]}]
set_false_path -to [get_ports {HEX5[*]}]
set_false_path -to [get_ports ARDUINO_IO1]
=======
create_clock -name clk50 -period 20.000 [get_ports MAX10_CLK1_50]
derive_clock_uncertainty
>>>>>>> fb591b2 (git apply _claude_xfer/lane-b-protected-files.patch)
