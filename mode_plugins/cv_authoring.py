"""Public extension facade over the CV draft mutation and recipe owners."""
from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from dataclasses import asdict
import json
import uuid

from .authoring import AuthoringScope
from screen_selector.cv.extension_policy import panel_policy, require_step_types
from screen_selector.cv.methods.core.registry import get_pipeline_methods
from screen_selector.cv.pipeline.compiler import compile_pipeline_spec
from screen_selector.cv.pipeline.models import (
    PipelineSpec, deserialize_pipeline_spec_strict, pipeline_spec_semantic_digest,
    serialize_pipeline_spec,
)
from screen_selector.cv.panel.constants import (
    UI_MODE_PIPELINE_LINEAR, find_algo_mode_index, get_current_algo_ui_mode,
    set_current_algo_ui_mode,
)
from screen_selector.cv.panel.params import explicit_parameter_edit


def _json_copy(payload):
    encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False)
    if len(encoded.encode("utf-8")) > 512 * 1024:
        raise ValueError("extension_pipeline_payload_too_large")
    return json.loads(encoded)


class CVAuthoringService:
    """Applying a reviewed draft never submits a processing job."""
    LIMIT = 8

    def __init__(self, panel, *, guard):
        self.scope = AuthoringScope(panel, guard)
        self._previews = OrderedDict()

    def _editor(self):
        editor = getattr(self.scope.panel, "pipeline_editor", None)
        if editor is None or not callable(getattr(editor, "apply_spec_transition", None)):
            raise ValueError("extension_pipeline_owner_unavailable")
        return editor

    def catalog(self):
        self.scope.admit()
        policy = panel_policy(self.scope.panel)
        return tuple({
            "step_type": method.step_type,
            "title": str(method.display_name or method.name),
            "parameters": _json_copy([asdict(param) for param in method.get_params_schema(self.scope.panel)]),
        } for method in get_pipeline_methods(cv_mode=self.scope.context[0])
            if policy.allows(method.step_type))

    def pipeline(self):
        self.scope.admit()
        return _json_copy(serialize_pipeline_spec(self._editor().get_spec()))

    def _candidate(self, payload):
        payload = _json_copy(payload)
        if not isinstance(payload, dict):
            raise ValueError("extension_pipeline_payload_invalid")
        if set(payload).issubset({"steps", "metadata"}):
            if "steps" not in payload:
                raise ValueError("extension_pipeline_steps_required")
            candidate = serialize_pipeline_spec(PipelineSpec(cv_mode=self.scope.context[0]))
            candidate.update(payload)
            # Strict owner decoding validates types, finite params and unique IDs.
            if isinstance(candidate["steps"], list):
                candidate["steps"] = [{"enabled": True, "params": {}, **row}
                                      if isinstance(row, dict) else row for row in candidate["steps"]]
            payload = candidate
        spec = deserialize_pipeline_spec_strict(payload)
        if spec.cv_mode.value != self.scope.context[0]:
            raise ValueError("extension_pipeline_mode_mismatch")
        self._validate(spec)
        return spec

    def _validate(self, spec):
        require_step_types(self.scope.panel, [step.type for step in spec.steps])
        available = {method.step_type for method in get_pipeline_methods(cv_mode=self.scope.context[0])}
        if any(step.type not in available for step in spec.steps):
            raise ValueError("extension_pipeline_method_unavailable")
        compiled = compile_pipeline_spec(spec)
        if not compiled.compatible:
            raise ValueError("extension_pipeline_invalid:" + compiled.issue_code + ":" + compiled.issue_message)

    def preview_pipeline(self, payload):
        self.scope.admit(mutation=True)
        candidate = self._candidate(payload)
        editor = self._editor()
        previous = editor.get_spec()
        token = uuid.uuid4().hex
        generation = editor.get_pipeline_authority_generation()
        proposed = _json_copy(serialize_pipeline_spec(candidate))
        previous_payload = _json_copy(serialize_pipeline_spec(previous))
        self._previews[token] = (self.scope.project_identity(), editor, previous_payload,
                                 pipeline_spec_semantic_digest(previous), generation, proposed)
        while len(self._previews) > self.LIMIT:
            self._previews.popitem(last=False)
        return {"token": token, "pipeline": deepcopy(proposed), "previous_pipeline": previous_payload,
                "executed": False}

    def apply_pipeline(self, token):
        self.scope.admit(mutation=True)
        plan = self._previews.pop(token, None)
        if plan is None:
            raise ValueError("extension_pipeline_preview_expired")
        identity, editor, previous, digest, generation, proposed = plan
        if identity != self.scope.project_identity() or editor is not self._editor():
            raise RuntimeError("extension_pipeline_owner_changed")
        candidate = self._candidate(proposed)
        mode_box = getattr(self.scope.panel, "mode_box", None)
        if mode_box is None or find_algo_mode_index(mode_box, UI_MODE_PIPELINE_LINEAR) < 0:
            raise ValueError("extension_pipeline_activation_unavailable")
        # Both the editor's changed signal and mode activation normally request
        # automatic processing. A reviewed draft transaction has no run effect.
        with explicit_parameter_edit(self.scope.panel):
            outcome = editor.apply_spec_transition(
                candidate, expected_spec_id=previous["spec_id"], expected_revision=previous["revision"],
                expected_semantic_digest=digest, expected_authority_generation=generation,
                mutation_operation="extension_apply_pipeline",
            )
            if not set_current_algo_ui_mode(self.scope.panel, UI_MODE_PIPELINE_LINEAR):
                raise RuntimeError("extension_pipeline_activation_failed")
            if get_current_algo_ui_mode(self.scope.panel) != UI_MODE_PIPELINE_LINEAR:
                raise RuntimeError("extension_pipeline_activation_failed")
        return {"pipeline": self.pipeline(), "changed": bool(outcome.changed), "executed": False,
                "activated": True, "processing_mode": UI_MODE_PIPELINE_LINEAR}

    def publish_pipeline(self, name, *, overwrite=False):
        self.scope.admit(mutation=True)
        self._validate(self._editor().get_spec())
        recipe = self.scope.panel.context_ports.recipe
        return recipe.publish_linear_artifact(
            panel=self.scope.panel, artifact_name=name, overwrite=bool(overwrite),
        ).to_dict()

    def discard(self, token):
        self.scope.admit()
        self._previews.pop(token, None)
