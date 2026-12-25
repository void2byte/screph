"""Opt-in OpenCodex installation; no dependency on system Node/npm or project pip."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import tarfile
import tempfile
import uuid

from project_core.locking import AdvisoryFileLock
from runtime.agent_hosts.codex.errors import CodexError
from utils.app_paths import get_resource_file, get_runtime_file
from utils.file_publication import write_text_atomic

VERSION = "2.55.0"
BUN_VERSION = "1.4.2"
BUN_URL = "https://registry.npmjs.org/@oven/bun-windows-x64/-/bun-windows-x64-1.4.2.tgz"
BUN_INTEGRITY = "+bN6OuVld/9diT/RLSXSW7JE6CvNE3gL9XsAEjULi1nUsXd6DNO6GuA9jNdNb3r8PdJFnYHr5aypNV1Oj3Rd9g=="


def runtime_root():
    return get_runtime_file("deps", "opencodex").resolve()


def validate_payload(target):
    package = target / "node_modules/@bitkyc08/opencodex"
    metadata = package / "package.json"
    if metadata.stat().st_size > 1024**2:
        raise ValueError("Invalid package metadata")
    meta = json.loads(metadata.read_text(encoding="utf-8"))
    if not isinstance(meta, dict) or meta.get("version") != VERSION or meta.get("name") != "@bitkyc08/opencodex":
        raise ValueError("Invalid package identity")
    for file in (target / "bun.exe", package / "src/cli/index.ts", package / "src/config.ts", package / "LICENSE"):
        if not file.is_file() or not file.resolve().is_relative_to(target.resolve()):
            raise ValueError("Incomplete package")


def installation(root=None):
    root = Path(root or runtime_root()).resolve()
    try:
        descriptor = root / "active.json"
        if descriptor.stat().st_size > 4096:
            raise ValueError()
        row = json.loads(descriptor.read_text(encoding="utf-8"))
        directory = row["directory"]
        if (row["version"] != VERSION or row["bun_version"] != BUN_VERSION
                or len(directory) != 32 or any(c not in "0123456789abcdef" for c in directory)):
            raise ValueError()
        target = root / directory
        if not target.resolve().is_relative_to(root):
            raise ValueError()
        validate_payload(target)
        return target
    except (OSError, ValueError, KeyError, TypeError):
        raise CodexError("Install the optional OpenCodex runtime", code="opencodex_not_installed") from None


def extract_bun(archive, destination):
    with Path(archive).open("rb") as stream:
        digest = base64.b64encode(hashlib.file_digest(stream, "sha512").digest()).decode()
    if digest != BUN_INTEGRITY:
        raise CodexError("Bun integrity mismatch", code="integrity_error")
    with tarfile.open(archive, "r:gz") as tar:
        members = tar.getmembers()
        rows = [m for m in members if m.name == "package/bin/bun.exe"]
        if len(rows) != 1 or not rows[0].isfile() or not 0 < rows[0].size < 150 * 1024**2:
            raise CodexError("Invalid Bun archive", code="integrity_error")
        with tar.extractfile(rows[0]) as source, Path(destination).open("xb") as target:
            shutil.copyfileobj(source, target)


def start_process(executable, argv, cwd, environment, *, timeout=None):
    from runtime.process_host.contracts import ProcessLaunchSpec, ProcessSubjectRef
    from runtime.process_host.host import ControlledProcessHost

    executable = Path(executable).resolve(strict=True)
    with executable.open("rb") as stream:
        digest = "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()
    return ControlledProcessHost().start(ProcessLaunchSpec(
        launch_id="opencodex-" + uuid.uuid4().hex, executable=str(executable), argv=tuple(argv),
        cwd=str(Path(cwd).resolve()), environment=environment, timeout_seconds=timeout,
        subject=ProcessSubjectRef("opencodex", VERSION, str(executable), digest,
                                  media_type="application/x-executable")))


def install(*, root=None, cancelled=lambda: False, progress=None):
    from utils.server_client import download_url_to_file

    if os.name != "nt" or platform.machine().lower() not in {"amd64", "x86_64"}:
        raise CodexError("OpenCodex runtime requires Windows x64", code="unsupported_platform")
    root = Path(root or runtime_root()).resolve()
    root.mkdir(parents=True, exist_ok=True)
    with AdvisoryFileLock(root / "install.lock", timeout_seconds=0):
        try:
            return str(installation(root))
        except CodexError:
            pass
        if shutil.disk_usage(root).free < 1500 * 1024**2:
            raise CodexError("OpenCodex installation needs 1.5 GiB free space", code="disk_full")
        stage = Path(tempfile.mkdtemp(prefix=".staging-", dir=root)).resolve()
        process = None
        target = None
        published = False
        try:
            archive = stage / "bun.tgz"
            download_url_to_file(url=BUN_URL, destination=archive, label="Bun", timeout_sec=10,
                max_bytes=150 * 1024**2, progress_callback=progress, cancellation_callback=cancelled)
            extract_bun(archive, stage / "bun.exe")
            archive.unlink()
            for name in ("package.json", "bun.lock"):
                shutil.copyfile(get_resource_file("runtime", "dependencies", "resources", "opencodex", name), stage / name)
            if cancelled():
                raise CodexError("Cancelled", code="cancelled")
            # A local frozen graph; install scripts cannot modify the user profile.
            from runtime.agent_hosts.opencodex.environment import isolated_environment
            env = isolated_environment(stage / "install-state", stage)
            env.update(BUN_INSTALL_CACHE_DIR=str(stage / "cache"), BUN_CONFIG_NO_CLEAR_TERMINAL="1")
            process = start_process(stage / "bun.exe", ("install", "--frozen-lockfile", "--ignore-scripts"),
                                    stage, env, timeout=600)
            while True:
                if cancelled():
                    process.stop()
                    raise CodexError("Cancelled", code="cancelled")
                try:
                    receipt = process.wait(.2)
                    break
                except TimeoutError:
                    continue
            if receipt.exit_code != 0:
                raise CodexError("OpenCodex installation failed", code="opencodex_install_failed")
            process.close()
            process = None
            try:
                validate_payload(stage)
            except (OSError, ValueError):
                raise CodexError("Incomplete OpenCodex installation", code="integrity_error") from None
            if cancelled():
                raise CodexError("Cancelled", code="cancelled")
            target = root / uuid.uuid4().hex
            os.replace(stage, target)
            write_text_atomic(root / "active.json", json.dumps({"directory": target.name,
                "version": VERSION, "bun_version": BUN_VERSION}), overwrite=True)
            published = True
            return str(installation(root))
        finally:
            if process is not None:
                process.close()
            # Only the exact generated staging directory may be removed.
            if stage.exists() and stage.resolve().parent == root and stage.name.startswith(".staging-"):
                shutil.rmtree(stage)
            if target is not None and not published and target.exists() and target.resolve().parent == root:
                shutil.rmtree(target)
