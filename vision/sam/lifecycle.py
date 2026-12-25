"""Frozen SAM requests and verified local bytes; no widgets, SDK or downloads."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import threading
import uuid
import weakref
from pathlib import Path
import stat
import tempfile
from typing import Callable

from vision.model_artifacts import (
    assert_operator_managed_model_path, get_huggingface_artifact, get_manual_artifact,
)
from vision.model_settings_access import load_sam_runtime_settings

MAX_CHECKPOINT_BYTES = 2 * 1024 * 1024 * 1024
_OWNER_KEYS = weakref.WeakKeyDictionary()
_OWNER_LOCK = threading.Lock()


def sam_settings_owner_key(owner) -> str:
    """Opaque process-local origin identity survives detached worker snapshots."""
    if owner is None:
        return "default-settings"
    with _OWNER_LOCK:
        try:
            key = _OWNER_KEYS.get(owner)
            if key is None:
                key = uuid.uuid4().hex
                _OWNER_KEYS[owner] = key
            return key
        except TypeError:
            # Unweakrefable ports get a non-shareable request scope, never id reuse.
            return uuid.uuid4().hex


class SAMCancelled(RuntimeError):
    pass


class SAMArtifactChanged(RuntimeError):
    pass

@dataclass(frozen=True)
class SAMLoadRequest:
    backend_name: str
    checkpoint: Path
    models_dir: Path
    device_policy: str = "auto"
    settings_owner: object = field(default=None, compare=False, repr=False)
    owner_key: str = ""

    def __post_init__(self):
        if not self.owner_key:
            object.__setattr__(self, "owner_key", sam_settings_owner_key(self.settings_owner))

    @property
    def configuration_key(self) -> tuple:
        return (self.backend_name, str(self.checkpoint), str(self.models_dir),
                self.device_policy, self.owner_key)


def snapshot_sam_request(name: str, *, settings_manager=None, device: str = "auto", owner_key=None) -> SAMLoadRequest:
    if name not in {"mobile_sam", "fast_sam", "efficient_sam"}:
        raise ValueError(f"Unknown SAM backend: {name}")
    if device not in {"auto", "cpu"} and not (device.startswith("cuda:") and device[5:].isdigit()):
        raise ValueError(f"Unsupported explicit SAM device: {device}")
    settings = load_sam_runtime_settings(settings_manager, context="SAMLoadRequest")
    checkpoint = settings.checkpoint_path_for_backend(name)
    # No mkdir, digest, SDK/device discovery or settings write on this GUI-safe path.
    return SAMLoadRequest(name, checkpoint.expanduser().absolute(),
                          settings.models_dir.expanduser().absolute(), device, settings_manager,
                          owner_key or sam_settings_owner_key(settings_manager))


def check_cancelled(cancelled: Callable[[], bool] | None) -> None:
    if cancelled is not None and cancelled():
        raise SAMCancelled("SAM operation cancelled; no result published")


def file_identity(path: Path) -> tuple[int, ...]:
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"SAM checkpoint is not a regular file: {path}")
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


@dataclass(frozen=True)
class SAMArtifact:
    path: Path
    identity: tuple[int, ...]
    sha256: str
    expected_sha256: str
    source: str
    trust: str


def _artifact_policy(name: str) -> tuple[str, str, str]:
    if name == "fast_sam":
        artifact = get_manual_artifact("sam.fast_sam_s")
        return "", artifact.source_url, "operator-managed-unpinned"
    repo, filename = {
        "mobile_sam": ("dhkim2810/MobileSAM", "mobile_sam.pt"),
        "efficient_sam": ("yunyangx/EfficientSAM", "efficient_sam_vits.pt"),
    }[name]
    artifact = get_huggingface_artifact(repo, filename)
    if not artifact.sha256:
        raise RuntimeError(f"SAM manifest is missing the required digest: {name}")
    return artifact.sha256.lower(), f"{repo}@{artifact.revision}/{filename}", "manifest-sha256"


def inspect_sam_artifact(request: SAMLoadRequest, cancelled=None) -> SAMArtifact:
    """Worker-only digest, including replacement with unchanged size/mtime."""
    path = assert_operator_managed_model_path(request.checkpoint, allowed_roots=[request.models_dir])
    identity = file_identity(path)
    if not 0 < identity[2] <= MAX_CHECKPOINT_BYTES:
        raise ValueError("SAM checkpoint is empty or exceeds the 2 GiB loader limit")
    expected, source, trust = _artifact_policy(request.backend_name)
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        remaining = MAX_CHECKPOINT_BYTES + 1
        while remaining:
            check_cancelled(cancelled)
            chunk = stream.read(min(1024 * 1024, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            digest.update(chunk)
        if not remaining or file_identity(path) != identity:
            raise SAMArtifactChanged("SAM checkpoint changed during verification")
    actual = digest.hexdigest()
    if expected and actual != expected:
        raise ValueError(f"SHA256 mismatch for {source}: expected {expected}, got {actual}")
    return SAMArtifact(path, identity, actual, expected, source, trust)


@contextmanager
def verified_checkpoint_stream(artifact: SAMArtifact, cancelled=None):
    """Private snapshot verified before SDK load; at most 8 MiB in memory.

    Integrity does not establish the origin of an operator-trusted pickle.
    """
    with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b") as snapshot:
        digest = hashlib.sha256()
        total = 0
        with artifact.path.open("rb") as source:
            while True:
                check_cancelled(cancelled)
                chunk = source.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_CHECKPOINT_BYTES:
                    raise SAMArtifactChanged("SAM checkpoint grew during snapshot")
                snapshot.write(chunk)
                digest.update(chunk)
        if (total != artifact.identity[2] or digest.hexdigest() != artifact.sha256
                or file_identity(artifact.path) != artifact.identity):
            raise SAMArtifactChanged("SAM checkpoint changed before deserialization")
        snapshot.seek(0)
        yield snapshot


def request_still_current(request: SAMLoadRequest) -> bool:
    current = snapshot_sam_request(request.backend_name, settings_manager=request.settings_owner,
                                   device=request.device_policy, owner_key=request.owner_key)
    return current.configuration_key == request.configuration_key
