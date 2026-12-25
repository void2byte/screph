"""The shared key of the recognition server on a computer without Screph.

Screph keeps the key in its secure storage. A computer that has only this
package keeps it in one file of the data directory: protected for the current
Windows user by DPAPI, or with owner-only permissions elsewhere. The key is
never printed, logged or returned as text by the command line below; it prints
the key's fingerprint, which the other computer shows for its own key.

``python -m screph_client.keys set --prompt`` (hidden input, paste and Enter),
``--from-file PATH`` or ``--stdin``; ``python -m screph_client.keys status``,
``python -m screph_client.keys delete``.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys

from .contracts import RecognitionConfigurationError, key_bytes, key_fingerprint

KEY_FILE_ENV = "SCREPH_RECOGNITION_KEY_FILE"
_DESCRIPTION = "Screph recognition server key"


def data_dir() -> Path:
    override = os.environ.get("SCREPH_CONFIG_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA", "").strip() or str(Path.home() / "AppData" / "Local")
        return Path(base) / "Screph" / "ScrephData"
    data_home = Path(os.environ.get("XDG_DATA_HOME", ""))
    if not data_home.is_absolute():
        data_home = Path.home() / ".local" / "share"
    return data_home / "screph"


def key_file() -> Path:
    override = os.environ.get(KEY_FILE_ENV, "").strip()
    return Path(override).expanduser() if override else data_dir() / "screph_client" / "shared_key.bin"


def _dpapi(data: bytes, *, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
    buffer = ctypes.create_string_buffer(data, len(data))
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    target = Blob()
    ui_forbidden = 0x1
    if protect:
        done = crypt32.CryptProtectData(ctypes.byref(source), _DESCRIPTION, None, None, None, ui_forbidden,
                                        ctypes.byref(target))
    else:
        done = crypt32.CryptUnprotectData(ctypes.byref(source), None, None, None, None, ui_forbidden,
                                          ctypes.byref(target))
    if not done:
        raise RecognitionConfigurationError("The shared key cannot be read by this Windows user")
    try:
        return ctypes.string_at(target.pbData, target.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(target.pbData, wintypes.HLOCAL))


def store_shared_key(text: str) -> Path:
    """Validate and keep the key for this user; the file never holds it in plain text on Windows."""
    key = key_bytes(text)
    path = key_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    if os.name == "nt":
        temporary.write_bytes(_dpapi(key, protect=True))
    else:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(key)
    os.replace(temporary, path)
    return path


def read_shared_key() -> bytes:
    path = key_file()
    try:
        data = path.read_bytes()
    except OSError:
        raise RecognitionConfigurationError("The shared key is not set on this computer") from None
    if os.name == "nt":
        data = _dpapi(data, protect=False)
    return key_bytes(data.decode("ascii", "replace"))


def delete_shared_key() -> bool:
    try:
        key_file().unlink()
        return True
    except FileNotFoundError:
        return False


def main(argv=None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="python -m screph_client.keys")
    commands = parser.add_subparsers(dest="command", required=True)
    setter = commands.add_parser("set")
    source = setter.add_mutually_exclusive_group(required=True)
    source.add_argument("--from-file")
    source.add_argument("--stdin", action="store_true")
    source.add_argument("--prompt", action="store_true", help="hidden input: paste the key and press Enter")
    commands.add_parser("status")
    commands.add_parser("delete")
    args = parser.parse_args(argv)
    try:
        if args.command == "set":
            if args.prompt:
                import getpass
                text = getpass.getpass("Shared key (hidden): ")
            elif args.stdin:
                text = sys.stdin.readline()
            else:
                text = Path(args.from_file).read_text(encoding="utf-8-sig")
            store_shared_key(text.strip())
            print(f"stored (fingerprint {key_fingerprint(read_shared_key())})")
        elif args.command == "status":
            print(f"set (fingerprint {key_fingerprint(read_shared_key())})")
        else:
            print("deleted" if delete_shared_key() else "absent")
    except (RecognitionConfigurationError, OSError) as error:
        print(f"{type(error).__name__}: {error}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
