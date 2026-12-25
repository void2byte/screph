"""The standalone libraries import as a copy on this system, without Qt and without another system's modules."""
from pathlib import Path
import shutil
import subprocess
import sys

PACKAGES = ("screph_process", "screph_capture", "screph_input")
PROBE = '''
import importlib, pkgutil, sys
sys.path.insert(0, sys.argv[1])
for package in sys.argv[2:]:
    for module in pkgutil.walk_packages(importlib.import_module(package).__path__, package + "."):
        importlib.import_module(module.name)
foreign = {"win32": ("fcntl", "termios"), "linux": ("win32api", "win32gui", "pywintypes", "winsound")}[sys.platform]
loaded = [name for name in sys.modules if name.partition(".")[0] in (*foreign, "PySide6", "mss", "dxcam", "hid")]
assert not loaded, loaded
'''


def test_every_module_imports_without_qt_or_foreign_platform_modules(tmp_path):
    root = Path(__file__).resolve().parents[1]
    for package in PACKAGES:
        shutil.copytree(root / package, tmp_path / package,
                        ignore=shutil.ignore_patterns("__pycache__", "arduino", "native_driver"))
    subprocess.run([sys.executable, "-I", "-c", PROBE, str(tmp_path), *PACKAGES], check=True, timeout=120)
