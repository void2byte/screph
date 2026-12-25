"""Typed local document admission for application control, without file dialogs.

Transport owns task exclusion. Selector owns the current revision, unsaved state,
source publication and transactional project replacement. A failed publication
after dispatch is reported as failed/possibly committed, never safe to retry.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
import re

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QThread
from PySide6.QtGui import QImage, QImageReader

from .element_commands import ElementCommandService
from ..domain.image_coordinates import CanvasImageContext
from ..domain.image_source import CanvasImageSource
from ..persistence.source_material_identity import image_identity


MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_IMAGE_PIXELS = 32 * 1024 * 1024


@dataclass(frozen=True)
class DocumentFile:
    """A file which was read and checked before the Selector document is touched."""

    path: Path
    kind: str
    sha256: str
    image: QImage | None = None  # RGBA8888 pixels of an image file
    image_sha256: str = ""


def _file_to_open(path: str) -> Path:
    target = Path(path).resolve(strict=True)
    if not target.is_file() or target.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("document.file_invalid_or_too_large")
    return target


def read_document_file(path: str, kind: str, sha256: str) -> DocumentFile:
    """Any thread: read the file, compare it with ``sha256`` and decode an image."""
    target = _file_to_open(path)
    with target.open("rb") as stream:
        raw = stream.read(MAX_FILE_BYTES + 1)
    if len(raw) > MAX_FILE_BYTES or hashlib.sha256(raw).hexdigest() != sha256:
        raise ValueError("document.content_changed")
    if kind == "project":
        return DocumentFile(target, kind, sha256)
    pixels = _decode_image(raw).convertToFormat(QImage.Format.Format_RGBA8888)
    pixels.setDevicePixelRatio(1.0)
    return DocumentFile(target, kind, sha256, pixels, image_identity(pixels))


def _decode_image(raw):
    buffer = QBuffer()
    buffer.setData(QByteArray(raw))
    if not buffer.open(QIODevice.OpenModeFlag.ReadOnly):
        raise ValueError("document.image_buffer_unavailable")
    reader = QImageReader(buffer)
    reader.setAutoTransform(False)  # Saved screen coordinates are raw pixels.
    size = reader.size()
    if (not size.isValid() or size.width() * size.height() > MAX_IMAGE_PIXELS):
        raise ValueError("document.image_size_invalid")
    image = reader.read()
    if image.isNull():
        raise ValueError("document.image_decode_failed")
    return image


class DocumentAccess:
    """One Selector owner, used only on its GUI thread."""

    def __init__(self, selector_window):
        self.window = selector_window
        self.canvas = selector_window.canvas_controller
        self.commands = ElementCommandService(self.canvas)

    def _require_thread(self):
        if QThread.currentThread() != self.canvas.thread():
            raise RuntimeError("document.gui_thread_required")

    def inspect(self) -> dict:
        self._require_thread()
        history = self.window.project_undo_service
        source = self.canvas.image_source
        return {
            "revision": self.commands.capture_turn_revision().digest,
            "project_path": str(self.canvas.current_project_file_path or ""),
            "project_id": str(self.canvas.data_manager.current_project_id or ""),
            "project_generation": history.project_generation,
            "dirty": bool(not history.is_clean or self.window.unsaved_changes),
            "quarantined": history.is_quarantined,
            "source_revision": self.canvas.source_revision,
            "source": ({"ref": source.source_ref,
                        "sha256": source.context.source_image_sha256,
                        "width": source.width, "height": source.height,
                        "mode": source.context.metadata.get("source_mode", "")}
                       if source is not None else None),
            "element_count": len(self.canvas.elements_cache),
            "feature_count": len(self.canvas.features_cache),
            "edge_count": len(self.canvas.edges_map),
        }

    def new(self, expected_revision: str, *, check_current=None) -> dict:
        """Synchronous owner operation; callers must queue it outside transport.

        check_current revokes transport/session authority; the document guard
        also runs after modal decisions and Save, never rebasing stale approval.
        """
        from . import project_lifecycle_service as lifecycle
        self._require_thread()
        if not isinstance(expected_revision, str) or re.fullmatch(r"[0-9a-f]{64}", expected_revision) is None:
            raise ValueError("document.invalid_revision")
        before = self.inspect()
        if before["revision"] != expected_revision:
            return self._blocked("document.stale", before)
        if before["quarantined"]:
            return self._blocked("document.quarantined", before)

        def guard():
            if check_current is not None:
                try:
                    check_current()
                except ValueError as exc:
                    raise lifecycle.NewProjectAdmissionError(str(exc)) from exc
            if self.inspect() != before:
                raise lifecycle.NewProjectAdmissionError("document.stale")
            try:
                self.canvas.require_project_load_admission(before["project_path"])
            except RuntimeError as exc:
                raise lifecycle.NewProjectAdmissionError("document.owner_blocked") from exc
        try:
            result = lifecycle.initiate_new_project(self.window.action_handler, check_current=guard)
        except Exception as exc:
            return {"status": "failed", "kind": "new_project", "committed": None,
                    "error_code": "document.new_project_failed", "error_type": type(exc).__name__,
                    "requires_new_task": True}
        try:
            after = self.inspect()
        except Exception as exc:
            return {"status": "failed", "kind": "new_project", "committed": result.committed,
                    "error_code": "document.readback_failed", "error_type": type(exc).__name__,
                    "requires_new_task": result.reset_started}
        if result.status != "applied":
            return {"status": result.status, "kind": "new_project", "committed": result.committed,
                    "error_code": result.error_code, "document": after,
                    "requires_new_task": result.reset_started}
        if after == before:
            return {"status": "noop", "kind": "new_project", "committed": False,
                    "document": after, "requires_new_task": False}
        if (not after["project_id"] or after["project_id"] == before["project_id"]
                or after["project_generation"] <= before["project_generation"]
                or after["source"] is not None or after["project_path"] or after["dirty"]
                or after["quarantined"] or after["element_count"] or after["feature_count"]
                or after["edge_count"] or lifecycle.project_has_content(self.window)):
            return {"status": "failed", "kind": "new_project", "committed": None,
                    "error_code": "document.new_project_readback_failed", "document": after,
                    "requires_new_task": True}
        return {"status": "applied", "kind": "new_project", "committed": True,
                "document": after, "requires_new_task": True}

    def save_refusal(self) -> str:
        """Why the current project cannot be saved in place; empty when it can."""
        from . import project_save_flow_service as save_flow
        self._require_thread()
        handler = getattr(self.window, "action_handler", None)
        if handler is None:
            return "document.save_owner_unavailable"
        if save_flow.current_project_destination(handler) is None:
            # A new project or a recovery autosave needs a name and folder:
            # use a task with project.save_current.
            return "document.save_path_required"
        if not save_flow.has_project_content(handler):
            return "document.save_no_content"
        return ""

    def save(self, expected_revision: str) -> dict:
        """Save the named current project in place, without modal dialogs.

        Synchronous owner operation; callers queue it outside transport. A
        failure after the save started is reported as possibly committed.
        """
        from . import project_save_flow_service as save_flow
        self._require_thread()
        before = self.inspect()
        if before["revision"] != expected_revision:
            return self._blocked("document.stale", before)
        refusal = self.save_refusal()
        if refusal:
            return self._blocked(refusal, before)
        handler = self.window.action_handler
        destination = save_flow.current_project_destination(handler)
        success = save_flow.save_with_current_profile(
            handler, default_project_dir=destination[0], default_project_name=destination[1],
            destination=destination, agent_mode=True, suppress_handoff=True)
        after = self.inspect()
        if not success:
            # The source project may already be published when a later output
            # stage (CV material, result rebuild) fails.
            canonical = bool(getattr(handler, "_agent_save_canonical_committed", False))
            return {"status": "failed", "kind": "save_project",
                    "committed": True if canonical else None, "canonical_committed": canonical,
                    "error_code": "document.save_failed", "document": after}
        if after["dirty"]:
            return {"status": "failed", "kind": "save_project", "committed": None,
                    "error_code": "document.save_readback_dirty", "document": after}
        return {"status": "applied", "kind": "save_project", "committed": True,
                "saved_project_path": after["project_path"], "document": after}

    def open_refusal(self, path: str, kind: str, expected_revision: str, sha256: str) -> dict | None:
        """Why the file cannot replace the current document; None when it can be read and opened."""
        if kind not in {"image", "project"}:
            raise ValueError("document.invalid_kind")
        refusal = self._replacement_refusal(expected_revision)
        if refusal is not None:
            return refusal
        if not isinstance(path, str) or not Path(path).is_absolute():
            raise ValueError("document.absolute_path_required")
        if not isinstance(sha256, str) or re.fullmatch(r"[0-9a-f]{64}", sha256) is None:
            raise ValueError("document.invalid_sha256")
        return self._replacement_refusal(expected_revision, _file_to_open(path))

    def _replacement_refusal(self, expected_revision, target=None):
        before = self.inspect()
        if before["revision"] != expected_revision:
            return self._blocked("document.stale", before)
        if before["dirty"] or before["quarantined"]:
            return self._blocked("document.unsaved_or_quarantined", before)
        if target is not None:
            try:
                self.canvas.require_project_load_admission(str(target))
            except RuntimeError as exc:
                return self._blocked(str(exc), before)
        return None

    def open(self, file: DocumentFile, expected_revision: str) -> dict:
        """Replace the current document with a file read before.

        Synchronous owner operation; callers queue it outside transport. The
        document is checked again: it could change during the reading.
        """
        target, sha256 = file.path, file.sha256
        refusal = self._replacement_refusal(expected_revision, target)
        if refusal is not None:
            return refusal
        if file.kind == "project":
            # The persistence owner validates every project/artifact contract and
            # replaces the old document only after successful preparation.
            result = self.canvas.data_manager.load_annotations(
                str(target), expected_entry_sha256=sha256)
            after = self.inspect()
            return {"status": "applied" if result.committed else "failed",
                    "committed": bool(result.committed),
                    "path": str(target), "file_sha256": sha256,
                    "document": after,
                    "load_report": self.canvas.data_manager.get_current_load_report(),
                    "requires_new_task": bool(result.committed)}
        pixels, digest = file.image, file.image_sha256
        context = CanvasImageContext.from_image_size(
            width=pixels.width(), height=pixels.height(), capture_context={
                "source_screenshot_id": "image_" + digest[:16],
                "source_image_ref": str(target), "source_image_sha256": digest,
                "source_mode": "image_file", "capture_source_type": "image",
                "device_pixel_ratio": 1.0, "capture_origin": {"x": 0, "y": 0},
                "import_file_sha256": sha256,
                "capture_provenance": {"source_type": "image_file", "live": False},
            })
        source = CanvasImageSource.from_qimage(pixels, context=context)
        # Canonical source publication updates all Canvas projections.
        try:
            self.canvas.set_image_source(source)
            self.canvas.data_manager.set_current_capture_context(
                context.to_capture_context(), sync_canvas=False)
            self.window.mark_dirty()
        except Exception as exc:
            return {"status": "failed", "error_code": "document.publication_failed",
                    "error_type": type(exc).__name__,
                    "committed": self.canvas.image_source is source,
                    "document": self.inspect(), "requires_new_task": True}
        after = self.inspect()
        if self.canvas.image_source is not source or after["source"]["sha256"] != digest:
            return {"status": "failed", "error_code": "document.readback_failed",
                    "committed": None, "document": after, "requires_new_task": True}
        return {"status": "applied", "committed": True,
                "path": str(target), "file_sha256": sha256, "document": after,
                "requires_new_task": True}

    @staticmethod
    def _blocked(code, document):
        return {"status": "blocked", "error_code": code,
                "committed": False, "document": document}
