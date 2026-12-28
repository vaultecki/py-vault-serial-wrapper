import argparse
import logging
import os
import shutil
import sys
import tempfile
import time
import tokenize
from pathlib import Path, PurePosixPath
from typing import Optional

import serial

logger = logging.getLogger(__name__)


class UploaderException(Exception):
    """Base exception for uploader errors"""
    pass


class SerialConnectionException(UploaderException):
    """Serial connection specific errors"""
    pass


class Uploader:
    """Upload files to MicroPython device via REPL"""

    # Configuration constants
    BAUDRATE = 115200
    TIMEOUT = 0.1
    FILEBLOCKSIZE = 1024
    COMMAND_WAIT = 0.05  # seconds between commands
    RECV_TIMEOUT = 5  # seconds to wait for the REPL prompt
    PROMPT = '>>> '
    TRACEBACK = 'Traceback (most recent call last):'

    def __init__(
            self,
            port: str,
            file_system_dir: Optional[str] = None,
            excludes: Optional[list[str]] = None,
            includes: Optional[list[str]] = None,
            smash: bool = True,
            smash_level: int = 2,
            temp_dir: Optional[str] = None,
            dry_run: bool = False,
            verbose: bool = False
    ):
        """Initialize uploader with configuration.

        Args:
            port: Serial port (e.g., 'COM3', '/dev/ttyUSB0')
            file_system_dir: Local directory to upload (None = cwd)
            excludes: Basenames to exclude from upload
            includes: If set, only these basenames are uploaded
            smash: Remove comments and blank lines from files
            smash_level: 1=blank lines, 2=full comments, 3=inline comments
            temp_dir: Parent directory for temporary files (None = system default)
            dry_run: Don't actually upload, just show what would happen
            verbose: Print debug information
        """
        self.port = port
        self.connection: Optional[serial.Serial] = None
        self.dry_run = dry_run
        self.verbose = verbose

        if verbose:
            logger.setLevel(logging.DEBUG)

        # File system setup
        self.file_system_dir = Path(file_system_dir) if file_system_dir else Path.cwd()
        if not self.file_system_dir.is_dir():
            raise UploaderException(f"Directory not found: {self.file_system_dir}")

        # Temporary directory
        self.temp_dir = Path(temp_dir or tempfile.gettempdir())
        self.temp_dir.mkdir(parents=True, exist_ok=True)

        # Exclusions and inclusions
        self.excludes: set[str] = self._process_list(excludes)
        self.includes: set[str] = self._process_list(includes)

        # Smashing configuration
        self.smash = smash
        self.smash_level = smash_level

        # Statistics
        self.files_uploaded = 0
        self.dirs_created = 0
        self.bytes_sent = 0

        self._created_dirs: set[str] = set()

    def _process_list(self, items: Optional[list[str]]) -> set[str]:
        """Convert list to set of basenames."""
        if not items:
            return set()
        if isinstance(items, str):
            items = items.split()
        return {Path(x).name for x in items}

    def _connect(self) -> None:
        """Establish serial connection."""
        if self.dry_run:
            logger.info("DRY RUN: Skipping serial connection")
            return

        logger.info(f"Connecting to {self.port} at {self.BAUDRATE} baud...")
        try:
            self.connection = serial.Serial(
                port=self.port,
                baudrate=self.BAUDRATE,
                timeout=self.TIMEOUT,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                bytesize=serial.EIGHTBITS
            )
            self.connection.flush()

            self._wait_for_repl()
            logger.info("Connected successfully")
        except serial.SerialException as e:
            raise SerialConnectionException(f"Connection failed: {e}") from e

    def _wait_for_repl(self) -> None:
        """Interrupt whatever is running until the REPL prompt shows up.

        Opening the port resets many boards, so Ctrl-C is repeated in case the
        first one arrives while the device is still booting.
        """
        assert self.connection is not None
        deadline = time.monotonic() + self.RECV_TIMEOUT
        while time.monotonic() < deadline:
            self.connection.write(b'\x03\x03')  # Ctrl-C
            if self.recv(timeout=1).endswith(self.PROMPT):
                return
        raise SerialConnectionException(
            f"No MicroPython REPL prompt on {self.port}"
        )

    def _disconnect(self) -> None:
        """Close serial connection."""
        if not self.connection:
            return
        try:
            self.connection.write(b'\x03\x03')  # Ctrl-C
            self.recv(timeout=1)
        except Exception as e:
            logger.warning(f"Error during disconnect: {e}")
        finally:
            self.connection.close()
            self.connection = None
            logger.info("Disconnected")

    def send(self, line: str = '') -> None:
        """Run a single-line command on the device and wait for it to finish.

        Compound statements (``if``, ``for``, ...) are not supported: the REPL
        would wait for further lines instead of executing them.

        Args:
            line: Python command to execute on device

        Raises:
            SerialConnectionException: Not connected, or the device stopped responding
            UploaderException: The command raised an exception on the device
        """
        if self.dry_run:
            logger.debug(f"DRY RUN: Would send: {line}")
            return

        if not self.connection:
            raise SerialConnectionException("Not connected")

        try:
            cmd = (line + '\r').encode('utf-8')
            self.connection.write(cmd)
            self.bytes_sent += len(cmd)
            time.sleep(self.COMMAND_WAIT)
            response = self.recv()
        except serial.SerialException as e:
            raise SerialConnectionException(f"Send failed: {e}") from e

        # The echoed command never starts a line with this text (it follows the
        # prompt), so uploading a file that contains it is not a false positive.
        lines = response.split('\n')
        if self.TRACEBACK in lines:
            details = [x for x in lines[lines.index(self.TRACEBACK) + 1:]
                       if x.strip() and not x.startswith(self.PROMPT.strip())]
            raise UploaderException(
                f"Device error: {details[-1] if details else 'unknown'}"
            )
        if not response.endswith(self.PROMPT):
            raise SerialConnectionException(
                "Device did not return to the REPL prompt"
            )

    def recv(self, timeout: Optional[float] = None) -> str:
        """Read device output until the REPL prompt appears and the line is quiet.

        Args:
            timeout: Maximum time to wait in seconds (None = RECV_TIMEOUT)

        Returns:
            Everything received, without carriage returns
        """
        if not self.connection:
            return ''

        raw = b''
        prompt = self.PROMPT.encode()
        deadline = time.monotonic() + (self.RECV_TIMEOUT if timeout is None else timeout)
        while time.monotonic() < deadline:
            data = self.connection.read(1024)
            raw += data
            if not data and raw.endswith(prompt):
                break

        text = raw.decode('utf-8', errors='replace').replace('\r', '')
        for line in text.split('\n'):
            if line.strip():
                logger.debug(f"<< {line}")
        return text

    def _smash_file(self, input_path: Path, output_path: Path) -> None:
        """Remove comments and blank lines from file.

        Args:
            input_path: Source file path
            output_path: Destination file path
        """
        try:
            with tokenize.open(input_path) as infile:
                lines = infile.readlines()
            smashed = self._smash_lines(lines)
        except (SyntaxError, UnicodeDecodeError, tokenize.TokenError) as e:
            logger.warning(f"Cannot parse {input_path}, uploading it unchanged: {e}")
            shutil.copyfile(input_path, output_path)
            return
        except OSError as e:
            raise UploaderException(f"Cannot smash file {input_path}: {e}") from e

        output_path.write_bytes(''.join(smashed).encode('utf-8'))
        logger.debug(f"Smashed: {input_path.name}")

    def _smash_lines(self, lines: list[str]) -> list[str]:
        """Apply the smash level to source lines, leaving string literals alone."""
        result: list[Optional[str]] = list(lines)
        for token in tokenize.generate_tokens(iter(lines).__next__):
            row, col = token.start
            if token.type == tokenize.NL and not lines[row - 1].strip():
                if self.smash_level >= 1:
                    result[row - 1] = None
            elif token.type == tokenize.COMMENT:
                code = lines[row - 1][:col].rstrip()
                if not code and self.smash_level >= 2:
                    result[row - 1] = None
                elif code and self.smash_level >= 3:
                    result[row - 1] = code + '\n'
        return [line for line in result if line is not None]

    def _prepare_file(self, file_path: Path, work_dir: Path) -> Path:
        """Prepare file for upload (smash if needed).

        Args:
            file_path: Source file path
            work_dir: Directory for the smashed copy

        Returns:
            Path to file ready for upload
        """
        if not self.smash or file_path.suffix.lower() != '.py':
            return file_path

        smashed_file = work_dir / file_path.name
        self._smash_file(file_path, smashed_file)
        return smashed_file

    def _upload_file(self, local_path: Path, remote_path: str) -> None:
        """Upload single file to device.

        Args:
            local_path: Local file path
            remote_path: Remote path on device (e.g., 'main.py')
        """
        logger.info(f"Uploading: {remote_path}")

        if self.dry_run:
            logger.info(f"DRY RUN: Would upload {local_path} to {remote_path}")
            return

        try:
            with tempfile.TemporaryDirectory(prefix='replace_', dir=self.temp_dir) as work_dir:
                content = self._prepare_file(local_path, Path(work_dir)).read_bytes()

            # ascii() because the REPL of older firmware drops non-ASCII input
            self.send(f"outfile=open({remote_path!a},mode='wb')")
            for start in range(0, len(content), self.FILEBLOCKSIZE):
                chunk = content[start:start + self.FILEBLOCKSIZE]
                self.send(f"outfile.write({chunk!r})")
            self.send("outfile.close()")

            self.files_uploaded += 1
            logger.info(f"✓ {remote_path} ({len(content)} bytes)")

        except Exception as e:
            logger.error(f"Failed to upload {remote_path}: {e}")
            raise

    def _create_directory(self, dir_path: str) -> None:
        """Create directory on device, including missing parents.

        Args:
            dir_path: Directory path on device, relative to its working directory
        """
        path = PurePosixPath(dir_path)
        for directory in [*reversed(path.parents), path]:
            remote_dir = str(directory)
            if remote_dir == '.' or remote_dir in self._created_dirs:
                continue
            self._created_dirs.add(remote_dir)

            if self.dry_run:
                logger.info(f"DRY RUN: Would create directory {remote_dir}")
                continue

            # An expression, not an "if" statement: the REPL would answer that
            # with a "..." prompt and swallow all following commands.
            logger.debug(f"Creating: {remote_dir}")
            self.send(
                f"{directory.name!a} in os.listdir({str(directory.parent)!a}) "
                f"or os.mkdir({remote_dir!a})"
            )
            self.dirs_created += 1

    def upload(self) -> bool:
        """Main upload process.

        Returns:
            True if successful, False otherwise
        """
        self._created_dirs.clear()
        try:
            logger.info("=" * 60)
            logger.info("MicroPython File Uploader")
            logger.info("=" * 60)
            logger.info(f"Local root: {self.file_system_dir}")
            logger.info(f"Temp dir: {self.temp_dir}")
            logger.info(f"Excludes: {self.excludes}")
            logger.info(f"Includes: {self.includes}")
            logger.info(f"Smash level: {self.smash_level}")
            logger.info(f"Dry run: {self.dry_run}")
            logger.info("=" * 60)

            # Connect to device
            if not self.dry_run:
                self._connect()
                self.send("import os")

            # Walk file system
            for root, dirs, files in os.walk(self.file_system_dir):
                # Filter directories
                dirs[:] = [
                    d for d in dirs
                    if d not in self.excludes
                ]
                dirs.sort()

                # Filter files
                filtered_files = [
                    f for f in files
                    if f not in self.excludes and
                       (not self.includes or f in self.includes)
                ]
                filtered_files.sort()

                # Create directory once per walked directory (only if it holds files)
                if filtered_files:
                    root_path = Path(root)
                    rel_path = root_path.relative_to(self.file_system_dir)
                    remote_dir = rel_path.as_posix()
                    if remote_dir != '.':
                        self._create_directory(remote_dir)

                # Upload files
                for f in filtered_files:
                    local_file = Path(root) / f
                    rel_path = local_file.relative_to(self.file_system_dir)
                    remote_file = rel_path.as_posix()
                    self._upload_file(local_file, remote_file)

            logger.info("=" * 60)
            logger.info("Upload complete!")
            logger.info(f"Files: {self.files_uploaded}, Directories: {self.dirs_created}")
            logger.info(f"Bytes sent: {self.bytes_sent}")
            logger.info("=" * 60)

            return True

        except Exception as e:
            logger.error(f"Upload failed: {e}")
            return False

        finally:
            self._disconnect()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - %(message)s'
    )

    parser = argparse.ArgumentParser(
        description='Upload files to MicroPython device'
    )
    parser.add_argument(
        'port',
        help='Serial port (e.g., COM3, /dev/ttyUSB0)'
    )
    parser.add_argument(
        '-d', '--directory',
        help='Local directory to upload (default: current directory)'
    )
    parser.add_argument(
        '-e', '--exclude',
        nargs='+',
        default=['REPLace.py', '__pycache__', '.git'],
        help='Basenames to exclude; replaces the default list (default: %(default)s)'
    )
    parser.add_argument(
        '-i', '--include',
        nargs='+',
        default=[],
        help='Only upload these basenames (if set)'
    )
    parser.add_argument(
        '--no-smash',
        action='store_true',
        help='Do not remove comments/blank lines'
    )
    parser.add_argument(
        '--smash-level',
        type=int,
        choices=[1, 2, 3],
        default=2,
        help='Smash level (1=blank, 2=comments, 3=inline)'
    )
    parser.add_argument(
        '-n', '--dry-run',
        action='store_true',
        help='Show what would be uploaded without uploading'
    )
    parser.add_argument(
        '-v', '--verbose',
        action='store_true',
        help='Verbose output'
    )

    args = parser.parse_args()

    try:
        uploader = Uploader(
            port=args.port,
            file_system_dir=args.directory,
            excludes=args.exclude,
            includes=args.include,
            smash=not args.no_smash,
            smash_level=args.smash_level,
            dry_run=args.dry_run,
            verbose=args.verbose
        )
        success = uploader.upload()
        sys.exit(0 if success else 1)

    except Exception as e:
        logger.error(f"Fatal error: {e}")
        sys.exit(1)


if __name__ == '__main__':
    main()
