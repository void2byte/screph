"""Reviewed reference crops from the currently approved Canvas source only."""
import hashlib

from PySide6.QtCore import QBuffer, QCoreApplication, QIODevice
from PySide6.QtGui import QImage

from ai_agent.contracts import ActionResult, ActionRiskLevel, ActionSpec, ActionStatus
from screen_selector.cv.reference_assets import (
    MAX_BYTES, METHOD_PARAMETERS, PREFIX, artifact_ref, store_for_canvas,
    validate_reference_bytes,
)
from .canvas_crops import validate_crop_box
from .platform_action_previews import PlatformActionPreviewOwner


def cv_reference_image_specs():
    revision = {"type": "string", "pattern": "^[a-f0-9]{64}$"}
    return (ActionSpec(kind="cv.set_reference_image", competence="cv", adapter_key="cv_reference_image",
        title=QCoreApplication.translate("CVReferenceImageAgentAdapter", "Назначить эталонное изображение"),
        summary="Set the current single CV method's template/reference from an approved Canvas image crop. "
                "Save the project first. Read cv.inspect_workflow and canvas.inspect_objects in this turn. "
                "box is [x,y,width,height] in original source pixels, at most 2048 per side. "
                "Writes one immutable project image only after review; the portable reference survives project Save. "
                "Supports Template-Match, Feature-Match, Before-After-Diff and Align-To-Reference only; "
                "does not run CV or change another parameter.",
        risk_level=ActionRiskLevel.MEDIUM, permission_required=True,
        input_schema={"type": "object", "additionalProperties": False,
            "required": ["image_id", "box", "expected_cv_revision", "expected_canvas_revision"],
            "properties": {"image_id": {"type": "string", "pattern": "^canvas-frame-[a-f0-9]{32}$"},
                "box": {"type": "array", "minItems": 4, "maxItems": 4,
                        "items": {"type": "integer", "minimum": 0}},
                "expected_cv_revision": revision, "expected_canvas_revision": revision}}),)


class CVReferenceImageAgentAdapter(PlatformActionPreviewOwner):
    key = "cv_reference_image"
    competence = "cv"

    def __init__(self, canvas, *, cv_adapter, element_commands, frames, check_policy):
        self.canvas, self.cv_adapter = canvas, cv_adapter
        self.commands, self.frames, self.check_policy = element_commands, frames, check_policy
        self._init_action_previews()

    def capture_turn_revision(self):
        return self.commands.capture_turn_revision()

    def require_turn_revision(self, revision):
        self.commands.require_turn_revision(revision)

    def _capture(self, request):
        self.check_policy()
        args = request.input_payload
        revision = self.commands.capture_turn_revision().digest
        snapshot = self.cv_adapter.workflow._snapshot()
        if revision != args["expected_canvas_revision"] or snapshot["revision"] != args["expected_cv_revision"]:
            raise ValueError("cv.reference_stale")
        parameter = METHOD_PARAMETERS.get(snapshot["mode"])
        if parameter is None or snapshot["ui_mode"] != "single_method":
            raise ValueError("cv.reference_method_unsupported")
        panel = self.cv_adapter.cv
        editor = panel.method_params_editor
        if editor.get_mode() != snapshot["mode"]:
            raise ValueError("cv.reference_editor_mismatch")
        reference = self.frames.reference(args["image_id"])
        self.frames.source.require_current(reference["source"])
        frozen = self.frames.source.freeze()
        if (frozen.width != reference["width"] or frozen.height != reference["height"]
                or hashlib.sha256(frozen.rgba).hexdigest() != reference["sha256"]):
            raise ValueError("cv.reference_source_changed")
        validate_crop_box(args["box"], frozen.width, frozen.height)
        x, y, width, height = args["box"]
        image = QImage(frozen.rgba, frozen.width, frozen.height, frozen.width * 4,
                       QImage.Format.Format_RGBA8888).copy(x, y, width, height)
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if not image.save(buffer, "PNG"):
            raise ValueError("cv.reference_encode_failed")
        data = bytes(buffer.data())
        if len(data) > MAX_BYTES:
            raise ValueError("cv.reference_too_large")
        uri = PREFIX + hashlib.sha256(data).hexdigest()
        store = store_for_canvas(self.canvas)
        scope = {"canvas_owner": id(self.canvas), "cv_owner": id(panel), "editor_owner": id(editor),
            "canvas_revision": revision, "cv_revision": snapshot["revision"],
            "image_id": reference["id"], "image_sha256": reference["sha256"],
            "box": list(args["box"]), "mode": snapshot["mode"], "parameter": parameter,
            "reference_uri": uri, "reference_bytes": len(data), "store_root": str(store.root_dir)}
        return scope, editor, store, data

    def _preview_scope(self, request, spec):
        return self._capture(request)[0]

    def _preview_action(self, request, spec):
        scope = self._preview_scope(request, spec)
        return ActionResult(ActionStatus.PREVIEW, spec.kind, spec.competence,
            preview_payload={key: value for key, value in scope.items()
                             if key not in {"canvas_owner", "cv_owner", "editor_owner", "store_root"}},
            requires_confirmation=True,
            message=QCoreApplication.translate("CVReferenceImageAgentAdapter", "Подтвердите эталон из выбранного фрагмента изображения."))

    def _apply_action(self, request, spec):
        scope, editor, store, data = self._capture(request)
        before = dict(editor.get_params())
        uri, parameter = scope["reference_uri"], scope["parameter"]
        ref = artifact_ref(uri)
        if not store.has_artifact(ref):
            store.write_bytes(ref, data, media_type="image/png", file_ext="png", producer="cv.reference.crop")
        validate_reference_bytes(uri, store.read_bytes(ref, max_bytes=MAX_BYTES))
        try:
            from screen_selector.cv.panel.params import explicit_parameter_edit
            with explicit_parameter_edit(self.cv_adapter.cv):
                editor.apply_external_params({parameter: uri})
            after = dict(editor.get_params())
            if after != {**before, parameter: uri}:
                raise RuntimeError("cv.reference_parameter_readback_failed")
        except Exception:
            with explicit_parameter_edit(self.cv_adapter.cv):
                editor.apply_external_params(before)
            raise
        return ActionResult(ActionStatus.APPLIED, spec.kind, spec.competence,
            output_payload={"mode": scope["mode"], "parameter": parameter, "reference_uri": uri,
                "reference_sha256": uri[len(PREFIX):], "source_image_id": scope["image_id"],
                "source_box": scope["box"], "reference_bytes": len(data),
                "cv_revision": self.cv_adapter.workflow._snapshot()["revision"], "verified": True},
            message=QCoreApplication.translate("CVReferenceImageAgentAdapter", "Эталонное изображение назначено и проверено."))
