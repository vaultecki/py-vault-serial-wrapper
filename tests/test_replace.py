import ast

import pytest
import serial
from fake_serial import FakeRepl, FakeSerial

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


    @pytest.mark.parametrize("level", [1, 2, 3])
    def test_string_literals_are_untouched(self, tmp_path, level):
        source = 'A = "#123"  # note\nB = """x\n\n# not a comment  \n"""\n\n# gone\n'
        uploader = Uploader(port="COM3", file_system_dir=str(tmp_path), smash_level=level)
        result = "".join(uploader._smash_lines(source.splitlines(keepends=True)))

        assert ast.dump(ast.parse(result)) == ast.dump(ast.parse(source))
        assert ("# gone" in result) == (level < 2)
        assert ("# note" in result) == (level < 3)

    def test_unparsable_file_is_copied_unchanged(self, tmp_path):
        uploader = Uploader(port="COM3", file_system_dir=str(tmp_path))
        src = tmp_path / "in.py"
        src.write_bytes(b"# comment\nx = (\n")

        uploader._smash_file(src, tmp_path / "out.py")

        assert (tmp_path / "out.py").read_bytes() == src.read_bytes()


class TestCreateDirectory:
    def test_command_is_safely_quoted_for_names_with_quotes(self, tmp_path):
        """A basename containing a quote must not break out of the generated
        command (previously built via raw f-string interpolation)."""
        uploader = Uploader(port="COM3", file_system_dir=str(tmp_path))
        sent = []
        uploader.send = sent.append

        uploader._create_directory("sub/o'brien")

        assert len(sent) == 2  # "sub", then "sub/o'brien"
        for cmd in sent:
            compile(cmd, "<generated>", "eval")  # must be a valid expression
        assert "o'brien" in sent[1]
        assert uploader.dirs_created == 2

    def test_top_level_directory(self, tmp_path):
        uploader = Uploader(port="COM3", file_system_dir=str(tmp_path))
        sent = []
        uploader.send = sent.append

        uploader._create_directory("lib")

        assert sent == ["'lib' in os.listdir('.') or os.mkdir('lib')"]

    def test_parents_are_created_once(self, tmp_path):
        uploader = Uploader(port="COM3", file_system_dir=str(tmp_path))
        sent = []
        uploader.send = sent.append

        uploader._create_directory("a/b/c")
        uploader._create_directory("a/b/d")

        assert sent == [
            "'a' in os.listdir('.') or os.mkdir('a')",
            "'b' in os.listdir('a') or os.mkdir('a/b')",
            "'c' in os.listdir('a/b') or os.mkdir('a/b/c')",
            "'d' in os.listdir('a/b') or os.mkdir('a/b/d')",
        ]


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
        fake = FakeRepl()
        uploader.connection = fake

        uploader.send("print('ü')")

        assert bytes(fake.written) == "print('ü')\r".encode()

    def test_send_without_connection_raises(self, tmp_path):
        uploader = Uploader(port="COM3", file_system_dir=str(tmp_path))
        with pytest.raises(SerialConnectionException):
            uploader.send("print(1)")

    def test_recv_joins_chunks_until_prompt(self, tmp_path):
        uploader = Uploader(port="COM3", file_system_dir=str(tmp_path))
        fake = FakeSerial()
        # the second chunk boundary splits a multi-byte character
        fake.read_queue.extend([b"hel", b"lo \xc3", b"\xbc\r\n>>> "])
        uploader.connection = fake

        assert uploader.recv() == "hello ü\n>>> "

    def test_device_traceback_raises(self, tmp_path):
        uploader = Uploader(port="COM3", file_system_dir=str(tmp_path))
        uploader.connection = FakeRepl()
        uploader.connection.errors["open"] = "OSError: 28"

        with pytest.raises(UploaderException, match="OSError: 28"):
            uploader.send("open('x', 'w')")

    def test_traceback_text_in_file_content_is_not_an_error(self, tmp_path):
        uploader = Uploader(port="COM3", file_system_dir=str(tmp_path))
        uploader.connection = FakeRepl()

        uploader.send(f"outfile.write({uploader.TRACEBACK.encode()!r})")

    def test_missing_prompt_raises(self, tmp_path):
        uploader = Uploader(port="COM3", file_system_dir=str(tmp_path))
        uploader.RECV_TIMEOUT = 0.05
        uploader.connection = FakeRepl()

        with pytest.raises(SerialConnectionException):
            uploader.send("if True: pass")


class TestDryRunUpload:
    def test_dry_run_does_not_touch_serial(self, tmp_path, monkeypatch):
        (tmp_path / "main.py").write_text("print('hi')\n")

        def fail_if_called(*args, **kwargs):
            raise AssertionError("serial.Serial should not be used in dry-run mode")

        monkeypatch.setattr(serial, "Serial", fail_if_called)

        uploader = Uploader(port="COM3", file_system_dir=str(tmp_path), dry_run=True)
        assert uploader.upload() is True
        assert uploader.files_uploaded == 0


class TestUpload:
    @pytest.fixture
    def repl(self, monkeypatch):
        repl = FakeRepl()

        def open_port(*args, **kwargs):
            repl.is_open = True
            return repl

        monkeypatch.setattr(serial, "Serial", open_port)
        return repl

    def test_uploads_nested_tree(self, tmp_path, repl):
        (tmp_path / "pkg" / "sub").mkdir(parents=True)
        (tmp_path / "pkg" / "sub" / "ü.bin").write_bytes(b"\x00" * 1500)

        uploader = Uploader(port="COM3", file_system_dir=str(tmp_path))

        assert uploader.upload() is True
        assert repl.commands == [
            "import os",
            "'pkg' in os.listdir('.') or os.mkdir('pkg')",
            "'sub' in os.listdir('pkg') or os.mkdir('pkg/sub')",
            "outfile=open('pkg/sub/\\xfc.bin',mode='wb')",
            f"outfile.write({bytes(1024)!r})",
            f"outfile.write({bytes(476)!r})",
            "outfile.close()",
        ]
        assert repl.is_open is False

    def test_device_error_fails_the_upload(self, tmp_path, repl):
        (tmp_path / "main.py").write_text("print(1)\n")
        repl.errors["outfile.write"] = "OSError: 28"

        uploader = Uploader(port="COM3", file_system_dir=str(tmp_path))

        assert uploader.upload() is False
        assert uploader.files_uploaded == 0
        assert repl.is_open is False

    def test_silent_device_fails_the_upload(self, tmp_path, monkeypatch):
        monkeypatch.setattr(serial, "Serial", FakeSerial)
        uploader = Uploader(port="COM3", file_system_dir=str(tmp_path))
        uploader.RECV_TIMEOUT = 0.05

        assert uploader.upload() is False

    def test_foreign_temp_files_survive(self, tmp_path, repl):
        source, temp = tmp_path / "src", tmp_path / "tmp"
        source.mkdir()
        temp.mkdir()
        (source / "main.py").write_text("print(1)\n")
        foreign = temp / "smash_foreign.txt"
        foreign.write_text("keep me")

        uploader = Uploader(port="COM3", file_system_dir=str(source), temp_dir=str(temp))

        assert uploader.upload() is True
        assert list(temp.iterdir()) == [foreign]
