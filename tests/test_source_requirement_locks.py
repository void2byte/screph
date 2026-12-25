"""The lists of packages that a copy from sources is installed from."""

from pathlib import Path
import re

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version
import pytest

ROOT = Path(__file__).resolve().parents[1]
LOCKS = ROOT / "requirements" / "locks"
ENTRY = re.compile(r"([a-z0-9][a-z0-9._-]*)==(\S+)(?: ; .+?)?((?: +--hash=sha256:[0-9a-f]{64})+)")


def entries(name):
    lines = (LOCKS / name).read_text("utf-8").replace("\\\n", "").splitlines()
    rows = [ENTRY.fullmatch(line) for line in lines if line and not line.startswith(("#", "--no-binary "))]
    assert rows and all(rows), f"{name}: a package without an exact version or a hash"
    return {canonicalize_name(row[1]): Version(row[2]) for row in rows}


def requirements(name):
    for line in (ROOT / name).read_text("utf-8").splitlines():
        line = line.partition(" #")[0].strip()
        if line.startswith("-r "):
            yield from requirements((Path(name).parent / line[3:].strip()).as_posix())
        elif line and not line.startswith("#"):
            yield Requirement(line)


@pytest.mark.parametrize("source, locks, platform", [
    ("requirements.txt", ["packaging_tools", "windows"], "win32"),
    ("requirements/dev.txt", ["packaging_tools", "windows", "windows_development"], "win32"),
    ("requirements/private_codegen.txt", ["packaging_tools", "windows", "windows_development"], "win32"),
    ("requirements/portable.txt", ["packaging_tools", "portable"], "linux"),
    ("requirements/portable.txt", ["packaging_tools", "portable"], "darwin"),
])
def test_every_requirement_has_a_locked_version_with_a_hash(source, locks, platform):
    listed = {name: version for lock in locks for name, version in entries(f"{lock}.lock.txt").items()}
    commits = (LOCKS / "windows_git.lock.txt").read_text("utf-8").splitlines()
    system = {"linux": "Linux", "darwin": "Darwin", "win32": "Windows"}[platform]
    for item in requirements(source):
        if item.marker and not item.marker.evaluate({"sys_platform": platform, "platform_system": system}):
            continue
        if item.url:
            assert str(item) in commits and re.search(r"@[0-9a-f]{40}$", item.url)
        else:
            assert item.specifier.contains(listed[canonicalize_name(item.name)], prereleases=True), str(item)


def test_the_lists_of_one_environment_agree():
    windows, development = entries("windows.lock.txt"), entries("windows_development.lock.txt")
    assert all(windows[name] == version for name, version in development.items() if name in windows)
