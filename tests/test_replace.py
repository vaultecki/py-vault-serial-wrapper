import pytest
import serial
from fake_serial import FakeSerial

from REPLace import SerialConnectionException, Uploader, UploaderException


class TestProcessList:
    def test_none_returns_empty_set(self, tmp_path):
        uploader = Uploader(port="COM3", file_system_dir=str(tmp_path))
        assert uploader._process_list(None) == set()

    def test_list_returns_basenames(self, tmp_path):
        uploader = Uploader(port="COM3", file_system_dir=str(tmp_path))
        result = uploader._process_list(["a/b/main.py", "boot.py"])
        assert result == {"main.py", "boot.py"}

    def test_space_separated_string_is_split(self, tmp_path):
        uploader = Uploader(port="COM3", file_system_dir=str(tmp_path))
        result = uploader._process_list("main.py boot.py")
        assert result == {"main.py", "boot.py"}


class TestInit:
    def test_missing_directory_raises(self, tmp_path):
        missing = tmp_path / "does-not-exist"
        with pytest.raises(UploaderException):
            Uploader(port="COM3", file_system_dir=str(missing))


class TestSmashFile:
    SOURCE = (
        "def hello():\n"
        "\n"
        "    # a full-line comment\n"
        "    print('world')  # inline comment\n"
    )

    def _smash(self, tmp_path, level):
        uploader = Uploader(port="COM3", file_system_dir=str(tmp_path), smash_level=level)
        src = tmp_path / "in.py"
        src.write_text(self.SOURCE, encoding="utf-8")
        dst = tmp_path / "out.py"
        uploader._smash_file(src, dst)
        return dst.read_text(encoding="utf-8")

    def test_level_1_removes_blank_lines_only(self, tmp_path):
        result = self._smash(tmp_path, level=1)
        assert "\n\n" not in result
        assert "# a full-line comment" in result
        assert "# inline comment" in result

    def test_level_2_also_removes_full_line_comments(self, tmp_path):
        result = self._smash(tmp_path, level=2)
        assert "# a full-line comment" not in result
        assert "# inline comment" in result

    def test_level_3_also_removes_inline_comments(self, tmp_path):
        result = self._smash(tmp_path, level=3)
        assert "#" not in result
        assert "print('world')" in result


class TestCreateDirectory:
    def test_command_is_safely_quoted_for_names_with_quotes(self, tmp_path):
        """A basename containing a quote must not break out of the generated
        command (previously built via raw f-string interpolation)."""
        uploader = Uploader(port="COM3", file_system_dir=str(tmp_path))
        sent = []
        uploader.send = sent.append

        uploader._create_directory("sub/o'brien")

        assert len(sent) == 1
        cmd = sent[0]
        compile(cmd, "<generated>", "exec")  # must be syntactically valid Python
        assert "o'brien" in cmd
        assert uploader.dirs_created == 1

    def test_top_level_directory(self, tmp_path):
        uploader = Uploader(port="COM3", file_system_dir=str(tmp_path))
        sent = []
        uploader.send = sent.append

        uploader._create_directory("lib")

        assert sent == ["if 'lib' not in os.listdir('.'): os.mkdir('./lib')"]


class TestUploadDirectoryCreation:
    def test_directory_created_once_per_directory_not_per_file(self, tmp_path):
        sub = tmp_path / "sub"
        sub.mkdir()
        (sub / "a.py").write_text("print(1)\n")
        (sub / "b.py").write_text("print(2)\n")
        (sub / "c.py").write_text("print(3)\n")
        (tmp_path / "top.py").write_text("print(0)\n")

        uploader = Uploader(port="COM3", file_system_dir=str(tmp_path), dry_run=True)
        calls = []
        uploader._create_directory = calls.append

        assert uploader.upload() is True
        assert calls == ["sub"]


class TestSendReceive:
    def test_send_encodes_command_as_utf8_and_appends_cr(self, tmp_path, monkeypatch):
        uploader = Uploader(port="COM3", file_system_dir=str(tmp_path))
        fake = FakeSerial()
        uploader.connection = fake

        uploader.send("print('ü')")

        assert bytes(fake.written) == "print('ü')\r".encode()

    def test_send_without_connection_raises(self, tmp_path):
        uploader = Uploader(port="COM3", file_system_dir=str(tmp_path))
        with pytest.raises(SerialConnectionException):
            uploader.send("print(1)")

    def test_recv_appends_decoded_data_to_buffer(self, tmp_path):
        uploader = Uploader(port="COM3", file_system_dir=str(tmp_path))
        fake = FakeSerial()
        fake.read_queue.append(b"hello\n")
        uploader.connection = fake

        uploader.recv()

        assert uploader.rbuffer == ""  # complete line was consumed and logged


class TestDryRunUpload:
    def test_dry_run_does_not_touch_serial(self, tmp_path, monkeypatch):
        (tmp_path / "main.py").write_text("print('hi')\n")

        def fail_if_called(*args, **kwargs):
            raise AssertionError("serial.Serial should not be used in dry-run mode")

        monkeypatch.setattr(serial, "Serial", fail_if_called)

        uploader = Uploader(port="COM3", file_system_dir=str(tmp_path), dry_run=True)
        assert uploader.upload() is True
        assert uploader.files_uploaded == 0
