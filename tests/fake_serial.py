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


class FakeRepl(FakeSerial):
    """Imitates the MicroPython friendly REPL: echo, output, prompt.

    Like the real one, it answers a single-line compound statement with a
    "..." prompt instead of executing it.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.commands: list = []
        self.errors: dict = {}  # command prefix -> exception line to report

    def write(self, data: bytes) -> int:
        if data == b"\x03\x03":
            self.read_queue.append(b"\r\n>>> \r\n>>> ")
            return super().write(data)

        command = data.decode().rstrip("\r")
        self.commands.append(command)
        response = command + "\r\n"
        for prefix, error in self.errors.items():
            if command.startswith(prefix):
                response += (
                    "Traceback (most recent call last):\r\n"
                    f'  File "<stdin>", line 1, in <module>\r\n{error}\r\n'
                )
        response += "... " if command.startswith(("if ", "for ")) else ">>> "
        self.read_queue.append(response.encode())
        return super().write(data)
