"""Writable operator state is separate from runnable package bytes."""
import os
import sys
from pathlib import Path


def data_directory():
    base=Path(os.environ.get("LOCALAPPDATA",Path.home()/"AppData"/"Local")) if sys.platform=="win32" else Path(os.environ.get("XDG_DATA_HOME",Path.home()/".local"/"share"))
    folder=base/"CNCVision"
    folder.mkdir(parents=True,exist_ok=True)
    return folder
