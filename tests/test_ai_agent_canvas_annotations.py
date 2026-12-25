"""Text annotations use one reviewed canonical mutation and undo history."""

from dataclasses import replace

import pytest
from jsonschema import Draft202012Validator, ValidationError

from ai_agent.adapters.canvas_annotations import CanvasAnnotationsAgentAdapter, canvas_annotation_specs
from ai_agent.contracts import ActionRequest, ActionStatus
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind
from tests.test_ai_agent_element_commands import commands  # noqa: F401


@pytest.fixture
def annotations(commands):
    return CanvasAnnotationsAgentAdapter(commands.canvas, element_commands=commands.service)


def action(commands, text="  Описание\nобъекта  ", subject_id="2"):
    return ActionRequest("canvas.set_annotation", {
        "subject_id": subject_id, "text": text,
        "expected_revision": commands.service.inspect_objects({})["revision"],
    }, commands.context)


def test_annotation_schema_is_finite_and_requires_revision():
    schema = canvas_annotation_specs()[0].input_schema
    Draft202012Validator.check_schema(schema)
    with pytest.raises(ValidationError):
        Draft202012Validator(schema).validate({"subject_id": "2", "text": "new"})
    with pytest.raises(ValidationError):
        Draft202012Validator(schema).validate({"subject_id": "2", "text": "x" * 32001,
                                              "expected_revision": "a" * 64})


def test_annotation_preview_apply_undo_redo_and_token_reuse(commands, annotations):
    spec = canvas_annotation_specs()[0]
    request = action(commands)
    before = commands.canvas.elements_cache["2"].description_human
    preview = annotations.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW
    assert preview.requires_confirmation and preview.preview_token
    assert commands.canvas.elements_cache["2"].description_human == before
    assert commands.history.stack.count() == 0
    approved = replace(request, confirmed=True, preview_token=preview.preview_token)
    result = annotations.apply(approved, spec)
    assert result.status is ActionStatus.APPLIED
    assert result.output_payload["text"] == request.input_payload["text"]
    assert commands.history.stack.count() == 1
    assert commands.history.undo().ok
    assert commands.canvas.elements_cache["2"].description_human == before
    assert commands.history.redo().ok
    assert commands.canvas.elements_cache["2"].description_human == request.input_payload["text"]
    assert annotations.apply(approved, spec).status is ActionStatus.BLOCKED


@pytest.mark.parametrize("change", ["text", "subject", "manual", "source", "lock"])
def test_annotation_rejects_tampering_or_stale_scope(commands, annotations, change):
    spec = canvas_annotation_specs()[0]
    request = action(commands)
    preview = annotations.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW
    args = dict(request.input_payload)
    if change == "text":
        args["text"] = "different"
    elif change == "subject":
        args["subject_id"] = "3"
    elif change == "manual":
        commands.canvas.elements_cache["2"].description_human = "manual"
    elif change == "source":
        commands.canvas._source_revision += 1
    else:
        commands.canvas.locked_canvas_objects.add((SelectionSubjectKind.ELEMENT, "2"))
    result = annotations.apply(replace(request, input_payload=args, confirmed=True,
                                       preview_token=preview.preview_token), spec)
    assert result.status is ActionStatus.BLOCKED
    assert commands.history.stack.count() == 0
    assert commands.canvas.elements_cache["3"].description_human != request.input_payload["text"]


def test_annotation_can_clear_and_missing_subject_is_blocked(commands, annotations):
    spec = canvas_annotation_specs()[0]
    commands.canvas.elements_cache["2"].description_human = "remove me"
    request = action(commands, text="")
    preview = annotations.preview(request, spec)
    result = annotations.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec)
    assert result.status is ActionStatus.APPLIED
    assert commands.canvas.elements_cache["2"].description_human == ""
    assert annotations.preview(action(commands, subject_id="missing"), spec).status is ActionStatus.BLOCKED
