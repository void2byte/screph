"""First installation only. No window selection, credentials, or task registration."""

import json
from pathlib import Path
import shutil
import subprocess
import sys

from .feed import canonical, check, checksum, unpack, verify_kit, write
from .transaction import directory, next_stage, runtime_libraries


def interpreter(source, stage):
    """Reuse the selected Python's stdlib without modifying that interpreter or PATH."""
    source = directory(source)
    for subdir in ("Lib", "DLLs"):
        directory(source / subdir)
    for name in ("python.exe", "pythonw.exe", "python312.dll", "python3.dll",
                 "vcruntime140.dll", "vcruntime140_1.dll"):
        path = source / name
        if path.is_file() or name in ("python.exe", "pythonw.exe", "python312.dll"):
            shutil.copyfile(path, stage / name)
    paths = (".", "packages", str(source / "Lib"), str(source / "DLLs"),
             "packages/win32", "packages/win32/lib", "packages/Pythonwin")
    (stage / "python312._pth").write_text("\n".join(paths) + "\n", encoding="utf8")


def provision(home, expected):
    config = json.loads((home / "enrollment.json").read_bytes())
    base = home.parent / config["installations"]["window"]
    check(base.parent == home.parent / "WindowRuntime" and base.name not in (".", ".."), "installation")
    base.mkdir(exist_ok=True, parents=True)
    directory(base)
    dest = base / "node"
    check(not dest.exists(), "existing_installation")
    index = (home / "release.json").read_bytes()
    check(checksum(home / "release.json") == expected, "initial_index")
    manifest = json.loads(index)["release"]
    cache = home / "blobs"
    stage = next_stage(base)
    try:
        for name in ("window", "packages"):
            part = manifest["parts"][name]
            file = cache / part["sha256"]
            check(file.parent == cache and checksum(file) == part["sha256"], "initial_package")
            out = stage if name == "window" else stage / "packages"
            unpack(file, out, name)
        verify_kit(stage, "window", manifest["parts"]["window"]["index"], exact=True)
        runtime_libraries(stage)
        interpreter(Path(sys.base_prefix), stage)
        # SSH pins the bootstrap hashes. Verify the signed index with the new
        # environment before exposing the new installation to another process.
        verify = ("import sys; sys.path.insert(0,sys.argv[1]); "
                  "from runtime.node_updates.feed import verify_release; "
                  "verify_release(sys.stdin.buffer.read(),sys.argv[2])")
        python = str(stage / "python.exe")
        subprocess.run([python, "-E", "-s", "-B", "-c", verify, str(home), config["public"]],
                       input=index, check=True, capture_output=True, timeout=90)
        imports = ("from runtime.host_execution import window_service, window_console, bridge; "
                   "import hid, win32api, zenoh, defusedxml, cryptography, numpy, PIL")
        subprocess.run([python, "-E", "-s", "-B", "-c", imports], cwd=stage,
                       check=True, capture_output=True, timeout=90)
        stage.rename(dest)
        write(base / "runtime-current.json", canonical(dict(
            generation=manifest["generation"], layout=1, index=manifest["parts"]["window"]["index"],
            packages=manifest["parts"]["packages"]["sha256"])))
    finally:
        if stage.exists() and directory(stage).parent == base:
            shutil.rmtree(stage)


if __name__ == "__main__":
    provision(directory(Path(__file__).resolve().parents[2]), sys.argv[1])
