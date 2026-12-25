"""Scoped extension adapter to the canonical Selector authoring owners."""
from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from hashlib import sha256
import uuid

import numpy as np

from screen_selector.cv.extension_policy import panel_context
from screen_selector.selector.application.canvas.source_snapshot import CanvasFrameSource
from screen_selector.selector.application.element_commands import ElementCommandService
from screen_selector.selector.application.region_proposals import CanvasRegionProposalService
from utils.qt_threading import require_qt_gui_thread


class AuthoringScope:
    """Shared admission, never a second owner of project state."""
    def __init__(self, panel, guard):
        self.panel = panel
        self.guard = guard
        self.context = panel_context(panel)
        self._canvas = self.canvas

    def admit(self, *, mutation=False):
        if not require_qt_gui_thread("mode_plugins.authoring"):
            raise RuntimeError("extension_authoring_requires_gui_thread")
        self.guard()
        if panel_context(self.panel) != self.context:
            raise RuntimeError("extension_context_inactive")
        if self.canvas is not self._canvas:
            raise RuntimeError("extension_authoring_owner_changed")
        if mutation:
            jobs = getattr(getattr(self.panel, "context_ports", None), "jobs", None)
            if bool(getattr(jobs, "is_running", False)):
                raise RuntimeError("extension_authoring_operation_active")
            blocker = getattr(getattr(self.panel, "extension_host", None), "transition_blocker", None)
            reason = blocker() if callable(blocker) else None
            if reason:
                raise RuntimeError(reason)

    @property
    def canvas(self):
        canvas = getattr(getattr(self.panel, "mw", None), "canvas_controller", None)
        if canvas is None:
            raise ValueError("selector_authoring_owner_unavailable")
        return canvas

    def project_identity(self):
        manager = getattr(self.canvas, "data_manager", None)
        identity = getattr(manager, "current_project_id", None)
        if not isinstance(identity, str) or not identity:
            raise ValueError("selector_authoring_project_identity_unavailable")
        return identity, id(self.canvas), id(manager)


class SelectorAuthoringService:
    """Regions use the same reviewed transaction and history as Canvas tools."""
    LIMIT = 8

    def __init__(self, panel, *, guard):
        self.scope = AuthoringScope(panel, guard)
        self.source = CanvasFrameSource(self.scope.canvas)
        self.commands = ElementCommandService(self.scope.canvas)
        self.regions = CanvasRegionProposalService(
            self.scope.canvas, source=self.source, element_commands=self.commands,
        )
        self._snapshots = OrderedDict()
        self._previews = OrderedDict()

    def capture(self):
        self.scope.admit()
        identity = self.scope.project_identity()
        frame = self.source.freeze()
        snapshot_id = "extension-frame-" + uuid.uuid4().hex
        reference = {"id": snapshot_id, "width": frame.width, "height": frame.height,
                     "sha256": sha256(frame.rgba).hexdigest(), "source": deepcopy(frame.provenance)}
        self._snapshots[snapshot_id] = (identity, reference, self.commands.capture_turn_revision())
        while len(self._snapshots) > self.LIMIT:
            self._snapshots.popitem(last=False)
        image = np.frombuffer(frame.rgba, dtype=np.uint8).reshape(frame.height, frame.width, 4)[:, :, 2::-1].copy()
        image.setflags(write=False)
        return {"snapshot_id": snapshot_id, "project_id": identity[0],
                "width": frame.width, "height": frame.height, "source": deepcopy(frame.provenance),
                "sha256": reference["sha256"], **self.regions.describe(),
                "image": image, "coordinates": "source_image_px"}

    def preview_regions(self, snapshot_id, regions):
        self.scope.admit(mutation=True)
        captured = self._snapshots.get(snapshot_id)
        if captured is None:
            raise ValueError("extension_authoring_snapshot_expired")
        identity, reference, revision = captured
        if identity != self.scope.project_identity():
            raise RuntimeError("extension_authoring_project_changed")
        self.commands.require_turn_revision(revision)
        arguments = deepcopy(regions)
        token, preview = self.regions.prepare(reference, arguments)
        self._previews[token] = (identity, snapshot_id, arguments)
        while len(self._previews) > self.LIMIT:
            expired, _ = self._previews.popitem(last=False)
            self.regions.discard(expired)
        return {**preview, "token": token}

    def is_current(self, snapshot_id):
        """Check provenance/revisions without copying or hashing pixels."""
        self.scope.admit()
        captured = self._snapshots.get(snapshot_id)
        if captured is None:
            return False
        identity, reference, revision = captured
        try:
            if identity != self.scope.project_identity():
                return False
            self.source.require_current(reference["source"])
            self.commands.require_turn_revision(revision)
        except (ValueError, RuntimeError):
            return False
        return True

    def apply_regions(self, token):
        self.scope.admit(mutation=True)
        plan = self._previews.pop(token, None)
        if plan is None:
            raise ValueError("extension_authoring_preview_expired")
        identity, snapshot_id, arguments = plan
        if identity != self.scope.project_identity():
            self.regions.discard(token)
            raise RuntimeError("extension_authoring_project_changed")
        return self.regions.apply(token, snapshot_id, arguments)

    def discard(self, token):
        self.scope.admit()
        self._previews.pop(token, None)
        self.regions.discard(token)
