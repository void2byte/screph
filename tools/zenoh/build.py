"""Build the private Runtime wheel from the pinned upstream archives."""

from __future__ import annotations

import argparse
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
from urllib.request import urlopen
from zipfile import ZipFile

ZENOH_REV = "cc839802639e3b7ebea50990f7a819fe8990b0fe"  # zenoh-python 1.10.2 Cargo.lock
TLS_FIX = "169d9182cb4d2b947741226370ab9b9ac5cc60d9"  # eclipse-zenoh/zenoh#2910
VERSION = "1.10.2+screph.4"
BASE = "https://codeload.github.com/eclipse-zenoh"
PYTHON_SOURCE = (
    f"{BASE}/zenoh-python/tar.gz/refs/tags/1.10.2",
    "12e6a7c5b9ae001f99036fab1429b6e0cd896e57849bd84f26cae34c6a0cbe73",
)
RUST_SOURCE = (
    f"{BASE}/zenoh/tar.gz/{ZENOH_REV}",
    "3d060141c9014e1bba0ac66e760b26c2f53bb94ad25bd689676ae1e16917673d",
)
BACKPORT = (
    f"https://github.com/eclipse-zenoh/zenoh/commit/{TLS_FIX}.diff",
    "e0571cb2fa2ee742274098fdb41611efbb8ff643c2d9fd423f7bca6c7bf4975c",
)


def download(source: tuple[str, str]) -> bytes:
    url, digest = source
    with urlopen(url, timeout=90) as response:
        archive = response.read()
    if sha256(archive).hexdigest() != digest:
        raise ValueError(f"Unexpected SHA-256 for {url}")
    return archive


def fetch(source: tuple[str, str], target: Path) -> None:
    with tarfile.open(fileobj=BytesIO(download(source)), mode="r:gz") as tar:
        for entry in tar:
            if not (entry.isfile() or entry.issym()):
                continue
            path = target / entry.name.split("/", 1)[1]
            if not path.resolve().is_relative_to(target.resolve()):
                raise ValueError(entry.name)
            path.parent.mkdir(parents=True, exist_ok=True)
            # Materialize in-archive symlinks (notably zenoh/DEFAULT_CONFIG.json5)
            # as files so Windows builds need no symlink privileges.
            with tar.extractfile(entry) as src:
                path.write_bytes(src.read())


def edit(path: Path, old: str, new: str, count: int = 1) -> None:
    data = path.read_text(encoding="utf-8")
    if data.count(old) != count:
        raise ValueError(f"Unexpected upstream contents of {path.name}")
    path.write_text(data.replace(old, new), encoding="utf-8", newline="\n")


def prepare(work: Path) -> None:
    """Replace only the locked Git source with the same revision on disk."""
    root = work / "zy"
    fetch(PYTHON_SOURCE, root)
    fetch(RUST_SOURCE, work / "zrs")
    git = 'git = "https://github.com/eclipse-zenoh/zenoh.git", branch = "release/1.10.2"'
    for name in ("zenoh", "zenoh-ext"):
        lead = f'{name} = {{ version = "1.10.2", '
        edit(root / "Cargo.toml", lead + git, lead + f'path = "../zrs/{name}"')
    edit(root / "Cargo.lock",
         f'source = "git+https://github.com/eclipse-zenoh/zenoh.git?branch=release%2F1.10.2#{ZENOH_REV}"\n',
         "", count=29)


def apply_fix(work: Path) -> None:
    root = work / "zy"
    rust = work / "zrs"
    # The temporary source tree can itself be inside another Git checkout.
    subprocess.run(
        ["git", "apply", "--no-index", "--whitespace=error",
         "--include=io/zenoh-links/zenoh-link-tls/*", "-"],
        cwd=rust, env={**os.environ, "GIT_CEILING_DIRECTORIES": str(work.resolve())},
        input=download(BACKPORT), check=True,
    )
    # Git can skip all paths in a nested checkout and still return success.
    source = (rust / "io/zenoh-links/zenoh-link-tls/src/unicast.rs").read_text(encoding="utf-8")
    if sha256(source.encode()).hexdigest() != "964a99670b1dd54add20c981547bfa3f455b895667646caabe84bc15ad46d326":
        raise ValueError("Unexpected TLS source after applying Zenoh #2910")
    # shm-init: a peer must negotiate compatible SHM before any eager provider work is done.
    # shm-release: a receiver unmaps the segments of a peer after its session and its last buffer.
    for patch in ("shm-init.patch", "shm-release.patch"):
        subprocess.run(
            ["git", "apply", "--no-index", "--whitespace=error", "-"],
            cwd=rust, env={**os.environ, "GIT_CEILING_DIRECTORIES": str(work.resolve())},
            input=Path(__file__).with_name(patch).read_text(encoding="utf-8").encode(), check=True,
        )
    for path, digest in (
        ("io/zenoh-transport/src/common/shm/shm_context.rs",
         "0bbc1a1af184c4fcfd11f0c39fd37a5307555c0b022697fe94eb8fb4c19de428"),
        ("io/zenoh-transport/src/unicast/manager.rs",
         "2f0ff93c29eb7baf35b929e1223fec93a752c6744790d6ad2b30202fec1dc619"),
        ("commons/zenoh-shm/src/api/client_storage/mod.rs",
         "0c2ee60eec825a7c636a87985d3f2d552d70ab677e4334fc4e944b42f85570b5"),
        ("commons/zenoh-shm/src/metadata/subscription.rs",
         "461a2365227c0af71eb0b668a8a3d07c630a384df56e3dd173bf323ae6a30e54"),
        ("commons/zenoh-shm/src/reader.rs",
         "255ae61b0078b7d9af8f237ae16d5374a7426766e999e684c25f834c4f86fb80"),
        ("commons/zenoh-shm/src/watchdog/confirmator.rs",
         "7efbe392c7a7b027f945992f5d0f8014c68d6f1a964c5c5956cc4be40f6cf4f4"),
    ):
        source = (rust / path).read_text(encoding="utf-8")
        if sha256(source.encode()).hexdigest() != digest:
            raise ValueError(f"Unexpected SHM source after applying the patches to {path}")
    # The patch removes one dependency. The wheel uses the Python workspace's lock.
    following = ']\n\n[[package]]\nname = "zenoh-link-udp"'
    edit(root / "Cargo.lock", ' "zenoh-runtime",\n' + following, following)
    for name in ("Cargo.toml", "Cargo.lock"):
        edit(root / name, 'name = "zenoh-python"\nversion = "1.10.2"',
             f'name = "zenoh-python"\nversion = "{VERSION}"')
    # Py_buffer is part of the stable CPython ABI starting with Python 3.11.
    # Use the same bytes crate already pinned by the upstream lock.
    edit(root / "Cargo.toml", '"abi3-py39"', '"abi3-py311"')
    edit(root / "pyproject.toml", 'requires-python = ">=3.8"', 'requires-python = ">=3.11"')
    edit(root / "Cargo.toml", '[dependencies]\n', '[dependencies]\nbytes = "1"\n')
    deps = f'version = "{VERSION}"\ndependencies = [\n'
    edit(root / "Cargo.lock", deps, deps + ' "bytes",\n')
    subprocess.run(
        ["git", "apply", "--no-index", "--whitespace=error", "-"],
        cwd=root, env={**os.environ, "GIT_CEILING_DIRECTORIES": str(work.resolve())},
        input=Path(__file__).with_name("bytes.patch").read_text(encoding="utf-8").encode(), check=True,
    )
    source = (root / "src/bytes.rs").read_text(encoding="utf-8")
    if sha256(source.encode()).hexdigest() != "ba6212fff79bef6b034522ce5527dcd52aa5aae474d6e5157f1a6a49cafc538e":
        raise ValueError("Unexpected ZBytes source after applying the buffer patch")
    with (root / "NOTICE.md").open("a", encoding="utf-8", newline="\n") as out:
        out.write(f"\n\n## Screph local build {VERSION}\n\n"
                  f"Built from zenoh-python 1.10.2 with local Cargo paths to zenoh {ZENOH_REV}.\n"
                  f"Backported eclipse-zenoh/zenoh#2910 ({TLS_FIX}) to zenoh-link-tls.\n"
                  "Started SHM allocation at compatible unicast peer setup when mode is init.\n"
                  "Released received SHM segments with the session and its last buffer in zenoh-shm.\n"
                  "Modified zenoh-python src/bytes.rs to retain Python bytes and export read-only buffers.\n"
                  "Updated Python ABI, package metadata and Cargo dependencies for this binding.\n\n")
        out.write((rust / "NOTICE.md").read_text(encoding="utf-8"))


def build(work: Path, output: Path) -> Path:
    subprocess.run(["maturin", "build", "--release", "--locked", "--interpreter",
                    sys.executable, "--out", str(output.resolve())], cwd=work / "zy", check=True)
    wheel, = output.glob(f"eclipse_zenoh-{VERSION}-*.whl")
    with ZipFile(wheel) as archive:
        files = archive.namelist()
        for suffix in ("/licenses/LICENSE", "/licenses/NOTICE.md", "/sboms/zenoh-python.cyclonedx.json"):
            if not any(path.endswith(suffix) for path in files):
                raise ValueError(f"Missing wheel metadata {suffix}")
    return wheel


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Empty directory for the wheel")
    output = parser.parse_args().output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        parser.error("Choose an empty directory for this build")
    with tempfile.TemporaryDirectory(prefix="zenoh-", dir=output.parent) as temp:
        work = Path(temp)
        prepare(work)
        apply_fix(work)
        wheel = build(work, output)
    print(sha256(wheel.read_bytes()).hexdigest(), wheel)


if __name__ == "__main__":
    main()
