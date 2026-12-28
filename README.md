# py-vault-serial-wrapper

Two small, independent Python modules for working with MicroPython devices over a serial connection:

- **`REPLace.py`** uploads a local directory tree to a device through its REPL. Command line tool and library.
- **`serial_connection_wrapper.py`** wraps `pyserial` in a class with a background receive thread and signal/slot callbacks.

These are hobby tools without any API stability guarantee.

## Installation

Requires Python 3.9 or newer. PySerial is installed automatically.

```bash
git clone https://github.com/vaultecki/py-vault-serial-wrapper.git
cd py-vault-serial-wrapper
pip install .
```

## Uploading files with `REPLace.py`

```bash
python REPLace.py /dev/ttyUSB0 -d path/to/project --dry-run   # preview only
python REPLace.py /dev/ttyUSB0 -d path/to/project             # upload
python REPLace.py COM3 -i main.py boot.py                     # only these files
python REPLace.py COM3 -e secrets.py __pycache__ .git         # skip these files and directories
```

After `pip install`, `python -m REPLace` works from any directory.

| Option | Meaning |
| --- | --- |
| `port` | Serial port, e.g. `COM3` or `/dev/ttyUSB0` |
| `-d`, `--directory DIR` | Local directory to upload (default: current directory) |
| `-e`, `--exclude NAME ...` | File or directory names to skip (default: `REPLace.py __pycache__ .git`) |
| `-i`, `--include NAME ...` | Upload only files with these names |
| `--no-smash` | Upload Python files unmodified |
| `--smash-level {1,2,3}` | How much to strip from Python files (default: 2) |
| `-n`, `--dry-run` | Show what would be uploaded without opening the port |
| `-v`, `--verbose` | Also log the communication with the device |

Good to know:

- `--exclude` **replaces** the default list. Repeat `__pycache__` and `.git` if you still want to skip them.
- Existing files on the device are overwritten. Files that no longer exist locally are not deleted.
- Empty directories are not created.
- The upload stops at the first error reported by the device, and the exit code is then 1. Files already sent stay on the device.
- The running program is interrupted with Ctrl-C. The device is not restarted after the upload.

### Smashing

To save space on the device, `.py` files are stripped before the upload. Your local files are never changed.

| Level | Removes |
| --- | --- |
| 1 | Blank lines |
| 2 | Blank lines and full-line comments |
| 3 | Blank lines and all comments |

Files are processed with Python's tokenizer, so string literals, including docstrings, stay intact. A file that cannot be tokenized is uploaded unchanged, with a warning. Because lines are removed, line numbers in tracebacks from the device can differ from your source; use `--no-smash` while debugging.

### Use as a library

```python
import logging

from REPLace import Uploader

logging.basicConfig(level=logging.INFO)  # show progress

uploader = Uploader(
    port="/dev/ttyUSB0",
    file_system_dir="path/to/project",
    excludes=["__pycache__", ".git"],  # nothing is excluded by default here
    smash_level=2,
)

if uploader.upload():
    print(f"{uploader.files_uploaded} files uploaded")
```

## Talking to a device with `SerialConnectionWrapper`

```python
import time

from serial_connection_wrapper import SerialConnectionWrapper

conn = SerialConnectionWrapper(port="/dev/ttyUSB0")
conn.recv_data.connect(lambda line: print(f"Received: {line}"))
conn.connected.connect(lambda: print("Connected"))
conn.disconnected.connect(lambda: print("Disconnected"))
conn.error.connect(lambda message: print(f"Error: {message}"))

if conn.connect():
    conn.send("print('Hello')\r")
    time.sleep(1)  # give the device time to answer
    conn.disconnect()
```

It also works as a context manager. `with` does not raise if the connection fails, so check `is_connected()`:

```python
with SerialConnectionWrapper(port="/dev/ttyUSB0") as conn:
    if conn.is_connected():
        conn.send("print('Hello')\r")
```

### Signals

| Signal | Argument | Emitted when |
| --- | --- | --- |
| `recv_data` | `line: str` | A non-blank line was received (surrounding whitespace is removed) |
| `connected` | none | The connection was established |
| `disconnected` | none | The connection was closed or lost |
| `error` | `message: str` | Connecting, sending or receiving failed |

`recv_data` callbacks run in the receive thread. Keep them short, and hand the data over to your main thread if you use a GUI toolkit.

A lost connection, such as an unplugged device, emits `error` and `disconnected`. There is no automatic reconnect; call `connect()` again.

### Constructor options

| Option | Default | Meaning |
| --- | --- | --- |
| `port` | `"COM3"` | Serial port |
| `baudrate` | `115200` | Baud rate |
| `timeout` | `0.1` | Read timeout in seconds |
| `auto_reset` | `False` | Send `machine.reset()` after connecting |
| `recv_buffer_size` | `1024` | Maximum number of bytes per read |
| `recv_timeout` | `1.0` | Emit an unterminated line, such as the `>>> ` prompt, after this many seconds without new data |

### Methods

- `connect()` opens the port and returns `True` on success.
- `disconnect()` stops the receive thread and closes the port.
- `send(data, timeout=0.1)` sends a string as UTF-8, waits `timeout` seconds and returns `True` on success. Add `\r` yourself to run a REPL command.
- `is_connected()` returns the connection state.
- `flush()` sends pending output and discards unread input.

## Finding the serial port

`python -m serial.tools.list_ports` lists the available ports on every platform.

| Platform | Typical names |
| --- | --- |
| Linux | `/dev/ttyUSB0`, `/dev/ttyACM0` |
| Windows | `COM3` (see Device Manager) |
| macOS | `/dev/tty.usbserial*`, `/dev/tty.usbmodem*` |

If you get "Permission denied" on Linux, add yourself to the group that owns the port, then log out and back in. The group is `dialout` on Debian, Ubuntu and Fedora, and `uucp` on Arch:

```bash
sudo usermod -aG dialout $USER
```

## Limitations

- Files are sent as Python commands typed into the REPL, not with a binary protocol. This is slow for large files; [`mpremote`](https://docs.micropython.org/en/latest/reference/mpremote.html) is faster.
- The uploader needs the standard `>>> ` prompt and always uses 115200 baud.
- Version 0.2.0 was tested on Linux against the MicroPython 1.29 Unix port over a pseudo-terminal, not on a physical board. Windows and macOS are untested.

## Development

```bash
pip install -e ".[dev]"
git config core.hooksPath .githooks   # run all checks before every commit

ruff check .
mypy .
pytest
```

The tests use a simulated serial port (`tests/fake_serial.py`), so no device is needed.

## License

Apache 2.0, see [LICENSE](LICENSE). Based on an upload script by Clayton Darwin (claytondarwin.com).
