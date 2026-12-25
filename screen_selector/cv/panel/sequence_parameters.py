"""Finite external commands for the Video CV-owned sequence parameter editor."""

import math

from jsonschema import Draft202012Validator
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QCheckBox, QComboBox


class SequenceChoiceControl(QComboBox):
    """Finite provider values with the same value port as numeric controls."""

    def __init__(self, param, parent=None):
        super().__init__(parent)
        self._choices = tuple(param.choices)
        self.retranslate_ui()
        self.set_value(param.default)

    def value(self):
        return self.currentData()

    def set_value(self, value):
        index = self.findData(value)
        if index < 0:
            raise ValueError("sequence_parameter_widget_rejected_value")
        self.setCurrentIndex(index)

    def retranslate_ui(self):
        value = self.currentData()
        blocked = self.blockSignals(True)
        try:
            self.clear()
            for key, label in self._choices:
                self.addItem(QCoreApplication.translate("VideoCvWorkspace", label), key)
            index = self.findData(value)
            if index >= 0:
                self.setCurrentIndex(index)
        finally:
            self.blockSignals(blocked)


def validate_graph_seed_bindings(graph, input_snapshot, source_identity, direction, *, require_provenance=False):
    """Verify authored seed coordinates against the frozen first input frame."""
    first = input_snapshot.entries[-1] if direction == "backward" else input_snapshot.entries[0]
    for node in graph.nodes:
        if not node.enabled or node.node_type != "temporal_tracker" or "seed_bbox" not in node.params:
            continue
        seed = dict(node.metadata.get("sequence_seed") or {})
        if not seed and not require_provenance:
            continue
        if (not seed or seed.get("source_frame_ref") != first.source_frame_ref.to_dict()
                or seed.get("source_identity") != source_identity
                or list(seed.get("seed_bbox", ())) != list(node.params["seed_bbox"])):
            raise ValueError("sequence_graph_seed_source_frame_changed")
        size, box = seed.get("source_size", ()), node.params["seed_bbox"]
        if (len(size) != 2 or any(type(value) is not int or value <= 0 for value in size)
                or len(box) != 4 or any(type(value) not in {int, float} or not math.isfinite(value) for value in box)
                or min(box[:2]) < 0 or min(box[2:]) <= 1
                or box[0] + box[2] > size[0] or box[1] + box[3] > size[1]):
            raise ValueError("sequence_graph_seed_bbox_outside_source")


def configuration_snapshot(host):
    return {"params": dict(host._authored_params_snapshot()),
            "direction": host.sequence_settings_direction(), "stride": host.stride_spin.value(),
            "seed_frame_ref": dict(getattr(host, "_sequence_seed_frame_ref", {}) or {}),
            "seed_source_size": list(getattr(host, "_sequence_seed_source_size", ()) or ())}


def parameter_contract(host):
    descriptor = host._current_descriptor()
    if descriptor is None:
        raise RuntimeError("sequence_provider_unavailable")
    properties = {}
    for param in descriptor.params:
        if param.kind == "choice":
            properties[param.name] = {"type": "string", "enum": [value for value, _ in param.choices]}
            continue
        if param.kind not in {"int", "float", "bool"}:
            continue
        schema = {"type": {"int": "integer", "float": "number", "bool": "boolean"}[param.kind]}
        if param.min_value is not None:
            schema["minimum"] = param.min_value
        if param.max_value is not None:
            schema["maximum"] = param.max_value
        properties[param.name] = schema
    return {"type": "object", "additionalProperties": False, "properties": properties}


def validate_sequence_configuration(host, *, patch=None, seed_bbox=None, seed_frame_ref=None,
                                    seed_source_size=None, direction=None, stride=None, clear_seed=False):
    """Prepare a side-effect-free configuration using the owner's exact rules."""
    handoff = host._sequence_authoring_handoff
    if handoff is None:
        raise RuntimeError("sequence_authoring_binding_required")
    patch = dict(patch or {})
    descriptor = host._current_descriptor()
    if descriptor is None or descriptor.provider_id != handoff.request.provider_id:
        raise RuntimeError("sequence_provider_binding_changed")
    if next(Draft202012Validator(parameter_contract(host)).iter_errors(patch), None) is not None:
        raise ValueError("sequence_parameter_contract_rejected")
    for value in patch.values():
        if isinstance(value, (int, float)) and not isinstance(value, bool) and not math.isfinite(value):
            raise ValueError("sequence_parameter_not_finite")
    if stride is not None and (type(stride) is not int or not 1 <= stride <= 100):
        raise ValueError("sequence_stride_invalid")
    if direction is not None and host.direction_box.findData(direction) < 0:
        raise ValueError("sequence_direction_invalid")
    current = configuration_snapshot(host)
    proposed = {**current["params"], **patch}
    if clear_seed:
        proposed.pop("seed_bbox", None)
        proposed.pop("track_id", None)
    if seed_bbox is not None:
        if not descriptor.requires_seed_bbox:
            raise ValueError("sequence_method_does_not_accept_bbox_seed")
        entries = handoff.input_snapshot.entries
        first = entries[-1] if direction == "backward" or (direction is None and current["direction"] == "backward") else entries[0]
        if first.source_frame_ref.to_dict() != dict(seed_frame_ref or {}):
            raise ValueError("sequence_seed_must_match_first_execution_frame")
        if (not isinstance(seed_source_size, (list, tuple)) or len(seed_source_size) != 2
                or any(type(value) is not int or value <= 0 for value in seed_source_size)):
            raise ValueError("sequence_seed_source_size_required")
        if (not isinstance(seed_bbox, (list, tuple)) or len(seed_bbox) != 4
                or any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) for value in seed_bbox)):
            raise ValueError("sequence_seed_bbox_invalid")
        x, y, width, height = seed_bbox
        if min(x, y) < 0 or min(width, height) <= 1 or x + width > seed_source_size[0] or y + height > seed_source_size[1]:
            raise ValueError("sequence_seed_bbox_outside_source")
        proposed.update(seed_bbox=list(seed_bbox), track_id="track_1")
    # A missing seed is allowed while clearing/restoring a partial draft; all
    # other edits use the exact processor-owned parameter normalizer.
    if not (descriptor.requires_seed_bbox and "seed_bbox" not in proposed):
        normalized = host.controller.provider_registry.normalize_params(descriptor.provider_id, proposed)
        if any(normalized.get(key) != value for key, value in patch.items()):
            raise ValueError("sequence_parameter_requires_normalized_value")
        descriptor.capability.validate_request(
            params=proposed, gap_policy=descriptor.capability.default_gap_policy,
            direction=direction or current["direction"], scope="offline_range")
    return {"before": current, "params": proposed}


def configure_sequence(host, *, patch=None, seed_bbox=None, seed_frame_ref=None,
                       seed_source_size=None, direction=None, stride=None, clear_seed=False):
    """Validate completely before changing controls, then publish their exact state."""
    plan = validate_sequence_configuration(host, patch=patch, seed_bbox=seed_bbox, seed_frame_ref=seed_frame_ref,
        seed_source_size=seed_source_size, direction=direction, stride=stride, clear_seed=clear_seed)
    current, patch = plan["before"], dict(patch or {})
    rollback = {"widgets": {name: host._param_widgets[name].isChecked()
                            if isinstance(host._param_widgets[name], QCheckBox)
                            else host._param_widgets[name].value() for name in patch},
                "seed_bbox": host._seed_bbox, "seed_context_key": host._seed_context_key,
                "seed_frame_ref": current["seed_frame_ref"], "seed_source_size": current["seed_source_size"],
                "selection_context_stale": host._selection_context_stale,
                "seed_label": host.seed_label.text() if host.seed_label is not None else None}
    restoring = host._restoring_parameters
    host._restoring_parameters = True
    try:
        for name, value in patch.items():
            widget = host._param_widgets[name]
            if isinstance(widget, QCheckBox):
                widget.setChecked(value)
            else:
                widget.set_value(value)
                if widget.value() != value:
                    raise ValueError("sequence_parameter_widget_rejected_value")
        if clear_seed:
            host._seed_bbox = None
            host._sequence_seed_frame_ref = {}
            host._sequence_seed_source_size = []
        if seed_bbox is not None:
            host._seed_bbox = list(seed_bbox)
            host._sequence_seed_frame_ref = dict(seed_frame_ref)
            host._sequence_seed_source_size = list(seed_source_size)
            host._seed_context_key = host._current_selection_context_key()
            host._selection_context_stale = False
        if host.seed_label is not None:
            host.seed_label.setText(QCoreApplication.translate("VideoCvWorkspace", "ROI: {0}").format(host._seed_bbox)
                                    if host._seed_bbox else QCoreApplication.translate("VideoCvWorkspace", "ROI не выбрана"))
        if direction is not None:
            host.set_sequence_settings_direction(direction)
        if stride is not None:
            host.stride_spin.setValue(stride)
    except Exception:
        for name, value in rollback["widgets"].items():
            widget = host._param_widgets[name]
            widget.setChecked(value) if isinstance(widget, QCheckBox) else widget.set_value(value)
        host._seed_bbox = rollback["seed_bbox"]
        host._seed_context_key = rollback["seed_context_key"]
        host._sequence_seed_frame_ref = rollback["seed_frame_ref"]
        host._sequence_seed_source_size = rollback["seed_source_size"]
        host._selection_context_stale = rollback["selection_context_stale"]
        host.set_sequence_settings_direction(current["direction"])
        host.stride_spin.setValue(current["stride"])
        if host.seed_label is not None:
            host.seed_label.setText(rollback["seed_label"])
        raise
    finally:
        host._restoring_parameters = restoring
    host._parameters_changed()
    return host.sequence_authoring_state
