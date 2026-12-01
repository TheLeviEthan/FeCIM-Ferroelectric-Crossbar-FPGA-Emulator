"""
FeCIM Transport Module (sw/fecim/transport.py)
Provides LoopbackTransport for offline simulation and SerialTransport for physical UART hardware
across Windows COM* and Linux/WSL /dev/ttyUSB*.
"""

from typing import Optional
import serial

from .exceptions import INTER_BYTE_TIMEOUT_S


class LoopbackTransport:
    """Fake serial transport that echoes back predefined or computed responses."""

    def __init__(
        self,
        port: str = "loopback",
        baudrate: int = 115200,
        timeout: float = INTER_BYTE_TIMEOUT_S,
        open_port: bool = False,
    ) -> None:
        self.port = port
        self.baudrate = int(baudrate)
        self.timeout = float(timeout)
        self.is_open = bool(open_port)
        self.tx_buffer = bytearray()
        self.rx_buffer = bytearray()

    def open(self) -> None:
        self.is_open = True

    def close(self) -> None:
        self.is_open = False
        self.tx_buffer.clear()
        self.rx_buffer.clear()

    def write(self, data: bytes) -> int:
        if not self.is_open:
            raise RuntimeError("Transport connection is not open.")
        self.tx_buffer.extend(data)
        return len(data)

    def inject_rx_data(self, data: bytes) -> None:
        self.rx_buffer.extend(data)

    def read(self, size: int = 1) -> bytes:
        if not self.is_open:
            raise RuntimeError("Transport connection is not open.")
        chunk = bytes(self.rx_buffer[:size])
        del self.rx_buffer[:size]
        return chunk

    def flush(self) -> None:
        if not self.is_open:
            raise RuntimeError("Transport connection is not open.")
        self.tx_buffer.clear()
        self.rx_buffer.clear()

    def set_baudrate(self, baudrate: int) -> None:
        self.baudrate = int(baudrate)

    def reset_input_buffer(self) -> None:
        self.rx_buffer.clear()

    def __enter__(self) -> "LoopbackTransport":
        self.open()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()


class SerialTransport:
    """Physical UART serial transport wrapper using PySerial for COM* and /dev/ttyUSB*."""

    def __init__(
        self,
        port: str,
        baudrate: int = 115200,
        timeout: float = INTER_BYTE_TIMEOUT_S,
        open_port: bool = True,
    ) -> None:
        self.port = port
        self.timeout = float(timeout)
        self._baudrate = int(baudrate)
        self._serial: Optional[serial.Serial] = None
        if open_port:
            self.open()

    @property
    def is_open(self) -> bool:
        return self._serial is not None and bool(getattr(self._serial, "is_open", True))

    @property
    def baudrate(self) -> int:
        if self._serial is not None and getattr(self._serial, "baudrate", None) is not None:
            return int(self._serial.baudrate)
        return self._baudrate

    def open(self) -> None:
        """Opens the physical serial port."""
        if not self.is_open:
            self._serial = serial.Serial(
                port=self.port,
                baudrate=self._baudrate,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=self.timeout,
                write_timeout=self.timeout,
            )
            if hasattr(self._serial, "reset_input_buffer"):
                self._serial.reset_input_buffer()
            if hasattr(self._serial, "reset_output_buffer"):
                self._serial.reset_output_buffer()

    def close(self) -> None:
        """Closes the physical serial port."""
        if self._serial is not None:
            if getattr(self._serial, "is_open", True):
                self._serial.close()
            self._serial = None

    def write(self, data: bytes) -> int:
        if not self.is_open or self._serial is None:
            raise RuntimeError("Serial transport connection is not open.")
        written = self._serial.write(data)
        if hasattr(self._serial, "flush"):
            self._serial.flush()
        return int(written or 0)

    def read(self, size: int = 1) -> bytes:
        if not self.is_open or self._serial is None:
            raise RuntimeError("Serial transport connection is not open.")
        return bytes(self._serial.read(size))

    def flush(self) -> None:
        if self._serial is not None and getattr(self._serial, "is_open", True):
            if hasattr(self._serial, "flush"):
                self._serial.flush()
            if hasattr(self._serial, "reset_input_buffer"):
                self._serial.reset_input_buffer()
            if hasattr(self._serial, "reset_output_buffer"):
                self._serial.reset_output_buffer()

    def set_baudrate(self, baudrate: int) -> None:
        self._baudrate = int(baudrate)
        if self._serial is not None:
            self._serial.baudrate = self._baudrate

    def reset_input_buffer(self) -> None:
        if self._serial is not None and getattr(self._serial, "is_open", True):
            if hasattr(self._serial, "reset_input_buffer"):
                self._serial.reset_input_buffer()

    def __enter__(self) -> "SerialTransport":
        self.open()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()