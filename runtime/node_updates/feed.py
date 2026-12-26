"""Immutable node packages and the small signed release index shared by all installations."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
from uuid import uuid4
from zipfile import ZipFile

FORMAT = "screph.runtime.update.1"
INDEXES = {"window": "window-node.json", "process": "process-node.json"}
MODULES = ("runtime", "screph_capture", "screph_client", "screph_input", "screph_process")
HEX = re.compile("[0-9a-f]{64}")
MAX_INDEX = 16384
BLOCK = 256 * 1024


def check(ok, code):
    if not ok:
        raise ValueError("update." + code)


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def checksum(path):
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write(path: Path, data: bytes):
    tmp = path.with_name(uuid4().hex + ".tmp")
    with tmp.open("xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


def filename(name):
    parts = name.split("/")
    check(len(parts) <= 32 and all(part not in ("", ".", "..") and part == part.rstrip(". ")
                                   and not PureWindowsPath(part).is_reserved()
                                   and not re.search(r'[<>:"\\|?*\x00-\x1f]', part) for part in parts),
          "member_name")
    return parts


def unpack(archive, dest, kind):
    """Expand new files only. No shell, pip, executable post-install steps or shared paths."""
    with ZipFile(archive) as z:
        seen = set()
        check(sum(m.file_size for m in z.infolist()) <= 1024**3, "expanded_size")
        for m in z.infolist():
            parts = filename(m.filename.rstrip("/") if m.is_dir() else m.filename)
            key = "/".join(parts).casefold()
            check(key not in seen and not stat.S_ISLNK(m.external_attr >> 16), "duplicate_or_link")
            seen.add(key)
            if kind in INDEXES:
                check(parts[0] in MODULES or m.filename == INDEXES[kind], "unexpected_module")
            if m.is_dir():
                continue
            path = dest.joinpath(*parts)
            path.parent.mkdir(parents=True, exist_ok=True)
            with z.open(m) as source, path.open("xb") as target:
                shutil.copyfileobj(source, target, BLOCK)


def kit_index(directory, kind, expected=None):
    raw = (directory / INDEXES[kind]).read_bytes()
    check(expected is None or hashlib.sha256(raw).hexdigest() == expected, "index_hash")
    doc = json.loads(raw)
    check(doc["schema"].startswith(f"screph.{kind}.windows.") and doc["files"], "schema")
    check(f"runtime/host_execution/{'window_service' if kind == 'window' else 'process_node'}.py"
          in doc["files"], "entrypoint")
    for name in doc["files"]:
        check(filename(name)[0] in MODULES, "unexpected_module")
    return doc


def verify_kit(directory, kind, expected=None, *, exact=False):
    doc = kit_index(directory, kind, expected)
    for name, value in doc["files"].items():
        path = directory / name
        check(path.resolve(strict=True) == path and checksum(path) == value, "module_hash")
    if exact:
        actual = {p.relative_to(directory).as_posix() for top in MODULES
                  for p in (directory / top).rglob("*") if p.is_file()}
        check(set(doc["files"]) == actual, "unlisted_module")
    return doc


def verify_release(body, trusted_key):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    check(len(body) <= MAX_INDEX, "release_size")
    record = json.loads(body)
    manifest = record["release"]
    key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(trusted_key))
    key.verify(bytes.fromhex(record["signature"]), canonical(manifest))
    check(manifest["schema"] == FORMAT and type(manifest["generation"]) is int
          and manifest["generation"] > 0 and manifest["abi"] == "cp312-win_amd64", "release")
    check("window" in manifest["parts"] and set(manifest["parts"]) <= {*INDEXES, "packages", "faker_input", "python"},
          "component")
    for name, part in manifest["parts"].items():
        check(HEX.fullmatch(part["sha256"]) and type(part["size"]) is int
              and 0 < part["size"] <= 512 * 1024**2, "component")
        if name in INDEXES:
            check(HEX.fullmatch(part["index"]), "index")
    return manifest


def signing_key(root: Path, *, generate=False):
    """Only the publisher holds the secret. Never send or put it in a source distribution."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    path = root / "signing.bin"
    if generate:
        root.mkdir(parents=True, exist_ok=True)
        data = Ed25519PrivateKey.generate().private_bytes_raw()
        if os.name == "nt":
            import win32crypt
            data = win32crypt.CryptProtectData(data, "Screph node package updates", None, None, None, 1)
        with open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as f:
            f.write(data)
    data = path.read_bytes()
    if os.name == "nt":
        import win32crypt
        data = win32crypt.CryptUnprotectData(data, None, None, None, 1)[1]
    return Ed25519PrivateKey.from_private_bytes(data)


def publish(root, artifacts):
    """Replacing the signed index is the single publication point."""
    from .dependencies import verify_packages

    key = signing_key(root)
    public = key.public_key().public_bytes_raw().hex()
    index = root / "current.json"
    old = verify_release(index.read_bytes(), public) if index.exists() else None
    parts = {}
    blobs = root / "blobs"
    blobs.mkdir(exist_ok=True)
    for kind, file in artifacts.items():
        ref = checksum(file)
        dest = blobs / ref
        if not dest.exists():
            temp = blobs / uuid4().hex
            shutil.copyfile(file, temp)
            check(checksum(temp) == ref, "source_changed")
            temp.replace(dest)
        check(checksum(dest) == ref, "blob_corrupted")
        part = dict(sha256=ref, size=dest.stat().st_size)
        if kind in INDEXES:
            with ZipFile(dest) as z:
                part["index"] = hashlib.sha256(z.read(INDEXES[kind])).hexdigest()
        parts[kind] = part
    verify_packages({kind: blobs / part["sha256"] for kind, part in parts.items()})
    if old and parts == old["parts"]:
        return old
    generation = old["generation"] + 1 if old else 1
    manifest = dict(schema=FORMAT, generation=generation, abi="cp312-win_amd64", parts=parts)
    body = canonical(dict(release=manifest, signature=key.sign(canonical(manifest)).hex()))
    verify_release(body, public)
    write(index, body)
    return manifest
