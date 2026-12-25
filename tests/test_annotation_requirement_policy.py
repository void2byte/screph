from screen_selector.selector.application.annotation_requirement_policy import (
    ACTION_CV_RESULT_SAVED,
    ACTION_CV_RUN_NOTE_REQUESTED,
    ACTION_EDGE_DESCRIPTION_REQUESTED,
    ACTION_FEATURE_CREATED,
    ACTION_FEATURE_TARGET_CHANGED,
    ACTION_IMAGE_SERIES_ENTRY_CREATED,
    TARGET_KIND_CV_RESULT,
    TARGET_KIND_CV_RUN,
    TARGET_KIND_EDGE,
    TARGET_KIND_FEATURE,
    TARGET_KIND_IMAGE_SERIES_ENTRY,
    annotation_requirement_for_action,
    request_voice_annotation_on_canvas,
)
from screen_selector.selector.application.annotation_targets import (
    encode_annotation_target_ref,
    parse_annotation_target_ref,
)
from screen_selector.selector.ui.canvas.controller import (CanvasController)


def test_annotation_target_ref_roundtrip_preserves_kind_and_id():
    encoded = encode_annotation_target_ref(TARGET_KIND_EDGE, "edge:1")
    parsed = parse_annotation_target_ref(encoded)

    assert parsed is not None
    assert parsed.target_kind == TARGET_KIND_EDGE
    assert parsed.target_id == "edge:1"
    assert parsed.id == encoded


def test_annotation_policy_requires_new_codegen_feature_annotation():
    requirement = annotation_requirement_for_action(
        target_id="feat_1",
        target_kind=TARGET_KIND_FEATURE,
        action=ACTION_FEATURE_CREATED,
    )

    assert requirement.required is True
    assert requirement.autostart is True
    assert requirement.reason == "new_feature_for_codegen"
    assert requirement.to_dict()["target_id"] == "feat_1"


def test_annotation_policy_skips_target_change_when_description_exists():
    requirement = annotation_requirement_for_action(
        target_id="feat_1",
        target_kind=TARGET_KIND_FEATURE,
        action=ACTION_FEATURE_TARGET_CHANGED,
        has_existing_annotation=True,
    )

    assert requirement.required is False
    assert requirement.reason == "existing_annotation_is_sufficient"


def test_annotation_policy_marks_cv_result_actions_for_future_codegen_context():
    requirement = annotation_requirement_for_action(
        target_id="cv_run_1",
        target_kind=TARGET_KIND_CV_RESULT,
        action=ACTION_CV_RESULT_SAVED,
        metadata={"output_kind": "mask"},
    )

    assert requirement.required is True
    assert requirement.reason == "new_cv_result_for_codegen"
    assert requirement.to_dict()["metadata"] == {"output_kind": "mask"}


def test_annotation_policy_skips_image_series_entry_autostart():
    for action in (ACTION_IMAGE_SERIES_ENTRY_CREATED, ACTION_CV_RESULT_SAVED):
        requirement = annotation_requirement_for_action(
            target_id="imgseries_1",
            target_kind=TARGET_KIND_IMAGE_SERIES_ENTRY,
            action=action,
            metadata={"source": "cv_result"},
        )

        assert requirement.required is False
        assert requirement.autostart is False
        assert requirement.reason == "image_series_entry_auto_annotation_disabled"
        assert requirement.to_dict()["metadata"] == {"source": "cv_result"}


def test_annotation_policy_keeps_edge_descriptions_optional():
    requirement = annotation_requirement_for_action(
        target_id="edge_1",
        target_kind=TARGET_KIND_EDGE,
        action=ACTION_EDGE_DESCRIPTION_REQUESTED,
    )

    assert requirement.required is False
    assert requirement.autostart is False
    assert requirement.reason == "edge_description_optional"


def test_annotation_policy_keeps_cv_run_notes_optional():
    requirement = annotation_requirement_for_action(
        target_id="run_1",
        target_kind=TARGET_KIND_CV_RUN,
        action=ACTION_CV_RUN_NOTE_REQUESTED,
    )

    assert requirement.required is False
    assert requirement.autostart is False
    assert requirement.reason == "cv_run_note_optional"


def test_annotation_policy_skips_non_codegen_actions():
    requirement = annotation_requirement_for_action(
        target_id="feat_1",
        target_kind=TARGET_KIND_FEATURE,
        action=ACTION_FEATURE_CREATED,
        creates_codegen_context=False,
    )

    assert requirement.required is False
    assert requirement.reason == "not_codegen_context"


def test_annotation_request_helper_prefers_canvas_policy_method():
    calls = []

    class _Canvas:
        def request_voice_annotation_for_action(self, **kwargs):
            calls.append(kwargs)
            return True

    assert request_voice_annotation_on_canvas(
        _Canvas(),
        target_id="feat_1",
        target_kind=TARGET_KIND_FEATURE,
        action=ACTION_FEATURE_CREATED,
    )
    assert calls[0]["target_id"] == "feat_1"
    assert calls[0]["target_kind"] == TARGET_KIND_FEATURE


def test_annotation_request_helper_emits_legacy_signal_fallback():
    emitted = []

    class _Signal:
        def emit(self, *args):
            emitted.append(args)

    class _Canvas:
        voice_annotation_requested_on_canvas = _Signal()

    assert request_voice_annotation_on_canvas(
        _Canvas(),
        target_id="feat_1",
        target_kind=TARGET_KIND_FEATURE,
        action=ACTION_FEATURE_CREATED,
    )
    assert emitted == [("feat_1",)]


def test_annotation_request_helper_skips_image_series_entry_signal_fallback():
    emitted = []

    class _Signal:
        def emit(self, *args):
            emitted.append(args)

    class _Canvas:
        voice_annotation_requested_on_canvas = _Signal()

    assert not request_voice_annotation_on_canvas(
        _Canvas(),
        target_id="imgseries_1",
        target_kind=TARGET_KIND_IMAGE_SERIES_ENTRY,
        action=ACTION_CV_RESULT_SAVED,
    )
    assert emitted == []


def test_canvas_voice_annotation_request_emits_typed_target_ref():
    emitted = []

    class _Signal:
        def emit(self, *args):
            emitted.append(args)

    class _Canvas:
        voice_annotation_requested_on_canvas = _Signal()

    assert CanvasController.request_voice_annotation_for_action(
        _Canvas(),
        target_id="feat_1",
        target_kind=TARGET_KIND_FEATURE,
        action=ACTION_FEATURE_CREATED,
    )
    assert emitted == [
        (encode_annotation_target_ref(TARGET_KIND_FEATURE, "feat_1"),)
    ]


def test_canvas_voice_annotation_request_skips_image_series_entry():
    emitted = []

    class _Signal:
        def emit(self, *args):
            emitted.append(args)

    class _Canvas:
        voice_annotation_requested_on_canvas = _Signal()

    assert not CanvasController.request_voice_annotation_for_action(
        _Canvas(),
        target_id="imgseries_1",
        target_kind=TARGET_KIND_IMAGE_SERIES_ENTRY,
        action=ACTION_CV_RESULT_SAVED,
    )
    assert emitted == []
