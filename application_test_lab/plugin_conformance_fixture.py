"""Emit a passive source-free fixture into a fresh external disposable folder."""
from __future__ import annotations

import ast
from hashlib import sha256
import json
from pathlib import Path
import shutil
import struct
from uuid import uuid4
import zlib

SOURCE = Path(__file__).parent / "fixtures" / "plugin_conformance"
FORMAT = "screph.conformance-fixture.v1"
_IMPORTS = frozenset({"hashlib", "json", "pathlib", "time", "PySide6.QtCore",
    "PySide6.QtGui", "PySide6.QtWidgets", "application_plugins.api", "mode_plugins.api", "mode_plugins.jobs"})


def audit_source_free(root=SOURCE):
    """AST only: never import fixture factories or owner implementation modules."""
    imports, files = set(), []
    for source in sorted(Path(root).rglob("*.py")):
        if "__pycache__" in source.parts:
            continue
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        files.append(str(source.relative_to(root)))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    if node.level != 1 or node.module not in {"common", "capabilities", "data"}:
                        raise ValueError("fixture_relative_import_unapproved")
                    continue
                names = [node.module]
            else:
                names = []
            for name in names:
                if name not in _IMPORTS:
                    raise ValueError("fixture_import_unapproved:" + str(name))
                imports.add(name)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"eval", "exec", "compile", "__import__"}:
                raise ValueError("fixture_dynamic_code_forbidden")
            if isinstance(node, ast.Attribute) and node.attr in {"allWidgets", "topLevelWidgets", "activeWindow", "findChildren", "sys", "subprocess"}:
                raise ValueError("fixture_global_access_forbidden:" + node.attr)
    return {"files": files, "imports": sorted(imports), "owner_implementations_imported": False}


def _plain_path(path):
    candidate = Path(path).expanduser().absolute()
    for part in (candidate, *candidate.parents):
        if part.is_symlink() or (hasattr(part, "is_junction") and part.is_junction()):
            raise ValueError("fixture_link_path_forbidden")
        if (part / ".git").exists():
            raise ValueError("fixture_destination_must_be_outside_git")
    return candidate


def _pixels():
    return bytes(component for y in range(48) for x in range(64)
                 for component in (x * 4, y * 5, (x + y) * 2, 255))


def _png(rgba):
    def chunk(kind, payload):
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload) & 0xffffffff)
    scanlines = b"".join(b"\0" + rgba[y * 256:(y + 1) * 256] for y in range(48))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 64, 48, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(scanlines)) + chunk(b"IEND", b"")


def emit_fixture(destination=None, *, project_id=None, bindings=None):
    """Create only; never connect, import plugins, open UI or submit a task.

    project_id must identify a caller-owned disposable Selector project. If it
    is absent, mutation buttons explicitly report unavailable.
    """
    if project_id is not None and (not isinstance(project_id, str) or not project_id or len(project_id) > 256):
        raise ValueError("fixture_project_identity_invalid")
    bindings = {} if bindings is None else dict(bindings)
    if (set(bindings) - {"capture_timeline_id", "learning_draft_id"}
            or any(not isinstance(value, str) or not value or len(value) > 256 for value in bindings.values())):
        raise ValueError("fixture_data_bindings_invalid")
    audit = audit_source_free()
    identity = uuid4().hex
    root = _plain_path(destination or (Path.home() / "ScrephPlugins" / ("lab-conformance-" + identity)))
    root.parent.mkdir(parents=True, exist_ok=True)
    expected_parent = root.parent.resolve(strict=True)
    root.mkdir(exist_ok=False)
    try:
        for source in sorted(SOURCE.rglob("*")):
            if not source.is_file() or "__pycache__" in source.parts or source.suffix == ".pyc":
                continue
            if source.is_symlink():
                raise ValueError("fixture_source_link_forbidden")
            target = root / source.relative_to(SOURCE)
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as output:
                output.write(source.read_bytes())
        rgba = _pixels()
        (root / "source.png").write_bytes(_png(rgba))
        (root / "workspace").mkdir()
        (root / "workspace" / "probe.txt").write_text("Disposable conformance probe.\n", encoding="utf-8")
        (root / "package").mkdir()
        (root / "package" / "README.md").write_text("# Disposable conformance package\nNo program or model is run.\n", encoding="utf-8")
        marker = {"format": "screph.conformance-owner.v1", "root": str(root.resolve()),
                  "fixture_id": identity, "project_id": project_id, "source_rgba_sha256": sha256(rgba).hexdigest(), "bindings": bindings}
        (root / ".conformance-owner.json").write_text(json.dumps(marker, indent=2) + "\n", encoding="utf-8")
        hashes = {file.relative_to(root).as_posix(): sha256(file.read_bytes()).hexdigest()
                  for file in sorted(root.rglob("*")) if file.is_file()}
        receipt = {"format": FORMAT, "path": str(root.resolve()), "plugin_id": "lab.conformance",
                   "fixture_id": identity, "manifest_sha256": hashes["screph-plugin.json"],
                   "files": hashes, "source_free": audit, "connected": False,
                   "workspace": str(root / "workspace"), "source_image": str(root / "source.png"),
                   "project_id": project_id}
        (root / "fixture-receipt.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        verify_fixture(root)
        return receipt
    except Exception:
        # Remove only the freshly reserved directory, never a substituted link.
        if (root.resolve().parent == expected_parent and not root.is_symlink()
                and not (hasattr(root, "is_junction") and root.is_junction())):
            shutil.rmtree(root)
        raise


def verify_fixture(path, *, allow_owned_changes=False):
    root = _plain_path(path).resolve(strict=True)
    source = root / "fixture-receipt.json"
    if source.is_symlink() or source.stat().st_size > 128000:
        raise ValueError("fixture_receipt_invalid")
    receipt = json.loads(source.read_text(encoding="utf-8"))
    if receipt.get("format") != FORMAT or receipt.get("path") != str(root):
        raise ValueError("fixture_receipt_identity_mismatch")
    for relative, digest in receipt["files"].items():
        member = Path(relative)
        if member.is_absolute() or ".." in member.parts:
            raise ValueError("fixture_receipt_member_invalid")
        target = _plain_path(root / member)
        if not target.resolve().is_relative_to(root):
            raise ValueError("fixture_receipt_member_invalid")
        if allow_owned_changes and relative == "workspace/probe.txt":
            if not target.is_file():
                raise ValueError("fixture_owned_probe_missing")
            continue
        if sha256(target.read_bytes()).hexdigest() != digest:
            raise ValueError("fixture_content_changed:" + relative)
    if receipt["manifest_sha256"] != receipt["files"]["screph-plugin.json"]:
        raise ValueError("fixture_manifest_digest_mismatch")
    audit_source_free(root / "conformance_plugin")
    return receipt


def bind_fixture_data(path, *, expected_receipt_sha256, project_id, capture_timeline_id, learning_draft_id):
    """Rebind only owned fixture metadata after an explicit Lab bootstrap.

    Manifest and Python hashes remain unchanged. Caller retains the original
    receipt bytes as evidence; the returned new digest is used by later phases.
    """
    root = _plain_path(path).resolve(strict=True)
    receipt_path, marker_path = root / "fixture-receipt.json", root / ".conformance-owner.json"
    with receipt_path.open("rb") as stream:
        original = stream.read(128001)
    if len(original) > 128000 or sha256(original).hexdigest() != expected_receipt_sha256:
        raise ValueError("fixture_rebind_receipt_changed")
    if any(not isinstance(value, str) or not value or len(value) > 256
           for value in (project_id, capture_timeline_id, learning_draft_id)):
        raise ValueError("fixture_data_bindings_invalid")
    receipt = verify_fixture(root, allow_owned_changes=True)
    marker = json.loads(marker_path.read_text(encoding="utf-8"))
    marker.update(project_id=project_id, bindings={"capture_timeline_id": capture_timeline_id,
                                                 "learning_draft_id": learning_draft_id})
    marker_raw = (json.dumps(marker, indent=2) + "\n").encode("utf-8")
    receipt = {**receipt, "files": {**receipt["files"], ".conformance-owner.json": sha256(marker_raw).hexdigest()},
               "project_id": project_id, "previous_receipt_sha256": expected_receipt_sha256}
    receipt_raw = (json.dumps(receipt, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    temporary = []
    try:
        for target, raw in ((marker_path, marker_raw), (receipt_path, receipt_raw)):
            staged = root / (".conformance-bind-" + uuid4().hex + ".tmp")
            temporary.append(staged)
            with staged.open("xb") as output:
                output.write(raw)
            staged.replace(target)
    finally:
        for staged in temporary:
            staged.unlink(missing_ok=True)
    verify_fixture(root, allow_owned_changes=True)
    return {"receipt": receipt, "previous_receipt_bytes": original,
            "receipt_sha256": sha256(receipt_raw).hexdigest(), "manifest_unchanged": True}


__all__ = ["emit_fixture", "verify_fixture", "audit_source_free", "bind_fixture_data"]
