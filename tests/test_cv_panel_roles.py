from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import numpy as np
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from screen_selector.cv.methods.core.presentation_policy import (
    validate_presentation_method,
)
from screen_selector.cv.methods.core.registry import get_method_descriptor
from screen_selector.cv.panel.constants import (
    HEADER_ROLE,
    MODE_KEY_ROLE,
    UI_MODE_NO_PROCESSING,
)
from screen_selector.cv.panel.context_adapters import build_presentation_panel_ports
from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot
from screen_selector.cv.panel.execution_context import (
    CVExecutionContextToken,
    CVPanelExecutionContext,
)
from screen_selector.cv.panel.roles import CVPanelRole
from screen_selector.selector.ui.cv_panel import CVPanel


class _Settings:
    def __init__(self):
        self.payload = {}

    def get_all_settings(self):
        return dict(self.payload)

    def get_setting(self, key, default=None, expected_type=None):
        del key, expected_type
        return default

    def set_setting(self, key, value):
        self.payload[key] = value
        return True


def _presentation(qtbot, presentation_id: str = "presentation-a", *, jobs=None) -> CVPanel:
    token = CVExecutionContextToken(
        owner_id=f"presentation:{presentation_id}",
        source_revision=2,
        context_revision=3,
        request_revision=0,
        presentation_id=presentation_id,
        material_revision=4,
    )
    context = CVPanelExecutionContext.presentation_full_image(
        owner_id=token.owner_id,
        context_token=token,
        settings_snapshot={"cv": {"runtime": {"backend": "cpu"}}},
    )
    image = np.zeros((24, 32, 3), dtype=np.uint8)
    snapshot = CVPanelInputSnapshot(
        image=image,
        rect=(0.0, 0.0, 32.0, 24.0),
        canonical_source_ref="source:test",
        source_revision=2,
        context_revision=3,
        presentation_id="source",
        material_revision=4,
        applied_pipeline_revision=5,
    )
    parent = QWidget()
    qtbot.addWidget(parent)
    panel = CVPanel(
        parent,
        execution_context=context,
        context_ports=build_presentation_panel_ports(
            context=context,
            input_provider=lambda: snapshot,
            jobs=jobs,
        ),
    )
    qtbot.addWidget(panel)
    return panel


def test_presentation_role_builds_only_allowed_components(qtbot) -> None:
    panel = _presentation(qtbot)

    assert panel.panel_role is CVPanelRole.PRESENTATION_FULL_IMAGE
    assert panel.apply_to_full_image_chk.isChecked() is True
    assert panel.apply_to_full_image_chk.isEnabled() is False
    assert panel.mode_box.currentData(MODE_KEY_ROLE) == UI_MODE_NO_PROCESSING
    assert panel.method_params_editor._auto_tune_controls is None
    assert panel.pipeline_editor is not None
    assert not hasattr(panel.pipeline_editor, "pipeline_vlm_btn")
    assert not hasattr(panel.pipeline_editor, "preset_box")
    assert panel.pipeline_editor.method_box.findData("preprocess_brightness_contrast") >= 0
    for forbidden in (
        "_history_manager",
        "_history_toolbar",
        "_segment_click_handler",
        "_segment_extractor",
        "capture_bar",
        "save_btn",
        "export_svg_btn",
        "video_cv_workspace",
        "industrial_cv_workspace",
        "uav_cv_workspace",
    ):
        assert not hasattr(panel, forbidden)

    for index in range(panel.single_method_box.count()):
        if panel.single_method_box.itemData(index, HEADER_ROLE):
            continue
        key = str(panel.single_method_box.itemData(index, MODE_KEY_ROLE) or "")
        assert validate_presentation_method(
            get_method_descriptor(key), as_root=True
        ).allowed


def test_presentation_retranslate_rebuilds_allowed_method_sections_silently(
    monkeypatch,
    qtbot,
) -> None:
    panel = _presentation(qtbot)
    selected_index = panel.single_method_box.findData("Edges", MODE_KEY_ROLE)
    assert selected_index >= 0
    panel.single_method_box.setCurrentIndex(selected_index)
    changes = []
    panel.single_method_box.currentIndexChanged.connect(changes.append)
    monkeypatch.setattr(
        "screen_selector.cv.panel.constants.QCoreApplication.translate",
        lambda context, source, *_args: f"translated:{context}:{source}",
    )

    panel.retranslate_ui()

    assert panel.single_method_box.currentData(MODE_KEY_ROLE) == "Edges"
    assert changes == []
    headers = [
        panel.single_method_box.itemText(index)
        for index in range(panel.single_method_box.count())
        if panel.single_method_box.itemData(index, HEADER_ROLE)
    ]
    assert headers
    assert all(
        text.startswith("translated:CVPanelConstants:") for text in headers
    )
    for index in range(panel.single_method_box.count()):
        if panel.single_method_box.itemData(index, HEADER_ROLE):
            continue
        key = str(panel.single_method_box.itemData(index, MODE_KEY_ROLE) or "")
        assert validate_presentation_method(
            get_method_descriptor(key), as_root=True
        ).allowed


def test_presentation_pipeline_uses_detached_revisioned_authority(
    qtbot,
) -> None:
    from screen_selector.cv.pipeline.models import StepSpec

    panel = _presentation(qtbot)
    editor = panel.pipeline_editor
    candidate = editor.get_spec()
    candidate.steps.append(
        StepSpec(
            id="presentation-step",
            type="preprocess_brightness_contrast",
            params={},
        )
    )

    editor.set_spec(candidate, silent=True)
    detached = editor.get_spec()
    detached.steps.clear()

    committed = editor.get_spec()
    assert [step.id for step in committed.steps] == [
        "presentation-step"
    ]
    assert committed.revision.semantic == 1
    assert editor.get_pipeline_authority_generation() == 1


def test_presentation_pipeline_retranslate_preserves_draft_and_fresh_schema(
    monkeypatch,
    qtbot,
) -> None:
    from screen_selector.cv.pipeline.models import StepSpec

    panel = _presentation(qtbot)
    editor = panel.pipeline_editor
    method = editor._catalog["text_ocr"]
    original_schema = method.get_params_schema(panel)
    language = {"label": "first"}
    monkeypatch.setattr(
        method,
        "get_params_schema",
        lambda _panel: tuple(
            replace(param, label=f"{language['label']}:{param.label}")
            for param in original_schema
        ),
    )
    candidate = editor.get_spec()
    candidate.steps.append(
        StepSpec(
            id="text-step",
            type="text_ocr",
            params={"language": "stored"},
        )
    )
    editor.set_spec(candidate, silent=True)
    line_edit = editor._param_widgets["language"]
    line_edit.setText("unfinished language")
    line_edit.setModified(True)
    line_edit.setCursorPosition(7)
    changes = []
    editor.changed.connect(lambda: changes.append("changed"))

    language["label"] = "second"
    editor.retranslate_ui()

    translated_edit = editor._param_widgets["language"]
    assert translated_edit is not line_edit
    assert translated_edit.text() == "unfinished language"
    assert translated_edit.isModified() is True
    assert translated_edit.cursorPosition() == 7
    assert editor.params_form.labelForField(translated_edit).text() == (
        "second:lang"
    )
    assert editor.get_spec().steps[0].params["language"] == "stored"
    assert changes == []

    translated_edit.editingFinished.emit()

    assert editor.get_spec().steps[0].params["language"] == (
        "unfinished language"
    )
    assert changes == ["changed"]


def test_compatibility_constructor_builds_main_context(monkeypatch, qtbot) -> None:
    parent = QWidget()
    parent.settings_manager = _Settings()
    parent.canvas_controller = None
    qtbot.addWidget(parent)
    initialized = []
    def initialize(panel, main_window):
        panel.mw = main_window
        panel.secondary_controls_layout = QVBoxLayout(panel)
        panel.preview = QLabel(panel)
        panel.frame_trial_controls = SimpleNamespace(bind=lambda _controller: None)
        initialized.append((panel, main_window))
    monkeypatch.setattr(
        "screen_selector.cv.panel.widget_setup.initialize_panel",
        initialize,
    )

    panel = CVPanel(parent)
    qtbot.addWidget(panel)

    assert panel.panel_role is CVPanelRole.MAIN_ROI
    assert panel.execution_context.owner_id == "main-roi"
    assert panel.context_ports.settings.parameter_store is parent.settings_manager
    assert initialized == [(panel, parent)]


def test_two_presentation_roles_keep_parameters_and_state_isolated(qtbot) -> None:
    left = _presentation(qtbot, "left")
    right = _presentation(qtbot, "right")
    left.mode_box.setCurrentIndex(1)
    right.mode_box.setCurrentIndex(1)
    assert left.single_method_box.findData("Edges", MODE_KEY_ROLE) >= 0
    left.single_method_box.setCurrentIndex(
        left.single_method_box.findData("Edges", MODE_KEY_ROLE)
    )
    right.single_method_box.setCurrentIndex(
        right.single_method_box.findData("Edges", MODE_KEY_ROLE)
    )

    left.method_params_editor.update_params({"threshold1": 13})

    assert left.method_params_editor.get_params()["threshold1"] == 13
    assert right.method_params_editor.get_params()["threshold1"] != 13
    assert left.context_ports.state.load() != right.context_ports.state.load()
    assert left.context_ports.settings.parameter_store is not right.context_ports.settings.parameter_store


def _terminal_panel(*, has_result: bool):
    refreshes = []
    history = []
    panel = SimpleNamespace(
        panel_role=CVPanelRole.MAIN_ROI,
        context_ports=SimpleNamespace(
            history=SimpleNamespace(record=lambda _panel: history.append("record"))
        ),
        last_mask=None,
        last_detections=None,
        last_elements=None,
        last_text=None,
        last_metrics={"status": "ok"} if has_result else {},
        _refresh_mode_workspaces_for_context=refreshes.append,
    )
    return panel, refreshes, history


def test_live_preview_terminal_does_not_rebuild_all_mode_workspaces() -> None:
    panel, refreshes, history = _terminal_panel(has_result=True)

    CVPanel._on_cv_apply_terminal(
        panel,
        force_save=False,
        live_preview=True,
    )

    assert refreshes == []
    assert history == []


def test_committed_apply_terminal_refreshes_workspaces_and_records_history() -> None:
    panel, refreshes, history = _terminal_panel(has_result=True)

    CVPanel._on_cv_apply_terminal(
        panel,
        force_save=True,
        live_preview=False,
    )

    assert refreshes == ["cv_apply"]
    assert history == ["record"]
