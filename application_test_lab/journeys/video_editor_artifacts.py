"""Bounded prepared inputs and verified native Code artifacts for Shotcut."""

from hashlib import sha256
import json
from pathlib import Path
import shutil


def verified_authoring(receipt_path, *, directory="", expected_sha256=""):
    receipt_path = Path(receipt_path).expanduser()
    if receipt_path.is_symlink() or not receipt_path.is_file() or receipt_path.stat().st_size > 256_000:
        raise ValueError("Native authoring receipt must be a bounded regular JSON file")
    raw = receipt_path.read_bytes()
    receipt = json.loads(raw)
    if (receipt.get("format") != "screph.video-editor-code-authoring.v1"
            or receipt.get("scenario_id") != "code.video-editor-cv.external"
            or receipt.get("runtime_backend") != "codex"
            or not receipt.get("native_thread_id") or not receipt.get("native_turn_id")
            or not receipt.get("usage", {}).get("usage_complete")
            or int(receipt.get("usage", {}).get("total_tokens", 0)) <= 0):
        raise ValueError("Prior receipt does not prove a completed native Code authoring turn")
    workspace = Path(receipt["workspace"]).resolve(strict=True)
    if not workspace.is_dir() or workspace.is_symlink() or workspace.is_junction():
        raise ValueError("Prior native workspace is unavailable")
    if directory and Path(directory).resolve(strict=True) != workspace:
        raise ValueError("Revision directory differs from its native receipt workspace")
    outputs = {}
    for name in ("automation.py", "README.md"):
        entry = receipt["authored_files"][name]
        path = workspace / name
        if (path.is_symlink() or not path.is_file() or path.resolve(strict=True) != Path(entry["path"]).resolve(strict=True)
                or not 0 < path.stat().st_size == entry["size"] <= 2_000_000):
            raise ValueError("Native authored artifact identity changed: " + name)
        digest = sha256(path.read_bytes()).hexdigest()
        if digest != entry["sha256"]:
            raise ValueError("Native authored artifact digest changed: " + name)
        outputs[name] = {"path": str(path), "sha256": digest, "size": entry["size"]}
    if expected_sha256 and outputs["automation.py"]["sha256"] != expected_sha256.removeprefix("sha256:"):
        raise ValueError("Reviewed script SHA-256 differs from the native authoring receipt")
    return {"receipt_path": str(receipt_path.resolve()), "receipt_sha256": sha256(raw).hexdigest(),
            "workspace": str(workspace), "native_thread_id": receipt["native_thread_id"],
            "native_turn_id": receipt["native_turn_id"], "saved_model": receipt.get("saved_model", ""),
            "saved_profile_id": receipt.get("saved_profile_id", ""), "authored_files": outputs}


def copy_assets(source, workspace):
    """Copy only explicitly prepared bounded assets, preserving their identities."""
    unresolved = Path(source).expanduser()
    if unresolved.is_symlink() or unresolved.is_junction():
        raise ValueError("Asset directory must not be a link")
    root = unresolved.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Asset directory is unavailable")
    files, total = [], 0
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or path.is_junction() or not path.resolve().is_relative_to(root):
            raise ValueError("Prepared assets must not contain links")
        if path.is_dir():
            continue
        size = path.stat().st_size
        if not path.is_file() or size > 64_000_000:
            raise ValueError("Each prepared asset must be a regular file at most 64 MB")
        total += size
        files.append(path)
        if len(files) > 256 or total > 128_000_000:
            raise ValueError("Prepared assets exceed 256 files or 128 MB")
    required = {"AGENT_INSTRUCTIONS.md", "task.md"}
    if not required.issubset({path.relative_to(root).as_posix() for path in files}):
        raise ValueError("Prepared assets require AGENT_INSTRUCTIONS.md and task.md")
    if any((root / name).exists() for name in ("automation.py", "README.md")):
        raise ValueError("The automation and README must be authored by the native Code turn")
    for name in required:
        text = (root / name).read_text(encoding="utf-8")
        if not text.strip() or len(text) > 64_000:
            raise ValueError("Prepared task and instructions must contain bounded UTF-8 text")
    workspace.mkdir(parents=True, exist_ok=False)
    manifest = []
    for path in files:
        relative = path.relative_to(root)
        target = workspace / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        data = path.read_bytes()
        shutil.copy2(path, target)
        if target.read_bytes() != data:
            raise ValueError("Prepared asset changed during its copy")
        manifest.append({"path": relative.as_posix(), "size": len(data), "sha256": sha256(data).hexdigest()})
    return manifest


def copy_revision(prior, workspace):
    """Only the two verified native outputs become editable revision inputs."""
    for name, entry in prior["authored_files"].items():
        data = Path(entry["path"]).read_bytes()
        if sha256(data).hexdigest() != entry["sha256"]:
            raise ValueError("Prior native output changed during revision preparation")
        target = workspace / name
        if target.exists():
            raise ValueError("Revision would overwrite a supplied input asset")
        target.write_bytes(data)
