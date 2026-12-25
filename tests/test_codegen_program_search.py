"""Program names in a Screph Code process whose working directory is the opened folder."""

import os
import shutil
import sys

import pytest

from ide_interaction.codegen import gui_entry
from ide_interaction.codegen.program_search import user_environment_names

VARIABLE = "NoDefaultCurrentDirectoryInExePath"
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Only Windows searches the working directory")


def _inherited_by_terminal():
    return VARIABLE.upper() in {name.upper() for name in user_environment_names()}


def test_code_process_does_not_start_programs_of_the_opened_folder(monkeypatch, tmp_path):
    (tmp_path / "screph-planted.exe").write_bytes(b"")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(VARIABLE, "restored after the test")
    monkeypatch.delenv(VARIABLE)
    monkeypatch.setattr(gui_entry, "launch_codegen_gui", lambda: 0)
    assert shutil.which("screph-planted")

    assert gui_entry.main() == 0

    assert shutil.which("screph-planted") is None
    # The user's own terminal keeps the usual rules of the system.
    assert not _inherited_by_terminal()


def test_the_choice_of_the_user_is_kept(monkeypatch):
    monkeypatch.setenv(VARIABLE, "1")
    monkeypatch.setattr(gui_entry, "launch_codegen_gui", lambda: 0)

    assert gui_entry.main() == 0

    assert os.environ[VARIABLE] == "1"
    assert _inherited_by_terminal()
