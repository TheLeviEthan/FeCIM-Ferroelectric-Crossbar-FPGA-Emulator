"""Tests for unified sim/serial sweep execution, CSV + provenance JSON, and resumability."""

# Run <PYTHONPATH=sw pytest -v sw/tests/test_sweep.py> to test

import csv
import json
from pathlib import Path
import numpy as np
import pytest

from fecim.crossbar import Crossbar
from fecim.sweep import SweepDefinition, SweepPoint, SweepRunner


class _SimulatedInterrupt(RuntimeError):
    pass


def test_same_sweep_definition_runs_unchanged_on_sim_and_serial(tmp_path: Path, monkeypatch):
    import struct
    import serial as pyserial
    from fecim import transport as fecim_transport
    from fecim.driver import crc8, DEV_SYNC, CMD_IDENTIFY, CMD_GET_CONFIG, CMD_READ_ARGMAX
    from fecim.exceptions import IDENTIFY_MAGIC, PROTO_VER_EXPECTED

    class FakeSerial:
        def __init__(self, port, baudrate, **kwargs):
            self.port = port
            self.baudrate = baudrate
            self.is_open = True
            self._rx = bytearray()

        def write(self, data):
            if len(data) >= 4 and data[0] == 0xA5:
                cmd, _ = struct.unpack_from("<BH", data, 1)
                if cmd == CMD_IDENTIFY:
                    payload = struct.pack("<HBBHHHHHH", IDENTIFY_MAGIC, PROTO_VER_EXPECTED, 0xA2, 64, 64, 10, 0, 0, 0)
                elif cmd == CMD_GET_CONFIG:
                    payload = struct.pack("<I", 0)
                elif cmd == CMD_READ_ARGMAX:
                    payload = struct.pack("<Hii", 1, 100, 50)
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

    monkeypatch.setattr(pyserial, "Serial", FakeSerial)
    if hasattr(fecim_transport, "serial"):
        monkeypatch.setattr(fecim_transport.serial, "Serial", FakeSerial, raising=False)
    monkeypatch.setattr(fecim_transport, "Serial", FakeSerial, raising=False)

    sweep = SweepDefinition(
        name="parity_sweep",
        tile_rows=8,
        tile_cols=4,
        default_parameter_set="nonexistent_ok",
        output_dir=tmp_path / "sim_res",
        points=(
            SweepPoint(point_id="p0", seed=0, read_sigma=0, noise_en=0),
            SweepPoint(point_id="p1", seed=99, read_sigma=10, noise_en=(1 << 2)),
        ),
    )

    samples = np.arange(24, dtype=np.uint8).reshape(3, 8)
    targets = [0, 1, 2]
    weights = np.ones((8, 4), dtype=np.int8)

    sim_cb = Crossbar(backend="sim", seed=0, tile_rows=8, tile_cols=4)
    sim_csv, sim_prov = SweepRunner(sim_cb, sweep).run(samples, targets, weights)
    sim_cb.close()

    ser_sweep = SweepDefinition(
        name=sweep.name,
        tile_rows=sweep.tile_rows,
        tile_cols=sweep.tile_cols,
        default_parameter_set=sweep.default_parameter_set,
        output_dir=tmp_path / "ser_res",
        points=sweep.points,
    )
    ser_cb = Crossbar(backend="serial", port="COM6", baudrate=115200, retries=1, tile_rows=8, tile_cols=4)
    ser_csv, ser_prov = SweepRunner(ser_cb, ser_sweep).run(samples, targets, weights)
    ser_cb.close()

    assert sim_csv.exists() and ser_csv.exists()
    assert sim_prov.exists() and ser_prov.exists()

    prov_data = json.loads(sim_prov.read_text(encoding="utf-8"))
    for key in ("git_hash", "build_id", "parameter_set", "seed", "backend", "per_class_accuracy"):
        assert key in prov_data
    assert prov_data["backend"] == "sim"
    assert set(prov_data["per_class_accuracy"].keys()) == {"0", "1", "2"}


def test_resumable_sweep_continues_where_interrupted(tmp_path: Path):
    sweep = SweepDefinition(
        name="resume_sweep",
        tile_rows=8,
        tile_cols=4,
        default_parameter_set="nonexistent_ok",
        output_dir=tmp_path / "resume_res",
        points=(
            SweepPoint(point_id="pt_a", seed=7),
            SweepPoint(point_id="pt_b", seed=8),
        ),
    )
    samples = np.arange(32, dtype=np.uint8).reshape(4, 8)
    targets = [0, 1, 2, 3]
    weights = np.arange(32, dtype=np.int8).reshape(8, 4)

    # Interrupt after 3 samples (mid-first point)
    counter = {"calls": 0}

    def fail_on_fourth(p_idx: int, s_idx: int):
        counter["calls"] += 1
        if counter["calls"] == 4:
            raise _SimulatedInterrupt("Simulated overnight interruption")

    cb1 = Crossbar(backend="sim", seed=0, tile_rows=8, tile_cols=4)
    runner1 = SweepRunner(cb1, sweep)
    with pytest.raises(_SimulatedInterrupt):
        runner1.run(samples, targets, weights, on_sample_hook=fail_on_fourth)
    cb1.close()

    with runner1.csv_path.open("r", encoding="utf-8") as fh:
        partial_rows = list(csv.DictReader(fh))
    assert len(partial_rows) == 3

    # Resume and finish all 2 points * 4 samples = 8 rows
    cb2 = Crossbar(backend="sim", seed=0, tile_rows=8, tile_cols=4)
    runner2 = SweepRunner(cb2, sweep)
    csv_path, prov_path = runner2.run(samples, targets, weights)
    cb2.close()

    with csv_path.open("r", encoding="utf-8") as fh:
        final_rows = list(csv.DictReader(fh))
    assert len(final_rows) == 8

    prov = json.loads(prov_path.read_text(encoding="utf-8"))
    assert prov["resumed_from_checkpoint"] is True
    assert prov["completed_samples"] == 8
    assert set(prov["per_class_accuracy"].keys()) == {"0", "1", "2", "3"}