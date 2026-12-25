"""Put the recording modules on another Windows machine, in a folder of their own."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
import io
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

# Everything a recorder imports. Qt, settings, projects and recognition stay at home.
PACKAGES = ("screph_action_recording", "screph_capture", "screph_process")


@dataclass(frozen=True)
class Bundle:
    version: str
    archive: bytes


@lru_cache(maxsize=1)
def bundle() -> Bundle:
    """The modules of this installation. The version is the hash of their text."""
    root = Path(__file__).resolve().parents[1]
    if not all((root / package / "__init__.py").is_file() for package in PACKAGES):
        raise RuntimeError("This installation has no source files of the recorder to put on another machine")
    digest, output = sha256(), io.BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for package in PACKAGES:
            for path in sorted((root / package).glob("*.py")):
                name = f"{package}/{path.name}"
                data = path.read_bytes().replace(b"\r\n", b"\n")
                digest.update(name.encode() + b"\0" + data + b"\0")
                archive.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
    return Bundle(digest.hexdigest()[:16], output.getvalue())


def install_script(package: Bundle) -> bytes:
    """A program for the remote Python, read from its standard input."""
    return (_INSTALL.replace("@VERSION@", package.version)
            .replace("@ARCHIVE@", base64.b64encode(package.archive).decode("ascii"))).encode("utf-8")


_INSTALL = r'''
import base64, importlib.util, io, os, pathlib, re, shutil, subprocess, sys, tempfile, time, zipfile

VERSION = "@VERSION@"
missing = [name for name in ("numpy",) if importlib.util.find_spec(name) is None]
if sys.platform != "win32" or sys.maxsize < 2**32 or sys.version_info < (3, 11):
    sys.exit("The recorded machine needs 64-bit Python 3.11 or newer on Windows")
if missing:
    sys.exit(f"{sys.executable} has no {', '.join(missing)}. Install it with pip or choose another Python")
home = pathlib.Path(os.environ["LOCALAPPDATA"]) / "Screph" / "ActionRecording"
target = home / VERSION
if not (target / "ready").exists():
    home.mkdir(parents=True, exist_ok=True)
    part = pathlib.Path(tempfile.mkdtemp(prefix="new-", dir=home))
    with zipfile.ZipFile(io.BytesIO(base64.b64decode("@ARCHIVE@"))) as archive:
        archive.extractall(part)
    # An interpreter of its own: the capture helper and the desktop worker start from it and see the
    # modules of this folder first, whatever else is installed next to the original interpreter.
    base = pathlib.Path(sys.base_prefix)
    names = [f"python{sys.version_info[0]}{sys.version_info[1]}.dll", "python3.dll", "python.exe",
             "pythonw.exe", "vcruntime140.dll", "vcruntime140_1.dll"]
    for name in names:
        source = base / name
        if source.exists():
            shutil.copy2(source, part / name)
        elif not name.startswith("vcruntime"):
            sys.exit(f"{base} is not a regular Python installation: {name} is missing")
    paths = [str(target)] + [path for path in sys.path if path and os.path.exists(path)]
    stem = f"python{sys.version_info[0]}{sys.version_info[1]}"
    (part / f"{stem}._pth").write_text("\n".join(paths) + "\n", encoding="utf-8")
    os.rename(part, target)
    check = "import screph_action_recording.recorder, screph_capture.win32_capture_native, numpy"
    done = subprocess.run([str(target / "python.exe"), "-B", "-c", check], cwd=target, capture_output=True)
    if done.returncode:
        shutil.rmtree(target, ignore_errors=True)
        sys.exit("The recording modules do not start: " + done.stderr.decode("utf-8", "replace")[-500:])
    (target / "ready").write_text(VERSION, encoding="ascii")
# Older versions of this folder. A running recorder keeps its folder: it cannot be renamed.
for old in home.iterdir():
    if old.name.startswith("new-") and time.time() - old.stat().st_mtime < 3600:
        continue  # Another preparation may be using it right now.
    if old.name != VERSION and re.fullmatch(r"[0-9a-f]{16}(\.old)?|new-\w+", old.name):
        gone = old if old.name.endswith(".old") else old.with_name(old.name + ".old")
        try:
            if old != gone:
                os.rename(old, gone)
        except OSError:
            continue
        shutil.rmtree(gone, ignore_errors=True)
print("ready", VERSION)
'''
