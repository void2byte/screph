"""Windowed console ownership, without opening a native console during tests."""

import subprocess
import sys
from io import StringIO
from types import SimpleNamespace

import logging_config
import pytest


def test_console_disabled_keeps_file_logging_without_stdout_handler(tmp_path):
    log_file = tmp_path / "app.log"
    script = (
        "import logging, logging_config, sys\n"
        "logging_config.setup_logging(log_level=logging.INFO, "
        "log_file=sys.argv[1], show_console=False)\n"
        "assert not any(isinstance(h, logging.StreamHandler) "
        "and not isinstance(h, logging.FileHandler) "
        "for h in logging.getLogger().handlers)\n"
        "logging.error('console-disabled-file-log')\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script, str(log_file)],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert result.stderr == ""
    assert "console-disabled-file-log" in log_file.read_text(encoding="utf-8")


def test_console_and_file_disabled_never_recreate_stderr_handler():
    script = (
        "import logging, logging_config\n"
        "root = logging_config.setup_logging(log_level=logging.INFO, show_console=False)\n"
        "assert len(root.handlers) == 1 and isinstance(root.handlers[0], logging.NullHandler)\n"
        "logging.warning('hidden warning')\n"
        "logging.error('hidden error')\n"
        "assert len(root.handlers) == 1 and isinstance(root.handlers[0], logging.NullHandler)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert result.stderr == ""


def test_console_allocation_failure_keeps_previous_file_and_crash_handlers(tmp_path):
    log_file = tmp_path / "previous.log"
    script = (
        "import logging, logging_config, sys\n"
        "root = logging.getLogger()\n"
        "file_handler = logging.FileHandler(sys.argv[1], encoding='utf-8')\n"
        "crash_handler = logging.NullHandler()\n"
        "crash_handler._screph_preserve_on_setup = True\n"
        "root.addHandler(file_handler)\n"
        "root.addHandler(crash_handler)\n"
        "def fail(_enabled): raise OSError('allocation failed')\n"
        "logging_config._set_packaged_console_enabled = fail\n"
        "try: logging_config.setup_logging(log_level=logging.INFO, show_console=True)\n"
        "except OSError: pass\n"
        "else: raise AssertionError('console failure was swallowed')\n"
        "assert root.handlers == [file_handler, crash_handler]\n"
        "logging.error('file logging survived')\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script, str(log_file)],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert "file logging survived" in log_file.read_text(encoding="utf-8")


@pytest.mark.parametrize("existing_console", [False, True])
def test_packaged_console_owns_only_the_window_it_allocated(monkeypatch, existing_console):
    calls = []

    class Kernel32:
        allocated = False

        def GetConsoleWindow(self):
            return 42 if existing_console or self.allocated else 0

        def AllocConsole(self):
            calls.append("alloc")
            self.allocated = True
            return True

        def FreeConsole(self):
            calls.append("free")
            return True

    class User32:
        def GetSystemMenu(self, hwnd, _revert):
            assert hwnd == 42
            calls.append("menu")
            return 7

        def EnableMenuItem(self, menu, command, flags):
            assert (menu, command, flags) == (7, 0xF060, 0x0001)
            calls.append("disable-close")
            return 0

        def DrawMenuBar(self, hwnd):
            assert hwnd == 42
            calls.append("draw-menu")
            return True

    previous_stdout = StringIO()
    previous_stderr = StringIO()
    fake_sys = SimpleNamespace(
        platform="win32", frozen=True,
        stdout=previous_stdout, stderr=previous_stderr,
    )
    opened = []

    def fake_open(path, *_args, **_kwargs):
        assert path == "CONOUT$"
        stream = StringIO()
        opened.append(stream)
        return stream

    monkeypatch.setattr(logging_config, "sys", fake_sys)
    monkeypatch.setattr(logging_config, "is_packaged_runtime", lambda **_kwargs: True)
    monkeypatch.setattr(logging_config, "open", fake_open, raising=False)
    monkeypatch.setattr(logging_config, "_win_console_api", lambda: (Kernel32(), User32()))
    monkeypatch.setattr(logging_config, "_configure_windows_stdio_utf8", lambda: None)
    monkeypatch.setattr(logging_config, "_owned_console_streams", None)
    monkeypatch.setattr(logging_config, "_previous_console_streams", None)
    monkeypatch.setattr(logging_config, "_allocated_console", False)

    assert logging_config._set_packaged_console_enabled(True) is True
    print("console output", file=fake_sys.stdout)
    assert opened[0].getvalue() == "console output\n"
    assert logging_config._set_packaged_console_enabled(False) is False
    assert fake_sys.stdout is previous_stdout
    assert fake_sys.stderr is previous_stderr
    assert all(stream.closed for stream in opened)
    assert calls == (
        [] if existing_console
        else ["alloc", "menu", "disable-close", "draw-menu", "free"]
    )
