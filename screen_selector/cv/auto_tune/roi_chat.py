"""Volatile CV authority for a chat bound to one ROI, independent of selection.

The common Agent owns conversation, transport and consent. This owner supplies
frozen pixels and previews, then uses the existing background CV publication.
Neither conversation IDs nor restored history are authority to modify a ROI.
"""

from dataclasses import asdict, replace
from hashlib import sha256
import json
from types import SimpleNamespace
from uuid import uuid4
from weakref import WeakSet

from PySide6.QtCore import QCoreApplication, QObject

from screen_selector.selector.application.background_cv_target import (
    element_processing_identity, validate_background_target,
)
from .background_capture import capture_background_input
from .background_contracts import canonical_json
from .background_request import build_background_request


class ROIChatTarget(QObject):
    """One window's bounded, nonpersistent image and CV request owner."""

    def __init__(self, panel, *, capture=capture_background_input):
        super().__init__(panel)
        self.panel = panel
        self.owner = panel.background_auto_tune
        self._capture = capture
        self._closed = False
        self._leases = {}
        self._previews = {}
        self._applied = {}
        self._frozen = self._capture_selected()
        registry = getattr(panel, "_roi_chat_targets", None)
        if registry is None:
            registry = panel._roi_chat_targets = WeakSet()
        self._registry = registry
        try:
            self._require_image_budget(self._frozen)
        except ValueError:
            self._frozen = None
            self._closed = True
            self.deleteLater()
            raise
        registry.add(self)
        self._element_uuid = self._frozen.target.element_uuid
        manager = getattr(panel.mw.canvas_controller, "data_manager", None)
        project_id = str(getattr(manager, "current_project_id", "") or "")
        self._project_key = project_id or sha256(canonical_json([
            self._frozen.target.project_ref, self._frozen.target.session_path,
            self._frozen.target.project_generation,
        ]).encode()).hexdigest()
        self.owner.completed.connect(self._completed)

    def _capture_selected(self):
        return self._capture(self.panel, allow_no_processing=True, agent_authoring=True)

    @property
    def identity(self):
        self._require_open()
        target, snapshot = self._frozen.target, self._frozen.input_snapshot
        return {"project_key": self._project_key, "element_id": target.element_id,
                "element_uuid": target.element_uuid, "source_ref": target.context.source_ref,
                "source_revision": snapshot.source_revision, "roi": list(snapshot.rect),
                "coordinate_space": "source_image_px"}

    @property
    def image(self):
        self.validate()
        return self._frozen.input_snapshot.image

    @property
    def busy(self):
        return any(self.owner.status(key) is not None and self.owner.status(key).state
                   not in {"completed", "failed", "cancelled", "stale"}
                   for key in self._leases)

    @staticmethod
    def _image_bytes(frozen):
        return (frozen.canonical_image.sizeInBytes() + frozen.analysis_image.nbytes
                + frozen.request_image.nbytes + frozen.input_snapshot.image.nbytes)

    @property
    def retained_image_bytes(self):
        return self._image_bytes(self._frozen) if self._frozen is not None else 0

    def _require_image_budget(self, frozen):
        retained = sum(target.retained_image_bytes for target in self._registry if target is not self)
        if retained + self._image_bytes(frozen) > 256 * 1024 * 1024:
            raise ValueError(QCoreApplication.translate(
                "CVROIChat", "Открытые чаты обработки держат слишком много изображений. "
                "Закройте один из них и повторите."))

    def _require_open(self):
        if self._closed:
            raise ValueError("CV chat target is closed")

    def validate(self):
        self._require_open()
        return validate_background_target(self.panel.mw, self._frozen.target)

    def refresh(self):
        """Read current settings only when this exact ROI is selected."""
        self._require_open()
        selected = self.panel.mw.canvas_controller.selection_subject
        if str(getattr(selected, "id", "")) != self._frozen.target.element_id or self.busy:
            self.validate()
            return
        element = self.panel.mw.selection_manager.get_element_by_id(self._frozen.target.element_id)
        if element is None or element.uuid_val != self._element_uuid:
            raise ValueError("target_removed_or_replaced")
        # A loaded/replaced project cannot revive this window's authority.
        from screen_selector.selector.application.background_cv_target import project_identity
        if project_identity(self.panel.mw) != (self._frozen.target.project_generation,
                self._frozen.target.project_ref, self._frozen.target.session_path):
            raise ValueError("project_or_session_changed")
        fresh = self._capture_selected()
        if fresh.target.element_uuid != self._element_uuid:
            raise ValueError("CV chat target changed during admission")
        self._require_image_budget(fresh)
        self._frozen = fresh

    def begin_turn(self):
        self.validate()
        if self.busy:
            raise ValueError("CV chat target has an unfinished request")
        target = replace(self._frozen.target, request_id=uuid4().hex)
        frozen = replace(self._frozen, target=target)
        request_id = self.owner.admit_frozen(frozen)
        self._leases[request_id] = frozen
        # Keep a small amount of status history; tokens never survive a turn.
        while len(self._leases) > 8:
            self._leases.pop(next(iter(self._leases)))
        self._previews.clear()
        return request_id

    def _lease(self, request_id):
        self._require_open()
        frozen = self._leases.get(request_id)
        if frozen is None:
            raise ValueError("CV request does not belong to this chat")
        state = self.owner.status(request_id)
        if state is None or state.state in {"completed", "failed", "cancelled", "stale"}:
            raise ValueError("CV request is no longer active")
        validate_background_target(self.panel.mw, frozen.target)
        return frozen

    def describe(self, request_id, *, method=None):
        frozen = self._lease(request_id)
        if method is not None and (not isinstance(method, str) or method not in frozen.schemas):
            raise ValueError("Use an exact admitted operation name")
        operations = []
        for key, schema in frozen.schemas.items():
            if method is None:
                operations.append({"method": key, "parameter_count": len(schema)})
                continue
            if key != method:
                continue
            parameters = [{"name": p.name, "label": p.label, "kind": p.kind,
                           "default": p.default, "min": p.min_value, "max": p.max_value,
                           "step": p.step, "choices": [c.value for c in p.choices],
                           "help": p.help} for p in schema]
            operations.append({"method": key, "parameters": parameters})
        return {"job_id": request_id, "target": self.identity, "mode": frozen.mode,
                "current_params": json.loads(frozen.params_json), "operations": operations}

    def prepare(self, request_id, method, params):
        frozen = self._lease(request_id)
        if self.owner.status(request_id).state != "awaiting_description":
            raise ValueError("CV request has already been submitted")
        if method not in frozen.schemas or not isinstance(params, dict):
            raise ValueError("Use an admitted operation and its parameter object")
        if len(canonical_json(params).encode()) > 65536:
            raise ValueError("CV parameters exceed 64 KiB")
        allowed = {p.name for p in frozen.schemas[method]}
        if set(params) - allowed:
            raise ValueError("Unknown CV parameters: " + ", ".join(sorted(set(params) - allowed)))
        supplied = params or json.loads(frozen.defaults_json)[method]
        request = build_background_request(frozen, SimpleNamespace(suggested_mode=method, params=supplied),
                                           preserve_output_mode=False)
        payload = {"job_id": request_id, "target": self.identity, "method": method,
                   "params": json.loads(request.params_json),
                   "execution_recipe_hash": request.execution_recipe_hash}
        self._previews.clear()
        token = uuid4().hex
        self._previews[token] = (request_id, request)
        return token, payload

    def discard(self, preview_token):
        self._previews.pop(preview_token, None)

    def apply(self, preview_token):
        self._require_open()
        pending = self._previews.pop(preview_token, None)
        if pending is None:
            raise ValueError("CV preview expired or belongs to another chat")
        request_id, request = pending
        self._lease(request_id)
        self._applied[request_id] = request
        self.owner.submit_prepared(request_id, request)
        return self.status(request_id)

    def status(self, request_id):
        self._require_open()
        if request_id not in self._leases:
            raise ValueError("CV request does not belong to this chat")
        state = self.owner.status(request_id)
        if state is None:
            raise ValueError("CV request status expired")
        return {"job_id": request_id, "state": state.state, "element_id": state.element_id,
                "message": state.message, "receipt": asdict(state.receipt) if state.receipt else None}

    def cancel(self, request_id):
        self._require_open()
        if request_id not in self._leases:
            raise ValueError("CV request does not belong to this chat")
        self.owner.cancel(request_id)
        self._previews = {key: item for key, item in self._previews.items() if item[0] != request_id}
        return self.status(request_id)

    def _completed(self, receipt):
        request = self._applied.pop(receipt.request_id, None)
        frozen = self._leases.get(receipt.request_id)
        if receipt.request_id in self._leases:
            # Terminal status is kept by the shared owner; release old images.
            self._leases[receipt.request_id] = None
        if self._closed or request is None or not receipt.accepted:
            return
        if frozen is None:
            return
        element = self.panel.mw.selection_manager.get_element_by_id(receipt.element_id)
        if element is None or element.uuid_val != receipt.element_uuid:
            return
        # Only the exact accepted publication may advance this snapshot.
        if receipt.execution_recipe_hash != request.execution_recipe_hash:
            return
        target = replace(frozen.target, binding_before_json=element_processing_identity(element),
                         editor_before_json=canonical_json({"mode": request.mode,
                             "ui_mode": "single_method", "params": json.loads(request.params_json)}))
        self._frozen = replace(frozen, target=target, mode=request.mode, params_json=request.params_json)

    def close(self):
        if self._closed:
            return
        self._closed = True
        for request_id in self._leases:
            self.owner.cancel(request_id, "closed")
        self._previews.clear()
        self._applied.clear()
        self._leases.clear()
        self._frozen = None
        self._registry.discard(self)
        self.owner.completed.disconnect(self._completed)
