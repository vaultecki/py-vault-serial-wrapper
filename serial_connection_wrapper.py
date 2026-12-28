import codecs
import logging
import sys
import threading
import time
from typing import Any, Callable, Optional

import serial

# Configure logging
logger = logging.getLogger(__name__)


class PySignal:
    """Simple signal/slot mechanism for event handling"""

    def __init__(self) -> None:
        self.slots: list[Callable[..., Any]] = []

    def connect(self, callback: Callable[..., Any]) -> None:
        """Connect callback to signal"""
        if callback not in self.slots:
            self.slots.append(callback)

    def disconnect(self, callback: Callable[..., Any]) -> None:
        """Disconnect callback from signal"""
        if callback in self.slots:
            self.slots.remove(callback)

    def emit(self, *args: Any, **kwargs: Any) -> None:
        """Emit signal to all connected slots"""
        for callback in list(self.slots):
            try:
                callback(*args, **kwargs)
            except Exception as e:
                logger.error(f"Error in signal handler: {e}")


class SerialConnectionException(Exception):
    """Serial connection specific errors"""
    pass


class SerialConnectionWrapper:
    """Robust serial connection handler for MicroPython devices.

    Features:
    - Thread-safe serial communication
    - Non-blocking receive with signal/slot callbacks
    - Detects lost connections (e.g. unplugged device)
    - Proper cleanup and resource management
    """

    def __init__(
            self,
            port: str = "COM3",
            baudrate: int = 115200,
            timeout: float = 0.1,
            auto_reset: bool = False,
            recv_buffer_size: int = 1024,
            recv_timeout: float = 1.0
    ):
        """Initialize serial connection wrapper.

        Args:
            port: Serial port (e.g., 'COM3', '/dev/ttyUSB0')
            baudrate: Baud rate for connection
            timeout: Serial read timeout in seconds
            auto_reset: Automatically reset device on connection
            recv_buffer_size: Size of receive buffer chunks
            recv_timeout: Emit an unterminated line (e.g. a prompt) after this many
                seconds without new data
        """
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self.auto_reset = auto_reset
        self.recv_buffer_size = recv_buffer_size
        self.recv_timeout = recv_timeout

        self.connection: Optional[serial.Serial] = None
        self.recv_thread: Optional[threading.Thread] = None
        self.stop_signal = False
        self.recv_lock = threading.Lock()
        self.send_lock = threading.Lock()
        self.state_lock = threading.Lock()
        self.connected_flag = False

        # Signals (per-instance, so callbacks aren't shared across wrappers)
        self.recv_data = PySignal()
        self.connected = PySignal()
        self.disconnected = PySignal()
        self.error = PySignal()

        logger.info(f"SerialConnectionWrapper initialized: {port} @ {baudrate} baud")

    def connect(self) -> bool:
        """Establish serial connection.

        Returns:
            True if successful (or already connected), False otherwise
        """
        if self.is_connected():
            logger.warning("Already connected")
            return True

        try:
            logger.info(f"Connecting to {self.port}...")

            self.connection = serial.Serial(
                port=self.port,
                baudrate=self.baudrate,
                timeout=self.timeout,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                bytesize=serial.EIGHTBITS
            )

            time.sleep(0.5)  # Wait for device to be ready

            # Clear any pending data
            self.connection.reset_input_buffer()
            self.connection.reset_output_buffer()

            # Start receive thread
            self.stop_signal = False
            self.recv_thread = threading.Thread(
                target=self._recv_worker,
                daemon=True,
                name="SerialRecvThread"
            )
            self.connected_flag = True
            self.recv_thread.start()

            logger.info("Connected successfully")
            self.connected.emit()

            # Optional: reset device
            if self.auto_reset:
                logger.info("Auto-resetting device...")
                self.send("import machine\r", timeout=0.5)
                self.send("machine.reset()\r", timeout=2)
                time.sleep(1)

            return True

        except serial.SerialException as e:
            logger.error(f"Connection failed: {e}")
            self._close_connection()
            self.error.emit(f"Connection error: {e}")
            return False
        except Exception as e:
            logger.error(f"Unexpected error during connection: {e}")
            self._close_connection()
            self.error.emit(f"Unexpected error: {e}")
            return False

    def _close_connection(self) -> bool:
        """Close the port and clear the connected state.

        Returns:
            True if this call ended an established connection
        """
        with self.state_lock:
            was_connected = self.connected_flag
            self.connected_flag = False
        self.stop_signal = True
        if self.connection:
            try:
                self.connection.close()
            except Exception as e:
                logger.warning(f"Error closing port: {e}")
        return was_connected

    def disconnect(self) -> None:
        """Close serial connection and cleanup resources."""
        try:
            logger.info("Disconnecting...")

            # Signal receive thread to stop
            self.stop_signal = True

            # Wait for receive thread to finish (unless a slot running in it called us)
            if (
                    self.recv_thread
                    and self.recv_thread is not threading.current_thread()
                    and self.recv_thread.is_alive()
            ):
                self.recv_thread.join(timeout=2)

            if self._close_connection():
                logger.info("Disconnected")
                self.disconnected.emit()

        except Exception as e:
            logger.error(f"Error during disconnect: {e}")

    def send(self, data: str, timeout: float = 0.1) -> bool:
        """Send data to device via serial connection.

        Args:
            data: String to send to device
            timeout: Time to wait after sending

        Returns:
            True if successful, False otherwise
        """
        if not self.connected_flag or not self.connection:
            logger.error("Not connected - cannot send")
            return False

        try:
            with self.send_lock:
                data_bytes = data.encode('utf-8')
                self.connection.write(data_bytes)
                self.connection.flush()

                logger.debug(f"Sent: {repr(data[:50])}")

            # Optional wait after sending
            if timeout > 0:
                time.sleep(timeout)

            return True

        except serial.SerialException as e:
            logger.error(f"Serial error while sending: {e}")
            self.error.emit(f"Send error: {e}")
            return False
        except Exception as e:
            logger.error(f"Unexpected error while sending: {e}")
            self.error.emit(f"Unexpected send error: {e}")
            return False

    def _recv_worker(self) -> None:
        """Worker thread for receiving data from device.

        Runs in background thread and emits signals when data received.
        """
        logger.info("Receive thread started")
        decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        pending = ''  # start of a line whose end has not arrived yet
        last_data = time.monotonic()

        try:
            while not self.stop_signal:
                with self.recv_lock:
                    if not self.connection or not self.connection.is_open:
                        break
                    data = self.connection.read(self.recv_buffer_size)

                if data:
                    last_data = time.monotonic()
                    *lines, pending = (pending + decoder.decode(data)).split('\n')
                    for line in lines:
                        self._emit_line(line)
                elif pending and time.monotonic() - last_data >= self.recv_timeout:
                    self._emit_line(pending)
                    pending = ''

                time.sleep(0.01)  # Small delay to prevent CPU spinning

        except Exception as e:
            # Closing the port while read() is running also ends up here
            if not self.stop_signal:
                logger.error(f"Connection lost: {e}")
                was_connected = self._close_connection()
                self.error.emit(f"Receive error: {e}")
                if was_connected:
                    self.disconnected.emit()

        finally:
            self._emit_line(pending)
            logger.info("Receive thread stopped")

    def _emit_line(self, line: str) -> None:
        """Emit recv_data for a line, ignoring blank ones."""
        line = line.strip()
        if line:
            logger.debug(f"Received: {line!r}")
            self.recv_data.emit(line)

    def is_connected(self) -> bool:
        """Check if connected to device.

        Returns:
            True if connected, False otherwise
        """
        return (
                self.connected_flag and
                self.connection is not None and
                self.connection.is_open
        )

    def flush(self) -> None:
        """Flush send and receive buffers."""
        try:
            with self.send_lock:
                if self.connection:
                    self.connection.flush()
                    self.connection.reset_input_buffer()
            logger.debug("Buffers flushed")
        except Exception as e:
            logger.warning(f"Error flushing buffers: {e}")

    def __enter__(self) -> "SerialConnectionWrapper":
        """Context manager entry."""
        self.connect()
        return self

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        """Context manager exit."""
        self.disconnect()

    def __del__(self) -> None:
        """Destructor - ensure cleanup."""
        if self.is_connected():
            self.disconnect()


# Example usage
if __name__ == "__main__":
    # Configure logging
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )


    def on_data(line: str) -> None:
        """Handle received data"""
        print(f">>> {line}")


    def on_connected() -> None:
        """Handle connection"""
        print("✓ Connected")


    def on_error(msg: str) -> None:
        """Handle errors"""
        print(f"✗ Error: {msg}")


    # Connect using context manager (recommended)
    try:
        # Connect slots first, so that they see the connection being established
        wrapper = SerialConnectionWrapper(port=sys.argv[1] if len(sys.argv) > 1 else "COM3")
        wrapper.recv_data.connect(on_data)
        wrapper.connected.connect(on_connected)
        wrapper.error.connect(on_error)

        with wrapper as conn:
            # Send commands
            conn.send("print('Hello from MicroPython')\r")
            time.sleep(0.5)

            # Interactive loop
            try:
                while conn.is_connected():
                    user_input = input(">>> ")
                    if user_input.lower() == 'exit':
                        break
                    conn.send(user_input + '\r', timeout=0.1)
                    time.sleep(0.2)
            except KeyboardInterrupt:
                print("\nExiting...")

    except Exception as e:
        print(f"Fatal error: {e}")
