from PySide6.QtCore import QPoint, Qt

from screen_selector.selector.application.geometry_edit_session import (
    GeometryEditSessionManager,
)
from screen_selector.selector.application.selection_coordinator import (
    SelectionCoordinator,
)
from screen_selector.selector.application.selection_state import (
    SelectorSelectionState,
)
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.canvas.controller import (CanvasController)
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.shared.selection_context import SelectionContextToken
from screen_selector.cv.history.integration import (
    clear_context_edit_pending,
    mark_context_edit_pending,
    mark_context_stale,
)
from screen_selector.selector.ui.dialogs.geometry_change_dialog import (
    GeometryChangeDialog,
)


def _element(element_id: str, *, x1: int = 0, y1: int = 0) -> ScreenElement:
    return ScreenElement(x1, y1, x1 + 20, y1 + 10, id=element_id)


class _GeometrySettings:
    """Only the keys a geometry decision reads; others answer their default."""

    def __init__(self, **values):
        self.values = {f"selector.geometry_change.{key}": value for key, value in values.items()}

    def get_setting(self, key, default=None, expected_type=None):
        return self.values.get(key, default)


def _decision_controller(settings, impacts):
    panel = type(
        "Panel", (), {"selection_context_impacts": lambda self, _element_id: dict(impacts)}
    )()
    main_window = type(
        "MainWindow", (), {"settings_manager": settings, "cv_panel_widget": panel}
    )()
    return type(
        "Controller",
        (),
        {
            "main_window_logic": main_window,
            "selection_manager": type("Selection", (), {"selected_element_id": "area"})(),
            "elements_cache": {"area": _element("area")},
            "_current_geometry_context_impacts": (
                CanvasController._current_geometry_context_impacts
            ),
            "_current_geometry_context_impacts_for_elements": (
                CanvasController._current_geometry_context_impacts_for_elements
            ),
        },
    )()


def _pending():
    return type(
        "Pending",
        (),
        {"primary_element_id": "area", "context_impacts": {}, "snapshots": {"area": object()}},
    )()


def test_multi_pass_geometry_edit_bumps_revision_only_on_commit():
    element = _element("area-1")
    manager = GeometryEditSessionManager()
    original = SelectionContextToken(
        project_ref="project-a",
        element_id="area-1",
        geometry_revision=0,
        source_revision=3,
    )

    manager.begin(element, original_context=original)
    element.x1 += 5
    element.x2 += 5
    manager.mark_draft_changed()
    element.x1 += 2
    element.x2 += 2
    manager.mark_draft_changed()

    assert element.geometry_revision == 0
    result = manager.commit({element.id: element})
    assert result is not None
    assert result.changed_element_ids == ("area-1",)
    assert element.geometry_revision == 1
    assert element.x1 == 7


def test_geometry_edit_rollback_restores_all_registered_elements():
    area = _element("area")
    child = _element("child", x1=5, y1=5)
    manager = GeometryEditSessionManager()
    manager.begin(
        area,
        original_context=SelectionContextToken(element_id="area"),
        related_elements=(child,),
    )
    area.x1 += 10
    area.x2 += 10
    child.x1 += 10
    child.x2 += 10
    manager.mark_draft_changed()

    restored = manager.rollback({"area": area, "child": child})

    assert restored == ("area", "child")
    assert (area.x1, area.x2) == (0, 20)
    assert (child.x1, child.x2) == (5, 25)
    assert area.geometry_revision == 0
    assert child.geometry_revision == 0


def test_geometry_edit_session_freezes_context_impacts_before_selection_changes():
    element = _element("area")
    manager = GeometryEditSessionManager()
    session = manager.begin(
        element,
        original_context=SelectionContextToken(element_id="area"),
    )

    assert manager.set_context_impacts(
        {"cv": True, "video_cv": False, "mode_workspaces": True}
    )

    assert session.context_impacts == {
        "cv": True,
        "video_cv": False,
        "mode_workspaces": True,
    }


def test_geometry_edit_release_without_a_delta_does_not_become_pending():
    element = _element("area")
    manager = GeometryEditSessionManager()
    session = manager.begin(
        element,
        original_context=SelectionContextToken(element_id="area"),
    )

    assert manager.refresh_draft_changed({"area": element}) is False
    assert session.draft_changed is False

    element.x1 += 3
    assert manager.refresh_draft_changed({"area": element}) is True
    assert session.draft_changed is True

    element.x1 -= 3
    assert manager.refresh_draft_changed({"area": element}) is False
    assert session.context_impacts == {}


def test_finalizing_restored_geometry_clears_stale_pending_without_a_prompt():
    from types import SimpleNamespace
    from screen_selector.selector.ui.canvas.actions.geometry_edit import finalize_pending_geometry_edit

    element = _element("area")
    manager = GeometryEditSessionManager()
    session = manager.begin(element, original_context=SelectionContextToken(element_id="area"))
    element.x1 += 3
    manager.mark_draft_changed()
    # A view restoration returns the live model to the boundary without sending
    # another interactive draft signal. The old pending flag must not prompt.
    element.x1 -= 3
    events = []
    controller = SimpleNamespace(_geometry_edit_manager=manager,
        _geometry_project_history_before={"area": session.snapshots["area"]},
        elements_cache={"area": element}, _finalizing_geometry_edit=False,
        element_geometry_edit_pending=SimpleNamespace(emit=events.append))
    assert finalize_pending_geometry_edit(controller, trigger="view_restored")
    assert manager.session is None
    assert controller._geometry_project_history_before is None
    assert element.geometry_revision == 0 and (element.x1, element.x2) == (0, 20)
    assert events == [{"element_id": "area", "pending": False}]


def test_selection_subject_finalizes_geometry_before_publishing_next_element():
    events = []

    class _Signal:
        def emit(self, subject):
            events.append(("emit", subject.id))

    pending = type("Pending", (), {"primary_element_id": "area"})()
    selection = type("Selection", (), {"selected_element_id": "area"})()
    selection_state = SelectorSelectionState()
    selection_state.set_active(SelectionSubject.element("area"))
    controller = type(
        "Controller",
        (),
            {
                "selection_subject": SelectionSubject.element("area"),
                "_selection_state": selection_state,
            "_geometry_edit_manager": type(
                "GeometryManager", (), {"session": pending}
            )(),
            "_finalizing_geometry_edit": False,
            "selection_manager": selection,
            "selected_feature_id": None,
            "selected_edge_id": None,
            "selection_subject_changed": _Signal(),
            "finalize_pending_geometry_edit": lambda self, **_kwargs: (
                events.append(("finalize", selection.selected_element_id)) or True
            ),
        },
    )()

    CanvasController.set_selection_subject(
        controller,
        SelectionSubject.element("next-area"),
    )

    assert events == [
        ("finalize", "area"),
        ("emit", "next-area"),
    ]




def test_tree_selection_finalizes_geometry_before_graph_selection_changes():
    events = []

    selection = type("Selection", (), {"selected_element_id": "area", "get_element_by_id": lambda self, _id: None})()
    selection_state = SelectorSelectionState()
    selection_state.set_active(SelectionSubject.element("area"))
    canvas = type(
        "Canvas",
        (),
        {
            "finalize_pending_geometry_edit": lambda self, **_kwargs: (
                events.append(("finalize", selection.selected_element_id)) or True
            ),
            "update_view_for_selection": lambda self, element_id: events.append(
                ("view", element_id)
            ),
            "selection_subject": SelectionSubject.element("area"),
            "set_selection_subject": lambda self, subject: (
                setattr(self, "selection_subject", subject),
                events.append(("select", subject.id)),
            )[-1],
        },
    )()
    panel = type(
        "Panel",
        (),
        {
            "sync_to_selected_element": lambda self, element_id: events.append(
                ("cv", element_id)
            )
        },
    )()
    info = type(
        "Info",
        (),
        {
            "update_for_new_selection": lambda self, element_id: events.append(
                ("info", element_id)
            )
        },
    )()
    main_window = type(
        "MainWindow",
        (),
        {
            "selection_manager": selection,
            "canvas_controller": canvas,
            "info_panel_controller": info,
            "tools_panel": None,
            "cv_panel_widget": panel,
        },
    )()

    SelectionCoordinator(main_window).on_element_selected_from_panel("next-area")

    assert events[:2] == [("finalize", "area"), ("select", "next-area")]
    assert ("cv", "next-area") in events


def test_geometry_dialog_exposes_only_impacted_refresh_actions(qtbot):
    dialog = GeometryChangeDialog(
        element_name="Area",
        impacts={"cv": True, "video_cv": False, "mode_workspaces": True},
    )
    qtbot.addWidget(dialog)
    dialog.show()

    assert dialog.cv_checkbox.isEnabled()
    assert not dialog.video_checkbox.isEnabled()
    assert dialog.mode_checkbox.isEnabled()

    assert dialog.cv_checkbox.isChecked()
    assert dialog.mode_checkbox.isChecked()
    assert not dialog.video_checkbox.isChecked()
    dialog.accept()
    assert dialog.decision().refresh_targets == ("cv", "mode_workspaces")


def test_geometry_prompt_uses_frozen_impacts_after_selection_changed(monkeypatch):
    import screen_selector.cv.context_settings as context_settings
    import screen_selector.selector.ui.dialogs.geometry_change_dialog as dialog_module

    prompted = []
    live_calls = []
    expected = dialog_module.GeometryChangeDecision(
        commit=True,
        refresh_targets=(dialog_module.TARGET_CV,),
    )
    monkeypatch.setattr(
        context_settings.CVSelectionContextSettings,
        "load",
        classmethod(lambda cls, _settings: cls("prompt", "keep_marked")),
    )
    monkeypatch.setattr(
        dialog_module,
        "ask_geometry_change_decision",
        lambda parent, **kwargs: prompted.append((parent, kwargs)) or expected,
    )
    panel = type(
        "Panel",
        (),
        {
            "selection_context_impacts": lambda self, element_id: (
                live_calls.append(element_id)
                or {"cv": False, "video_cv": False, "mode_workspaces": False}
            )
        },
    )()
    main_window = type(
        "MainWindow",
        (),
        {"settings_manager": _GeometrySettings(confirm=True), "cv_panel_widget": panel},
    )()
    controller = type(
        "Controller",
        (),
        {
            "main_window_logic": main_window,
            "selection_manager": type(
                "Selection", (), {"selected_element_id": "next-area"}
            )(),
            "elements_cache": {
                "area": type("Element", (), {"name": "Area"})()
            },
            "_current_geometry_context_impacts": (
                CanvasController._current_geometry_context_impacts
            ),
            "_current_geometry_context_impacts_for_elements": (
                CanvasController._current_geometry_context_impacts_for_elements
            ),
        },
    )()
    pending = type(
        "Pending",
        (),
        {
            "primary_element_id": "area",
            "context_impacts": {
                "cv": True,
                "video_cv": False,
                "mode_workspaces": True,
            },
            "snapshots": {"area": object()},
        },
    )()

    result = CanvasController._resolve_geometry_edit_decision(controller, pending)

    assert result == expected
    assert live_calls == ["area"]
    assert prompted == [
        (
            main_window,
            {
                "element_name": "Area",
                "settings_manager": main_window.settings_manager,
                "impacts": {
                    "cv": True,
                    "video_cv": False,
                    "mode_workspaces": True,
                },
            },
        )
    ]


def test_geometry_commit_skips_empty_action_dialog(monkeypatch):
    import screen_selector.cv.context_settings as context_settings
    import screen_selector.selector.ui.dialogs.geometry_change_dialog as dialog_module

    monkeypatch.setattr(
        context_settings.CVSelectionContextSettings,
        "load",
        classmethod(lambda cls, _settings: cls("prompt", "keep_marked")),
    )
    monkeypatch.setattr(
        dialog_module,
        "ask_geometry_change_decision",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("a dialog with no available actions must not be shown")
        ),
    )
    main_window = type(
        "MainWindow",
        (),
        {"settings_manager": object(), "cv_panel_widget": None},
    )()
    controller = type(
        "Controller",
        (),
        {
            "main_window_logic": main_window,
            "selection_manager": type(
                "Selection", (), {"selected_element_id": "next-area"}
            )(),
            "elements_cache": {"area": _element("area")},
            "_current_geometry_context_impacts": (
                CanvasController._current_geometry_context_impacts
            ),
            "_current_geometry_context_impacts_for_elements": (
                CanvasController._current_geometry_context_impacts_for_elements
            ),
        },
    )()
    pending = type(
        "Pending",
        (),
        {
            "primary_element_id": "area",
            "context_impacts": {},
            "snapshots": {"area": object()},
        },
    )()

    result = CanvasController._resolve_geometry_edit_decision(controller, pending)

    assert result.commit is True
    assert result.refresh_targets == ()


def test_geometry_change_applies_configured_actions_without_dialog_by_default(monkeypatch):
    import screen_selector.cv.context_settings as context_settings
    import screen_selector.selector.ui.dialogs.geometry_change_dialog as dialog_module
    from screen_selector.geometry_change_settings import GEOMETRY_CHANGE_DEFAULTS

    monkeypatch.setattr(
        context_settings.CVSelectionContextSettings,
        "load",
        classmethod(lambda cls, _settings: cls("prompt", "keep_marked")),
    )
    monkeypatch.setattr(
        dialog_module,
        "ask_geometry_change_decision",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("the confirmation dialog is off by default")
        ),
    )
    assert GEOMETRY_CHANGE_DEFAULTS["confirm"] is False
    all_impacted = {"cv": True, "video_cv": True, "mode_workspaces": True}

    defaults = CanvasController._resolve_geometry_edit_decision(
        _decision_controller(_GeometrySettings(), all_impacted), _pending()
    )
    # The dialog's former initial choice is the default action set.
    assert defaults.commit is True
    assert defaults.refresh_targets == ("cv", "mode_workspaces")

    configured = CanvasController._resolve_geometry_edit_decision(
        _decision_controller(
            _GeometrySettings(refresh_cv=False, reset_video=True),
            {"cv": True, "video_cv": True, "mode_workspaces": False},
        ),
        _pending(),
    )
    assert configured.refresh_targets == ("video_cv",)


def test_geometry_change_confirmation_is_an_explicit_setting(monkeypatch):
    import screen_selector.cv.context_settings as context_settings
    import screen_selector.selector.ui.dialogs.geometry_change_dialog as dialog_module

    monkeypatch.setattr(
        context_settings.CVSelectionContextSettings,
        "load",
        classmethod(lambda cls, _settings: cls("prompt", "keep_marked")),
    )
    prompted = []
    rollback = dialog_module.GeometryChangeDecision(commit=False)
    monkeypatch.setattr(
        dialog_module,
        "ask_geometry_change_decision",
        lambda _parent, **kwargs: prompted.append(kwargs["impacts"]) or rollback,
    )
    result = CanvasController._resolve_geometry_edit_decision(
        _decision_controller(_GeometrySettings(confirm=True), {"cv": True}),
        _pending(),
    )
    assert result is rollback
    assert prompted == [{"cv": True, "video_cv": False, "mode_workspaces": False}]


def test_simplified_geometry_refreshes_current_owners_without_prompt(monkeypatch):
    from types import SimpleNamespace
    import screen_selector.cv.context_settings as context_settings
    import screen_selector.selector.ui.dialogs.geometry_change_dialog as dialog_module

    monkeypatch.setattr(
        context_settings.CVSelectionContextSettings,
        "load", classmethod(lambda cls, _settings: cls("mark_stale", "keep_marked")),
    )
    monkeypatch.setattr(dialog_module, "ask_geometry_change_decision", lambda *_args, **_kwargs: (
        _ for _ in ()
    ).throw(AssertionError("simplified geometry must use a deterministic decision")))
    controller = SimpleNamespace(main_window_logic=SimpleNamespace(
        settings_manager=SimpleNamespace(get_setting=lambda *_args, **_kwargs: True),
    ))

    result = CanvasController._resolve_geometry_edit_decision(controller, object())

    assert result.commit
    assert result.refresh_targets == (
        dialog_module.TARGET_CV,
        dialog_module.TARGET_VIDEO_CV,
        dialog_module.TARGET_MODE_WORKSPACES,
    )


def test_selection_context_reports_geometry_source_and_project_staleness():
    base = SelectionContextToken(
        project_ref="project-a",
        element_id="7",
        geometry_revision=2,
        source_revision=4,
        timeline_id="timeline-a",
        timeline_revision=9,
        frame_index=3,
    )
    assert base.stale_reason_against(base) == ""
    assert (
        base.stale_reason_against(
            SelectionContextToken.from_value(
                {**base.to_dict(), "geometry_revision": 3}
            )
        )
        == "geometry_changed"
    )
    assert (
        base.stale_reason_against(
            SelectionContextToken.from_value({**base.to_dict(), "source_revision": 5})
        )
        == "source_changed"
    )
    assert (
        base.stale_reason_against(
            SelectionContextToken.from_value({**base.to_dict(), "project_ref": "b"})
        )
        == "project_changed"
    )




def test_geometry_commit_stale_status_is_not_overwritten_by_edit_cleanup():
    panel = type("Panel", (), {})()
    panel._selection_context_status = "current"
    panel._selection_context_stale_reason = ""

    mark_context_edit_pending(panel)
    mark_context_stale(panel, "geometry_changed")
    clear_context_edit_pending(panel)

    assert panel._selection_context_status == "stale"
    assert panel._selection_context_stale_reason == "geometry_changed"
