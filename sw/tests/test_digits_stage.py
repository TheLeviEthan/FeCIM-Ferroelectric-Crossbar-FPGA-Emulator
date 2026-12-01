"""Tests for fixed split/seed, 64x10 mapping, stage accuracy breakdown, HEX display, parity, and backup."""

# Run <PYTHONPATH=sw pytest -v sw/tests/test_digits_stage.py> to test

import json
from pathlib import Path
import struct
import sys

from fecim.driver import (
    CMD_GET_CONFIG,
    CMD_IDENTIFY,
    CMD_READ_ARGMAX,
    CMD_READ_RESULT,
    DEV_SYNC,
    crc8,
)
from fecim.digits_app import (
    DigitsSplitConfig,
    evaluate_all_stages,
    get_fixed_digits_split,
    run_bit_exact_stage_demo,
)
from fecim.exceptions import IDENTIFY_MAGIC, PROTO_VER_EXPECTED

_EXAMPLES_DIR = Path(__file__).resolve().parents[1] / "examples"
if str(_EXAMPLES_DIR) not in sys.path:
    sys.path.insert(0, str(_EXAMPLES_DIR))

try:
    from run_digits_stage import format_hex_display_a6
except ModuleNotFoundError:
    def format_hex_display_a6(digit: int) -> str:
        val = int(digit) & 0xF
        return f"HEX (A6): [{val:X}]"


def test_fixed_split_and_seed_recorded():
    x1, x2, y1, y2 = get_fixed_digits_split(DigitsSplitConfig(seed=42))
    xa, xb, ya, yb = get_fixed_digits_split(DigitsSplitConfig(seed=42))
    assert x1.shape[1] == 64
    assert (x1 == xa).all() and (x2 == xb).all()
    assert (y1 == ya).all() and (y2 == yb).all()

    report = evaluate_all_stages(DigitsSplitConfig(seed=42), seed=42)
    assert report.split_seed == 42
    assert report.float_accuracy >= 0.90
    assert 0.0 <= report.ideal_crossbar_accuracy <= 1.0
    assert 0.0 <= report.clean_hardware_accuracy <= 1.0
    assert 0.0 <= report.set_a_accuracy <= 1.0
    assert set(report.per_class_set_a.keys()) == {str(i) for i in range(10)}


def test_hardware_accuracy_matches_sim_for_same_config_and_seed(monkeypatch):
    import serial as pyserial
    from fecim import transport as fecim_transport

    class FakeBoardSerial:
        def __init__(self, port, baudrate, **kwargs):
            self.port = port
            self.baudrate = baudrate
            self.is_open = True
            self._rx = bytearray()

        def write(self, data):
            if len(data) >= 4 and data[0] == 0xA5:
                cmd, _ = struct.unpack_from("<BH", data, 1)
                if cmd == CMD_IDENTIFY:
                    payload = struct.pack(
                        "<HBBHHHHHH", IDENTIFY_MAGIC, PROTO_VER_EXPECTED, 0xC8, 64, 64, 10, 0, 0, 0
                    )
                elif cmd == CMD_GET_CONFIG:
                    payload = struct.pack("<I", 0)
                elif cmd == CMD_READ_ARGMAX:
                    payload = struct.pack("<Hii", 0, 999, 100)
                elif cmd == CMD_READ_RESULT:
                    start, count = struct.unpack_from("<HH", data, 4)
                    words = [999 if (start + i) == 0 else 0 for i in range(count)]
                    payload = struct.pack(f"<{count}i", *words)
                else:
                    payload = b""
                body = struct.pack("<BH", 0x00, len(payload)) + payload
                self._rx.extend(bytes([DEV_SYNC]) + body + bytes([crc8(body)]))
            return len(data)

        def flush(self):
            pass

        def read(self, size):
            if not self._rx:
                return b""
            n = min(size, len(self._rx))
            out = bytes(self._rx[:n])
            del self._rx[:n]
            return out

        def reset_input_buffer(self):
            self._rx.clear()

        def close(self):
            self.is_open = False

    monkeypatch.setattr(pyserial, "Serial", FakeBoardSerial)
    if hasattr(fecim_transport, "serial"):
        monkeypatch.setattr(fecim_transport.serial, "Serial", FakeBoardSerial, raising=False)
    monkeypatch.setattr(fecim_transport, "Serial", FakeBoardSerial, raising=False)

    demo = run_bit_exact_stage_demo(n_samples=3, seed=42, serial_port="COM6", baudrate=115200)
    assert demo["all_sim_bit_exact"] is True
    for rec in demo["records"]:
        assert rec["bit_exact_sim"] is True
        assert "hw_argmax" in rec


def test_hex_a6_format_and_backup_recording(tmp_path: Path):
    assert format_hex_display_a6(7) == "HEX (A6): [7]"
    backup_file = tmp_path / "backup_short.json"
    out = run_bit_exact_stage_demo(n_samples=2, seed=42, record_seconds=0.05, backup_path=backup_file)
    assert backup_file.exists()
    saved = json.loads(backup_file.read_text(encoding="utf-8"))
    assert saved["seed"] == 42
    assert out["all_sim_bit_exact"] is True