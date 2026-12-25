"""Install the assigned-window kit and its offline packages into a fresh private Windows directory.

Run locally on the owner using its normal CPython 3.12 with -I -B. The two hashes
come from the authenticated provisioning channel, not from either archive.
This step neither opens a listener nor approves an observation or action.
"""

import argparse
from hashlib import sha256
import json
from pathlib import Path, PureWindowsPath
import shutil
import subprocess
import sys
from zipfile import ZipFile


def unpack(archive, expected, target, *, node):
    if sha256(archive.read_bytes()).hexdigest() != expected:
        raise ValueError("Archive checksum mismatch")
    with ZipFile(archive) as source:
        names = source.namelist()
        if len(set(name.casefold() for name in names)) != len(names):
            raise ValueError("Duplicate archive entry")
        for name in names:
            path = PureWindowsPath(name)
            if (not path.parts or path.anchor or ".." in path.parts or ":" in name or path.is_reserved()
                    or "\\" in name or not (target / name).resolve().is_relative_to(target)
                    or any(p != p.rstrip(" .") for p in path.parts)):
                raise ValueError("Invalid archive entry")
        if node:
            manifest = json.loads(source.read("window-node.json"))
            if set(names) != {*manifest["files"], "window-node.json"}:
                raise ValueError("Unexpected kit content")
            for name, claimed in manifest["files"].items():
                if sha256(source.read(name)).hexdigest() != claimed:
                    raise ValueError("Node module checksum mismatch")
        source.extractall(target)


def install(directory, node, node_sha256, packages, packages_sha256):
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12) or sys.maxsize < 2**32:
        raise ValueError("Use Windows CPython 3.12 x64")
    if not directory.is_absolute() or directory.resolve() != directory:
        raise ValueError("Select an absolute directory without links")
    directory.mkdir(parents=True, exist_ok=False)
    unpack(node, node_sha256, directory, node=True)
    deps = directory / "packages"
    unpack(packages, packages_sha256, deps, node=False)

    # A venv redirector can cause firewall rules to select the shared base Python.
    # This executable belongs to this release only. Import no other application's site-packages.
    base = Path(sys.base_prefix)
    for name in ("python.exe", "pythonw.exe", "python312.dll", "python3.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
        shutil.copy2(base / name, directory / name)
    for name in ("pywintypes312.dll", "pythoncom312.dll"):
        shutil.copy2(deps / "pywin32_system32" / name, directory / name)
    paths = (directory, deps, base / "Lib", base / "DLLs", deps / "win32", deps / "win32/lib", deps / "Pythonwin")
    with (directory / "python312._pth").open("x", encoding="utf-8") as file:
        file.writelines(str(p) + "\n" for p in paths)
    subprocess.run([directory / "python.exe", "-B", "-c", _CHECK], cwd=directory, check=True, timeout=90)


_CHECK = """
from importlib.metadata import version
import json
from pathlib import Path
import sys
import defusedxml, win32crypt, win32gui, zenoh, xxhash, zstandard, numpy
from runtime.host_execution import window_service, window_console, window_device, window_guard
from runtime.host_capture import window
from screph_input import actuation, preflight
from screph_input.backend_qualification import qualify_gui_input_backend
root = Path.cwd()
manifest = json.loads((root / "window-node.json").read_bytes())
if not (manifest["schema"] == window_service.KIT and Path(sys.executable).parent == root
        and Path(window_service.__file__).is_relative_to(root / "runtime")
        and all(Path(m.__file__).is_relative_to(root / "packages")
                for m in (defusedxml, win32crypt, win32gui, zenoh, xxhash, zstandard, numpy))):
    raise RuntimeError("Unexpected module origin")
for pin in manifest["requires"]:
    spec = pin.split(";")[0]
    if "==" in spec:
        name, wanted = spec.split("==")
        matches = version(name) == wanted
    elif ">=" in spec:
        # The offline kit uses numeric final releases for minimum requirements.
        name, wanted = spec.split(">=")
        matches = tuple(map(int, version(name).split("."))) >= tuple(map(int, wanted.split(".")))
    else:
        raise RuntimeError("Unsupported kit requirement")
    if not matches:
        raise RuntimeError("Unexpected dependency version")
if not qualify_gui_input_backend("faker_input").ready:
    raise RuntimeError("Incomplete Windows input package")
print(json.dumps(dict(kit=window_service.KIT, zenoh=version("eclipse-zenoh"), isolated=True)))
"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("node", type=Path)
    parser.add_argument("node_sha256")
    parser.add_argument("packages", type=Path)
    parser.add_argument("packages_sha256")
    install(**vars(parser.parse_args()))
