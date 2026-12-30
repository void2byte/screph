"""A mode command succeeds only when the domain owner exposes its result."""

from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace

import pytest

from ai_agent.adapters.cv import CVAgentAdapter
from ai_agent.adapters.cv_modes import generic, ground_robotics, industrial, uav
from ai_agent.contracts import ActionRequest, ActionSpec, ActionStatus
from screen_selector.cv.agent_contracts import CVModeAgentOutcome
from screen_selector.cv.panel import gui_automation_workspace as workspace

KIND = "cv.gui_automation.prepare_markup_promotion_patch"
SPEC = ActionSpec(
    kind=KIND, competence="cv", title="Prepare promotion", permission_required=True
)
DRAFT = {"schema_version": "cv-mode-markup-promotion.v1", "element_id": "save_button"}
REVISION = "sha256:" + "0" * 64


def adapter_for(panel, *, apply_status="applied", preview_status="preview"):
    provider = SimpleNamespace(
        command_snapshot=lambda _: {"context_revision": REVISION},
        preview=lambda _: CVModeAgentOutcome(
            preview_status, {"promotion_patch": deepcopy(DRAFT), "context_revision": REVISION}
        ),
        apply=lambda _: CVModeAgentOutcome(
            apply_status, {"promotion_patch": deepcopy(DRAFT), "context_revision": REVISION}
        ),
    )
    return CVAgentAdapter(
        panel, provider_registry=SimpleNamespace(require=lambda _: provider)
    )


@pytest.fixture(autouse=True)
def isolate_widget_refresh(monkeypatch):
    # These tests exercise the owner's write/read boundary without opening a UI.
    monkeypatch.setattr(generic, "_refresh_generic_mode_workspace", lambda *a: None)
    monkeypatch.setattr(
        ground_robotics, "_refresh_generic_mode_workspace", lambda *a: None
    )
    monkeypatch.setattr(industrial, "_refresh_industrial_workspace", lambda *a: None)
    monkeypatch.setattr(uav, "_refresh_uav_workspace", lambda *a: None)


@pytest.mark.parametrize(
    "operation,returned,code",
    [
        ("apply", "preview", "agent.cv.mode_apply_not_acknowledged"),
        ("preview", "applied", "agent.cv.mode_preview_contract_invalid"),
    ],
)
def test_provider_cannot_substitute_preview_and_apply(operation, returned, code):
    panel = SimpleNamespace()
    adapter = adapter_for(panel, **{f"{operation}_status": returned})
    request = ActionRequest(kind=KIND, confirmed=True)
    if operation == "apply":
        preview = adapter.preview(request, SPEC)
        request = replace(request, preview_token=preview.preview_token)
    result = getattr(adapter, operation)(request, SPEC)
    assert result.status is ActionStatus.FAILED
    assert result.error_code == code
    assert not hasattr(panel, "gui_automation_cv_markup_promotion_patch")
    assert "revert_token" not in result.output_payload


@pytest.mark.parametrize("write_mode", ["copy", "ignore", "change_argument", "change_on_refresh"])
def test_applied_draft_matches_owner_state_after_refresh(write_mode, monkeypatch):
    panel = SimpleNamespace(gui_automation_cv_markup_promotion_patch=None)
    write = workspace._write_promotion_state

    def store(panel, state):
        if state["patch"] and write_mode == "ignore":
            return
        if state["patch"] and write_mode == "change_argument":
            state = deepcopy(state)
            state["patch"]["element_id"] = "other"
        write(panel, state)

    def refresh(panel):
        if write_mode == "change_on_refresh" and panel.gui_automation_cv_markup_promotion_patch:
            panel.gui_automation_cv_markup_promotion_patch["element_id"] = "other"

    monkeypatch.setattr(workspace, "_write_promotion_state", store)
    monkeypatch.setattr(workspace, "refresh_gui_automation_cv_workspace", refresh)
    adapter = adapter_for(panel)
    request = ActionRequest(kind=KIND, confirmed=True)
    preview = adapter.preview(request, SPEC)
    result = adapter.apply(replace(request, preview_token=preview.preview_token), SPEC)
    if write_mode == "copy":
        assert result.status is ActionStatus.APPLIED
        assert panel.gui_automation_cv_markup_promotion_patch == DRAFT
        assert result.output_payload["revert_token"]["previous_draft"] is None
    else:
        assert result.status is ActionStatus.FAILED
        assert result.error_code == "agent.cv.mode_draft_postcondition_failed"
        assert result.output_payload["verification"]["reason"] == "owner_state_mismatch"
        assert "revert_token" not in result.output_payload
        assert panel.gui_automation_cv_markup_promotion_patch is None
        assert panel.gui_automation_cv_markup_promotion_patch_outcome is None


def test_provider_cannot_change_the_approved_draft_before_owner_write():
    panel = SimpleNamespace()
    adapter = adapter_for(panel)
    request = ActionRequest(kind=KIND, confirmed=True)
    preview = adapter.preview(request, SPEC)
    adapter.mode_actions.provider_registry.require("gui_automation").apply = lambda _: CVModeAgentOutcome(
        "applied", {"promotion_patch": {**DRAFT, "element_id": "unreviewed"}})
    result = adapter.apply(replace(request, preview_token=preview.preview_token), SPEC)
    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.cv.mode_proposal_changed"
    assert not hasattr(panel, "gui_automation_cv_markup_promotion_patch")


def test_gui_promotion_uses_installed_commands_only_for_explicit_canvas_apply(qapp, monkeypatch):
    from PySide6.QtWidgets import QVBoxLayout, QWidget
    from tests.test_mode_promotion_freshness import _panel

    panel = _panel("gui_automation")
    host = QWidget()
    monkeypatch.setattr(workspace, "_gui_automation_surface_enabled", lambda _: True)
    workspace.install_gui_automation_cv_workspace(panel, QVBoxLayout(host))
    adapter = CVAgentAdapter(panel)
    request = ActionRequest(kind=KIND, confirmed=True, input_payload={"target_ref": "save_button"})

    def prepare():
        preview = adapter.preview(request, SPEC)
        assert preview.status is ActionStatus.PREVIEW
        result = adapter.apply(replace(request, preview_token=preview.preview_token), SPEC)
        assert result.status is ActionStatus.APPLIED
        assert panel.gui_automation_cv_markup_promotion_patch == preview.preview_payload["promotion_patch"]
        assert not panel.canvas_controller.elements_cache
        return result.output_payload["revert_token"]

    token = prepare()
    assert adapter.revert(token).status is ActionStatus.APPLIED
    assert panel.gui_automation_cv_markup_promotion_patch is None
    assert panel.gui_automation_cv_markup_promotion_patch_outcome is None
    token = prepare()
    assert panel.apply_gui_automation_markup_promotion_patch()["applied"]
    assert list(panel.canvas_controller.elements_cache) == ["save_button"]
    with pytest.raises(ValueError, match="required"):
        panel.apply_gui_automation_markup_promotion_patch()
    assert adapter.revert(token).status is ActionStatus.BLOCKED
    host.close()


def test_gui_promotion_stale_revision_and_revert_preserve_newer_draft():
    panel = SimpleNamespace()
    adapter = adapter_for(panel)
    request = ActionRequest(kind=KIND, confirmed=True)

    def preview():
        return replace(request, preview_token=adapter.preview(request, SPEC).preview_token)

    stale = preview()
    first = adapter.apply(preview(), SPEC)
    assert first.status is ActionStatus.APPLIED
    assert adapter.apply(stale, SPEC).status is ActionStatus.BLOCKED
    second = adapter.apply(preview(), SPEC)
    assert second.status is ActionStatus.APPLIED
    assert adapter.revert(first.output_payload["revert_token"]).status is ActionStatus.BLOCKED
    assert adapter.revert(second.output_payload["revert_token"]).status is ActionStatus.APPLIED
    assert panel.gui_automation_cv_markup_promotion_patch == DRAFT
    stale = preview()
    panel.gui_automation_cv_session_id = "other"
    assert adapter.apply(stale, SPEC).status is ActionStatus.BLOCKED
    assert panel.gui_automation_cv_markup_promotion_patch == DRAFT


def test_gui_promotion_rejects_unapproved_provider_revision():
    panel = SimpleNamespace()
    adapter = adapter_for(panel)
    request = ActionRequest(kind=KIND, confirmed=True)
    preview = adapter.preview(request, SPEC)
    provider = adapter.mode_actions.provider_registry.require("gui_automation")
    provider.apply = lambda _: CVModeAgentOutcome(
        "applied", {"promotion_patch": DRAFT, "context_revision": "sha256:" + "1" * 64},
    )
    result = adapter.apply(replace(request, preview_token=preview.preview_token), SPEC)
    assert result.status is ActionStatus.BLOCKED
    assert not hasattr(panel, "gui_automation_cv_markup_promotion_patch")


def test_gui_promotion_revert_rolls_back_partial_clear(monkeypatch):
    panel = SimpleNamespace()
    adapter = adapter_for(panel)
    request = ActionRequest(kind=KIND, confirmed=True)
    preview = adapter.preview(request, SPEC)
    result = adapter.apply(replace(request, preview_token=preview.preview_token), SPEC)
    token = result.output_payload["revert_token"]
    write = workspace._write_promotion_state

    def partial_clear(panel, state):
        if state["patch"] is None:
            panel.gui_automation_cv_markup_promotion_patch = None
            return
        write(panel, state)

    monkeypatch.setattr(workspace, "_write_promotion_state", partial_clear)
    reverted = adapter.revert(token)
    assert reverted.error_code == "agent.cv.mode_draft_postcondition_failed"
    assert workspace.gui_automation_cv_promotion_draft_state(panel) == token["applied_owner_state"]


def _target_patch(kind):
    payload = {"geometry": {"bbox": [1, 2, 3, 4]}, "properties": {
        "review": {"created_at": "2026-10-23T10:00:00+00:00"}}}
    if kind == "element":
        payload["uuid_val"] = "f6b86d15-2992-460b-9f3e-052ebd687303"
    else:
        payload.update(created_at="2026-10-23T10:00:00+00:00",
                       updated_at="2026-10-23T10:00:00+00:00")
    return {"operations": [{"target_kind": kind, "target_ref": "target", "payload": payload}]}


def _apply_target_pair(approved, fresh):
    panel = SimpleNamespace()
    adapter = adapter_for(panel)
    provider = adapter.mode_actions.provider_registry.require("gui_automation")
    provider.preview = lambda _: CVModeAgentOutcome("preview", {"promotion_patch": deepcopy(approved)})
    provider.apply = lambda _: CVModeAgentOutcome("applied", {"promotion_patch": deepcopy(fresh),
                                                             "context_revision": REVISION})
    request = ActionRequest(kind=KIND, confirmed=True)
    preview = adapter.preview(request, SPEC)
    assert preview.status is ActionStatus.PREVIEW
    return panel, adapter.apply(replace(request, preview_token=preview.preview_token), SPEC)


@pytest.mark.parametrize("kind", ["element", "feature"])
def test_constructor_allocations_preserve_exact_reviewed_patch(kind):
    approved = _target_patch(kind)
    fresh = deepcopy(approved)
    payload = fresh["operations"][0]["payload"]
    if kind == "element":
        payload["uuid_val"] = "8aa7e27f-ef55-4ea9-9278-0e195a9c0fba"
    else:
        payload.update(created_at="2026-10-23T11:00:00+03:00",
                       updated_at="2026-10-23T12:00:00+04:00")
    panel, result = _apply_target_pair(approved, fresh)
    assert result.status is ActionStatus.APPLIED
    assert panel.gui_automation_cv_markup_promotion_patch == approved
    assert result.output_payload["promotion_patch"] == approved


@pytest.mark.parametrize("kind,path,value", [
    ("element", ("target_ref",), "other"),
    ("element", ("payload", "geometry", "bbox", 0), 99),
    ("element", ("payload", "properties", "review", "created_at"), "2026-10-23T11:00:00+00:00"),
    ("element", ("payload", "uuid_val"), "invalid"),
    ("element", ("payload", "uuid_val"), "6ba7b810-9dad-11d1-80b4-00c04fd430c8"),
    ("feature", ("payload", "created_at"), "2026-10-23T11:00:00"),
    ("feature", ("payload", "updated_at"), "invalid"),
    ("feature", ("payload", "properties", "review", "created_at"), "2026-10-23T11:00:00+00:00"),
])
def test_promotion_material_changes_and_invalid_allocations_are_blocked(kind, path, value):
    approved = _target_patch(kind)
    fresh = deepcopy(approved)
    owner = fresh["operations"][0]
    for key in path[:-1]:
        owner = owner[key]
    owner[path[-1]] = value
    panel, result = _apply_target_pair(approved, fresh)
    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.cv.mode_proposal_changed"
    assert not hasattr(panel, "gui_automation_cv_markup_promotion_patch")


@pytest.mark.parametrize("kind,key,value", [
    ("element", "uuid_val", "invalid"),
    ("feature", "created_at", "2026-10-23T11:00:00"),
])
def test_even_identical_malformed_constructor_fields_cannot_reach_setter(kind, key, value):
    approved = _target_patch(kind)
    approved["operations"][0]["payload"][key] = value
    panel, result = _apply_target_pair(approved, deepcopy(approved))
    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.cv.mode_proposal_changed"
    assert not hasattr(panel, "gui_automation_cv_markup_promotion_patch")


@pytest.mark.parametrize("mode", ["industrial", "uav", "ground_robotics"])
def test_revert_to_empty_plan_checks_that_owner_cleared_it(mode):
    panel = SimpleNamespace(
        **{
            f"{mode}_cv_plan": {"plan_id": "still-present"},
            f"clear_{mode}_plan": lambda: None,
        }
    )
    result = CVAgentAdapter(panel).revert(
        {
            "kind": f"cv.{mode}.create_plan_draft",
            "previous_plan": None,
        }
    )
    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.cv.mode_draft_postcondition_failed"


@pytest.mark.parametrize("mode", ["industrial", "uav"])
def test_revert_to_empty_auxiliary_draft_checks_owner_state(mode):
    panel = SimpleNamespace(
        **{
            f"{mode}_cv_markup_promotion_patch": deepcopy(DRAFT),
            f"set_{mode}_markup_promotion_patch": lambda _: None,
        }
    )
    result = CVAgentAdapter(panel).revert(
        {
            "kind": f"cv.{mode}.prepare_markup_promotion_patch",
            "previous_draft": None,
        }
    )
    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.cv.mode_draft_postcondition_failed"
