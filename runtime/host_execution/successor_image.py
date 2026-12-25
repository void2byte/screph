"""Pin one signed replacement at the assigned launch path, without changing the original enrollment."""

from __future__ import annotations

from dataclasses import dataclass, replace
from hashlib import file_digest
import os
from pathlib import Path
import subprocess

from .protocol import Refused, digest, hex_string, require


@dataclass(frozen=True)
class ImageUpdate:
    sha256: str
    signer_sha256: str

    def __post_init__(self):
        require(hex_string(self.sha256) and hex_string(self.signer_sha256), "process.invalid_update")


def _signer(path):
    """The executable name and command are fixed. Pass the inspected path only as data."""
    import win32api

    shell = Path(win32api.GetSystemDirectory()) / "WindowsPowerShell/v1.0/powershell.exe"
    script = (
        "$ErrorActionPreference='Stop';"
        "$s=Microsoft.PowerShell.Security\\Get-AuthenticodeSignature -LiteralPath $env:SCREPH_SIGNATURE_PATH;"
        "if ($s.Status -ne 'Valid' -or $null -eq $s.SignerCertificate) {exit 2};"
        "$h=[Security.Cryptography.SHA256]::Create().ComputeHash($s.SignerCertificate.RawData);"
        "[Console]::Write([BitConverter]::ToString($h).Replace('-','').ToLowerInvariant())"
    )
    env = dict(os.environ, SCREPH_SIGNATURE_PATH=str(path), PSModulePath=str(shell.parent / "Modules"))
    result = subprocess.run([str(shell), "-NoLogo", "-NonInteractive", "-NoProfile", "-Command", script],
                            env=env, cwd=shell.parent, stdin=subprocess.DEVNULL, capture_output=True,
                            timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
    require(result.returncode == 0, "process.signature_unverified")
    return result.stdout.strip().decode("ascii")


def _file(anchor, target):
    current = Path(target["image"])
    previous = Path(anchor["previous"]["image"])
    require(all(p.is_absolute() and p.suffix.lower() == ".exe" and len(p.drive) == 2 for p in (current, previous))
            and current.name.casefold() == previous.name.casefold()
            and current.samefile(previous), "process.wrong_update_path")
    return current


def pin(anchor, target, expected):
    """Hold the selected file against writes and deletion while checking its identity and signer."""
    import win32con
    import win32file

    require(isinstance(expected, ImageUpdate), "process.invalid_update")
    try:
        path = _file(anchor, target)
        handle = win32file.CreateFile(str(path), win32con.GENERIC_READ, win32con.FILE_SHARE_READ, None,
                                      win32con.OPEN_EXISTING, win32con.FILE_ATTRIBUTE_NORMAL, None)
        try:
            with path.open("rb") as stream:
                stat = os.fstat(stream.fileno())
                checksum = file_digest(stream, "sha256").hexdigest()
            require(checksum == expected.sha256, "process.wrong_update_hash")
            require(_signer(path) == expected.signer_sha256, "process.wrong_update_signer")
            require(os.path.samestat(stat, _file(anchor, target).stat()), "process.program_changed")
            fingerprint = digest(dict(device=stat.st_dev, file=stat.st_ino, sha256=checksum))
            require(fingerprint != anchor["application_image"], "process.unchanged_image")
            return dict(image=fingerprint, sha256=checksum, signer_sha256=expected.signer_sha256)
        finally:
            handle.Close()
    except (OSError, UnicodeError, subprocess.SubprocessError) as exc:
        raise Refused("process.update_unverified") from exc


def match_subject(surface, proof, anchor, subject):
    """Only two aliases for the pinned file may differ. All other subject attributes are unchanged."""
    target = proof["target"]
    require(proof.get("update") and surface.pid == target["pid"] and surface.created_at == target["created_at"]
            and surface.executable == target["image"] and _file(anchor, target)
            and replace(surface, executable=anchor["previous"]["image"]).subject == subject, "session.subject_changed")
