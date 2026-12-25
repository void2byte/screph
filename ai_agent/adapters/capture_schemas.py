"""Exact argument schemas for the existing Capture application actions."""

from copy import deepcopy

from PySide6.QtCore import QCoreApplication

from ai_agent.contracts import ActionRiskLevel, ActionSpec


def _object(properties=None, required=(), **constraints):
    return {"type": "object", "properties": properties or {}, "required": list(required),
            "additionalProperties": False, **constraints}


def _media_source_schema():
    text = {"type": "string"}
    natural = {"type": "integer", "minimum": 0}
    properties = {key: text for key in (
        "path", "source_path", "label", "description", "asset_id", "asset_revision_id", "clip_id",
        "derived_from_clip_id",
        "sort", "timing_issue")}
    properties.update(kind={"enum": ["image_file", "image_folder", "video_file", "unknown"]},
                      recursive={"type": "boolean"}, enabled={"type": "boolean"},
                      resolved_frame_paths={"type": "array", "items": text})
    properties.update({key: natural for key in (
        "frame_count", "width", "height", "source_start_frame", "segment_frame_count")})
    properties.update({key: {"type": "number", "minimum": 0} for key in ("fps", "duration_seconds")})
    properties["fingerprint"] = _object({
        "algorithm": text, "digest": text, "size_bytes": natural,
        "modified_ns": natural, "verification_level": text})
    properties["frame_timing"] = _object({
        "encoding": {"const": "i64le-zlib-base64-v1"},
        "frame_count": {"type": "integer", "minimum": 1, "maximum": 1_000_000},
        "data": {"type": "string", "maxLength": 24_000_000},
        "source_size_bytes": natural, "source_modified_ns": natural},
        ("encoding", "frame_count", "data"))
    return _object(properties, anyOf=[{"required": ["path"]}, {"required": ["source_path"]}])


def capture_input_schemas() -> dict:
    """Only consumed arguments are exposed; aliases remain router-owned."""
    no_arguments = (
        "explain_state", "explain_source_error", "explain_export_options",
        "summarize_timeline_selection", "explain_frame_statistics", "explain_automation_context",
        "explain_action_cv_artifacts", "explain_action_cv_review_state", "explain_action_cv_llm_artifacts",
        "open_preview", "open_source_manager", "open_automation_context_folder",
        "open_action_cv_artifacts_folder", "open_action_cv_exports_folder",
        "open_action_cv_diagnostics_folder", "open_action_cv_llm_requests_folder",
        "open_action_cv_llm_responses_folder", "send_frames_to_cv", "repair_source",
        "export_repro_bundle", "open_export_folder", "open_action_cv_review",
        "open_action_cv_llm_settings", "clear_frames", "create_action_cv_consumer_request",
        "import_action_cv_project_graph",
    )
    schemas = {"capture." + name: _object() for name in no_arguments}
    text = {"type": "string"}
    frame = {"type": "integer", "minimum": 0}
    metadata = {"label": text, "note": text, "tags": {"type": "array", "items": text}}
    schemas.update({
        "capture.open_capture_settings": _object({"page": text}),
        "capture.export_frames_png": _object({"directory": {"type": "string", "minLength": 1}}, ("directory",)),
        "capture.set_fps": _object({"fps": {"type": "integer", "minimum": 1, "maximum": 60}}, ("fps",)),
        "capture.select_source_draft": _object({
            "source_type": {"enum": ["screen", "camera", "media_files", "video_file", "image_sequence", "stream"]},
            "source_path": text, "source_paths": {"type": ["array", "null"],
                "items": {"anyOf": [text, _media_source_schema()]}}, "stream_url": text,
            "camera_index": {"type": "integer", "minimum": 0},
            "backend": {"enum": ["", "auto", "msmf", "dshow", "ffmpeg", "gstreamer"]},
            "auto_start_stream": {"type": "boolean"}}, minProperties=1),
        "capture.create_timeline_selection": _object({
            "start_frame": frame, "end_frame": frame, "selection_id": text,
            "replace_existing": {"type": "boolean"}, **metadata}, ("start_frame", "end_frame")),
        "capture.edit_timeline_selection": _object({
            "selection_id": {"type": "string", "minLength": 1}, "start_frame": frame,
            "end_frame": frame, **metadata}, ("selection_id",)),
    })
    for name in ("remove_timeline_selection", "focus_timeline_selection"):
        schemas["capture." + name] = _object({"selection_id": {"type": "string", "minLength": 1}}, ("selection_id",))
    return deepcopy(schemas)


def _read_frame_spec() -> ActionSpec:
    natural = {"type": "integer", "minimum": 0}
    text = {"type": "string", "minLength": 1}

    def address(**properties):
        return {"type": "object", "properties": properties, "required": list(properties),
                "additionalProperties": False}

    reference = {"anyOf": [
        {"type": "string", "pattern": "^[^@]+@[^@:]+:[0-9]+$"},
        {"type": "object", "required": ["asset_id", "asset_revision_id", "source_frame_ordinal"],
         "properties": {"asset_id": text, "asset_revision_id": text, "source_frame_ordinal": natural}}]}
    return ActionSpec(
        kind="capture.read_frame", competence="capture", adapter_key="capture", can_apply_directly=True,
        title=QCoreApplication.translate("CaptureAgentAdapter", "Посмотреть кадр таймлайна"),
        summary="Look at any timeline frame without moving the user's playhead, selection, Canvas or playback. "
                "Name it in exactly one way: frame_index (zero-based on the timeline); clip_id with clip_frame "
                "(zero-based inside the clip); or frame_ref, the exact source frame as asset@revision:ordinal "
                "or as a source_frame_ref object. Returns the exact frame_ref, clip, numbers, time, source_size "
                "and the image, reduced to 1024 px on its longer side; transparent places are black. The image needs a "
                "task which a connected agent opened with artifact_consent=true: a chat gives only its attached images. "
                "Otherwise the same facts come without it and image_delivery names what is missing. "
                "agent.capture.frame_saving means the frame is still being written: repeat the call a little later. "
                "No timeline revision is needed.",
        input_schema={"type": "object", "oneOf": [
            address(frame_index=natural), address(clip_id=text, clip_frame=natural), address(frame_ref=reference)]},
    )


def capture_export_specs() -> tuple[ActionSpec, ...]:
    schema = _object({"job_id": {"type": "string", "pattern": "^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$"}}, ("job_id",))
    revision = {"type": "string", "pattern": "^[a-f0-9]{64}$"}
    nonempty = {"type": "string", "minLength": 1}
    group = _object({"group_id": nonempty, "label": nonempty, "branch_element_id": nonempty,
        "member_clip_ids": {"type": "array", "minItems": 1, "uniqueItems": True, "items": nonempty},
        "entry_clip_id": nonempty, "entry_frame_offset": {"type": "integer", "minimum": 0}},
        ("group_id", "label", "branch_element_id", "member_clip_ids", "entry_clip_id", "entry_frame_offset"))
    return (
        ActionSpec(kind="capture.inspect_clip_groups", competence="capture", adapter_key="capture",
            title=QCoreApplication.translate("CaptureAgentAdapter", "Прочитать клипы разделов"),
            summary="Read named clip groups, branch targets and actual member clip/source identities. revision guards set_clip_groups and activate_clip_group. Groups do not replace source clips or frame bindings.",
            input_schema=_object()),
        ActionSpec(kind="capture.set_clip_groups", competence="capture", adapter_key="capture",
            title=QCoreApplication.translate("CaptureAgentAdapter", "Изменить клипы разделов"),
            summary="Replace the complete named clip-group list through Capture project history. Keep groups to retain them; each source clip belongs to at most one group. branch_element_id is the id or key of an element of the current Selector project; the group stores its id. entry_frame_offset is zero-based within entry_clip_id. arrange (default: the timeline setting 'reorder frames when grouping', on by default) also reorders the timeline in the same history step: each group's members become contiguous in group-list and member order, ungrouped clips follow in their relative order. Clip and asset identities, Selector markup and frame-bound records follow their clips.",
            risk_level=ActionRiskLevel.MEDIUM, permission_required=True,
            input_schema=_object({"expected_revision": revision, "clip_groups": {"type": "array", "items": group},
                "arrange": {"type": "boolean"}},
                ("expected_revision", "clip_groups"))),
        ActionSpec(kind="capture.activate_clip_group", competence="capture", adapter_key="capture",
            title=QCoreApplication.translate("CaptureAgentAdapter", "Открыть раздел клипа"),
            summary="Activate a clip group and request its Selector graph branch through the composed navigation port. Does not change the current source frame or start playback.",
            risk_level=ActionRiskLevel.MEDIUM, permission_required=True,
            input_schema=_object({"expected_revision": revision, "group_id": nonempty}, ("expected_revision", "group_id"))),
        ActionSpec(kind="capture.append_image_files", competence="capture", adapter_key="capture",
            title=QCoreApplication.translate("CaptureAgentAdapter", "Добавить изображения в таймлайн"),
            summary="Append image files to the actual committed image-file timeline, preserving existing asset and clip identities. Read capture.inspect_timeline for expected_revision. Focuses the first added image. Folder/video and recorded timelines are unsupported; this does not create semantic clip groups.",
            risk_level=ActionRiskLevel.MEDIUM, permission_required=True,
            input_schema=_object({"expected_revision": revision, "paths": {
                "type": "array", "minItems": 1, "items": {"type": "string", "minLength": 1}}},
                ("expected_revision", "paths"))),
        ActionSpec(kind="capture.remove_clips", competence="capture", adapter_key="capture",
            title=QCoreApplication.translate("CaptureAgentAdapter", "Удалить клипы таймлайна"),
            summary="Remove whole clips (clip_id from capture.inspect_clip_groups) from the committed media timeline in one Capture history step; clip groups lose the removed members, source files stay on disk. Read capture.inspect_timeline for expected_revision. Refuses while Selector markup (elements or features authored on those frames) or Capture records still use the frames: delete or move that data first. Refuses removing every clip and recorded timelines.",
            risk_level=ActionRiskLevel.DESTRUCTIVE, permission_required=True,
            input_schema=_object({"expected_revision": revision, "clip_ids": {
                "type": "array", "minItems": 1, "uniqueItems": True, "items": nonempty}},
                ("expected_revision", "clip_ids"))),
        ActionSpec(kind="capture.remove_frames", competence="capture", adapter_key="capture",
            title=QCoreApplication.translate("CaptureAgentAdapter", "Удалить кадры таймлайна"),
            summary="Remove single frames (zero-based frame_indices) from the committed media timeline in one Capture history step; undo restores them, source files stay on disk. A recording of user actions without markup stays one clip with its label and description; any other clip falls into pieces around the removed frames. Following frames get new indices: read them from the returned clips or capture.read_recorded_steps. Read capture.inspect_timeline for expected_revision. Refuses while Selector markup or Capture records use the frames, removing every frame, and recorded timelines.",
            risk_level=ActionRiskLevel.DESTRUCTIVE, permission_required=True,
            input_schema=_object({"expected_revision": revision, "frame_indices": {
                "type": "array", "minItems": 1, "maxItems": 10_000, "uniqueItems": True,
                "items": {"type": "integer", "minimum": 0}}}, ("expected_revision", "frame_indices"))),
        ActionSpec(kind="capture.edit_clip_text", competence="capture", adapter_key="capture",
            title=QCoreApplication.translate("CaptureAgentAdapter", "Изменить название и описание клипа"),
            summary="Set the label and/or the description of one clip (clip_id from capture.inspect_clip_groups, which also returns both texts) in one Capture history step. The description tells whoever works on the clip what it shows and what has to be done with it; people see it in the clip tooltip on the timeline and on the project map. An omitted text stays; an empty label brings the file name back. Read capture.inspect_timeline for expected_revision.",
            risk_level=ActionRiskLevel.MEDIUM, permission_required=True,
            input_schema=_object({"expected_revision": revision, "clip_id": nonempty,
                "label": {"type": "string", "maxLength": 200},
                "description": {"type": "string", "maxLength": 8000}},
                ("expected_revision", "clip_id"), anyOf=[{"required": ["label"]}, {"required": ["description"]}])),
        ActionSpec(kind="capture.reorder_clips", competence="capture", adapter_key="capture",
            title=QCoreApplication.translate("CaptureAgentAdapter", "Переставить клипы таймлайна"),
            summary="Put the clips of the committed media timeline into a new order in one Capture history step (undo restores). clip_ids is the complete new order: a permutation of every current clip_id from capture.inspect_clip_groups. Read capture.inspect_timeline for expected_revision. Clip and asset identities, clip groups, Selector markup (bound to assets) and Capture frame-bound records follow their clips; frame indices change. Returns the new clip start frames. Refuses missing, duplicate or omitted clips and recorded timelines.",
            risk_level=ActionRiskLevel.MEDIUM, permission_required=True,
            input_schema=_object({"expected_revision": revision, "clip_ids": {
                "type": "array", "minItems": 1, "uniqueItems": True, "items": nonempty}},
                ("expected_revision", "clip_ids"))),
        ActionSpec(kind="capture.seek_frame", competence="capture", adapter_key="capture",
            title=QCoreApplication.translate("CaptureAgentAdapter", "Перейти к кадру таймлайна"),
            summary="Move the user's stopped playhead to an exact zero-based frame_index; to only look at a frame use capture.read_frame. Read capture.inspect_timeline for expected_revision. Rejects out-of-range or changed source/timeline. Does not start playback; completion confirms navigation, not asynchronous Canvas rendering.",
            risk_level=ActionRiskLevel.MEDIUM, permission_required=True,
            input_schema=_object({"expected_revision": revision,
                "frame_index": {"type": "integer", "minimum": 0}}, ("expected_revision", "frame_index"))),
        _read_frame_spec(),
        ActionSpec(kind="capture.export_status", competence="capture", adapter_key="capture",
            title=QCoreApplication.translate("CaptureAgentAdapter", "Состояние экспорта PNG"),
            summary="Read this Agent's exact PNG export job. Only completed confirms frames and manifest publication; pending or cancelling is not completion.",
            input_schema=deepcopy(schema)),
        ActionSpec(kind="capture.cancel_export", competence="capture", adapter_key="capture",
            title=QCoreApplication.translate("CaptureAgentAdapter", "Остановить экспорт PNG"),
            summary="Cancel only the specified PNG export started by this Agent; inspect export_status for terminal outcome. Partial files may remain.",
            risk_level=ActionRiskLevel.MEDIUM, permission_required=True, input_schema=deepcopy(schema)),
        ActionSpec(kind="capture.action_cv_status", competence="capture", adapter_key="capture",
            title=QCoreApplication.translate("CaptureAgentAdapter", "Состояние обработки Action CV"),
            summary="Read the exact owned Action CV rerun. Pending/cancelling are not terminal; completed includes the actual worker result after native cleanup, without applying Canvas markup.",
            input_schema=deepcopy(schema)),
        ActionSpec(kind="capture.cancel_action_cv", competence="capture", adapter_key="capture",
            title=QCoreApplication.translate("CaptureAgentAdapter", "Остановить обработку Action CV"),
            summary="Cancel only the specified owned Action CV rerun. Read action_cv_status for its terminal outcome; completed jobs never alias a newer run.",
            risk_level=ActionRiskLevel.MEDIUM, permission_required=True, input_schema=deepcopy(schema)),
    )
