"""Minimal stand-in for serial.Serial, used across the test suite."""
from collections import deque


class FakeSerial:
    def __init__(
        self,
        port=None,
        baudrate=9600,
        timeout=None,
        parity=None,
        stopbits=None,
        bytesize=None,
    ):
        self.port = port
        self.baudrate = baudrate
        self.is_open = True
        self.written = bytearray()
        self.read_queue: deque = deque()

    def reset_input_buffer(self) -> None:
        pass

    def reset_output_buffer(self) -> None:
        pass

    def write(self, data: bytes) -> int:
        self.written.extend(data)
        return len(data)

    def flush(self) -> None:
        pass

    def read(self, size: int = 1) -> bytes:
        if self.read_queue:
            return self.read_queue.popleft()
        return b""

    def close(self) -> None:
        self.is_open = False
