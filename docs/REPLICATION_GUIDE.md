# FeCIM DE10-Lite Hardware Replication Guide

This guide provides tested, step-by-step instructions to replicate the **FeCIM (Ferroelectric Crossbar In-Memory Computing FPGA Emulator)** on a physical Terasic DE10-Lite board from a release package or clean repository clone.

---

## 1. Required Hardware (Bill of Materials)

| Component | Specification | Description |
| :--- | :--- | :--- |
| **FPGA Board** | Terasic DE10-Lite | Intel MAX 10 `10M50DAF484C7G` |
| **USB-UART Dongle** | Silicon Labs CP2102 or CH340 | **3.3 V Logic Level Required** |
| **Jumper Wires** | 3× Female-to-Female | TX, RX, and GND |
| **Programming Cable** | USB Type-A to Mini-B | For onboard USB-Blaster JTAG programmer |
| **Serial Cable** | USB Type-A to Micro-USB (or module connector) | For CP2102 UART serial communications |

---

## 2. Wiring & Electrical Safety

> [!CAUTION]
> **3.3V Voltage Warning:**
> The Arduino header I/O bank on the DE10-Lite operates at **3.3 V LVTTL**. Connecting 5 V signals will permanently damage the MAX 10 FPGA pins!
> - Confirm your CP2102 dongle voltage jumper is set to **3.3 V** (not 5 V).
> - With USB plugged into the dongle and disconnected from the FPGA, verify with a multimeter that the idle TX pin measures ~3.3 V relative to GND.
> - **DO NOT CONNECT VCC** between the dongle and the DE10-Lite. Both devices draw power from their respective USB connections.

### Wiring Schematic

![DE10-Lite to CP2102 Wiring Diagram](img/de10_lite_cp2102_wiring.svg)

### Pin Table

| CP2102 Dongle Pin | DE10-Lite Arduino Header | FPGA Signal | FPGA Top Pin | Wire Function |
| :--- | :--- | :--- | :--- | :--- |
| **TXD** | `IO0` | `ARDUINO_IO0` (`rxd`) | `PIN_AB5` | Host TX → FPGA RX |
| **RXD** | `IO1` | `ARDUINO_IO1` (`txd`) | `PIN_AB6` | FPGA TX → Host RX |
| **GND** | Header `GND` | System Ground | Header `GND` | Common Ground Reference |
| **VCC** | *Not Connected* | — | — | **Do Not Connect** |

*Note the crossover: Dongle TX connects to FPGA RX (`IO0`), and Dongle RX connects to FPGA TX (`IO1`).*

---

## 3. Toolchain & Dependencies

- **Quartus Prime Lite**: Version 16.0 or later (tested on Quartus Prime Lite 25.1std.0 Build 1129 for MAX 10).
- **USB-Blaster Drivers**: Installed with Quartus Prime Lite.
- **Python**: Version 3.10+ with `pyserial` and `pytest`.

Install Python requirements:
```bash
pip install pyserial pytest
```

---

## 4. Programming the FPGA Board

Connect the Mini-USB cable to the DE10-Lite USB-Blaster port and plug it into your computer.

### Option A: Using Command-Line Programmer (`quartus_pgm`)

Run from PowerShell / Terminal:
```powershell
# List hardware cables to find the USB-Blaster index
quartus_pgm -l

# Program the release SRAM Object File (.sof)
quartus_pgm -m jtag -c 1 -o "p;release/fecim_release_v02.sof"
```

*(Replace `-c 1` with your USB-Blaster cable number if different).*

### Option B: Using Quartus GUI Programmer

1. Open **Quartus Prime Lite**.
2. Go to **Tools** → **Programmer**.
3. Click **Hardware Setup...** and select **USB-Blaster**.
4. Click **Add File...** and select `release/fecim_release_v02.sof` (or `quartus/fecim/output_files/fecim.sof`).
5. Check the **Program/Configure** checkbox for the `10M50DA` device.
6. Click **Start**. Progress bar should reach 100% (Successful).

---

## 5. Visual Board Bring-Up Verification

Immediately upon programming:
1. **Heartbeat LED**: The decimal point on `HEX0[7]` should blink at exactly **1 Hz** (0.5s ON, 0.5s OFF), confirming the 50 MHz clock is operating.
2. **Status Displays (`HEX5..HEX4`)**: Shows `00` indicating `CTRL_IDLE` state.
3. **Displays `HEX3..HEX0`**: Displays `0000` (initial RX byte counter or latched digit).
4. **Pushbutton Reset (`KEY0`)**: Pressing `KEY0` performs a synchronous master reset.
5. **Manual Compute (`KEY1`)**: Pressing `KEY1` initiates a hardware compute cycle on whatever weights/activations are loaded, showing the result on `HEX0` without needing a host connection.

---

## 6. Host Communication: The First Command to Run

Plug the CP2102 USB dongle into the host computer. Find the serial COM port (e.g., `COM3` on Windows, or `/dev/ttyUSB0` on Linux/macOS).

### 1. Run IDENTIFY Query

Run the Python verification script:
```python
import serial
import struct

# 1. Open serial connection at 921,600 baud (or 115,200 initial default)
ser = serial.Serial(port="COM3", baudrate=921600, timeout=1.0)

# 2. Build CMD_IDENTIFY (0x06) packet with CRC-8
# SYNC (0xA5) + CMD (0x06) + LEN_LO (0x00) + LEN_HI (0x00) + CRC (0x7D)
ident_pkt = bytes([0xA5, 0x06, 0x00, 0x00, 0x7D])
ser.write(ident_pkt)

# 3. Read response: 5 header bytes + 16 payload bytes
resp = ser.read(21)
print(f"Raw Response: {resp.hex()}")

# Expected header: 0x5A (SYNC_F2H), 0x00 (ST_OK), 0x10 0x00 (Len = 16)
# Expected Magic: 0xFEC1 (little-endian: C1 FE)
magic, proto, build_id = struct.unpack("<H B B", resp[4:8])
print(f"Connected to FeCIM! Magic: 0x{magic:04X}, Proto: {proto}, Build ID: {build_id}")
ser.close()
```

### 2. Run the Automated Soak Test

To verify complete communication, memory writes, activations, and error handling:
```bash
python sw/soak_test.py --port COM3 --baud 921600 --duration-sec 60
```

---

## 7. Rebuilding from Source (Clean Clone)

To rebuild the bitstream from clean source:
```powershell
cd quartus\fecim
quartus_sh -t create_project.tcl
quartus_sh --flow compile fecim
```
The compiled bitstream will be generated at `quartus/fecim/output_files/fecim.sof`.
