from types import MethodType, SimpleNamespace

import pytest

from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QSplitter,
    QToolButton,
    QWidget,
)

from screen_selector.cv.panel.constants import (
    ALGO_MODE_INVALID,
    MODE_KEY_ROLE,
    UI_MODE_INVALID,
    UI_MODE_NO_PROCESSING,
    UI_MODE_PIPELINE_GRAPH,
    UI_MODE_PIPELINE_LINEAR,
    UI_MODE_SINGLE_METHOD,
    get_algo_visible_groups,
    get_current_algo_mode_key,
    get_current_algo_ui_mode,
    get_current_single_method_key,
    populate_algo_mode_box,
    populate_single_method_box,
    restore_algo_mode_selection,
    set_current_algo_mode,
    set_current_algo_ui_mode,
)
from screen_selector.cv.panel.mode import on_mode_changed, update_visible_groups_for_mode
from screen_selector.cv.panel.method_catalog import available_single_method_entries
from screen_selector.cv.panel.presets import connect_preset_signals
from screen_selector.cv.pipeline.ui.editor_widget import PipelineEditor
from screen_selector.cv.pipeline.persistence import PIPELINE_SETTINGS_KEY
from screen_selector.cv.methods.core.params_editor import MethodParamsEditor
from screen_selector.cv.app_mode import AppMode

@pytest.fixture(scope="module", autouse=True)
def _application(qapp):
    # Create Qt after collection: InfoPanel imports QtWebEngine in other modules.
    return qapp


class _PanelStub(QWidget):
    def __init__(self):
        super().__init__()
        self.mw = SimpleNamespace(
            settings_manager=SimpleNamespace(
                get_setting=lambda key, default=None, expected_type=None: (
                    "general" if key == "cv.app_mode" else default
                )
            )
        )
        self.mode_box = QComboBox(self)
        self.single_method_box = QComboBox(self)
        populate_algo_mode_box(self, self.mode_box)
        populate_single_method_box(
            self,
            self.single_method_box,
            method_entries=available_single_method_entries(self),
        )
        self.mode_change_calls = 0
        self.single_method_row = QWidget(self)
        self.point_prompt_group = QWidget(self)
        self.method_params_group = QWidget(self)
        self.pipeline_linear_group = QWidget(self)
        self.pipeline_graph_group = QWidget(self)
        self.apply_to_full_image_chk = QCheckBox(self)
        self.apply_now_btn = QPushButton(self)
        self.metrics_label = QLabel(self)
        self.auto_tune_btn = QPushButton(self)
        self.delegate_algo_chk = QCheckBox(self)
        self.auto_tune_mode_combo = QComboBox(self)
        self.auto_tune_prompt_mode_btn = QPushButton(self)
        self.auto_tune_prompt_mic_btn = QPushButton(self)
        self.llm_settings_btn = QPushButton(self)
        self.auto_tune_toolbar_block = QWidget(self)
        self.auto_tune_toolbar_block.setVisible(False)
        self.auto_tune_status_card = QWidget(self)
        self.auto_tune_status_label = QWidget(self)
        self.auto_apply_future_chk = QCheckBox(self)
        self.auto_recalculate_result_chk = QCheckBox(self)
        self.auto_recalculate_result_chk.setChecked(True)
        self.method_params_editor = None
        self.pipeline_editor = _PipelineEditorStub()
        self._restoring_ui_state = False
        self.apply_calls = []

    def _on_mode_changed(self, *_args):
        self.mode_change_calls += 1

    def apply(self, *args, **kwargs):
        self.apply_calls.append((args, kwargs))


class _PipelineEditorStub:
    def __init__(self):
        self.runtime_mode = None
        self.spec = SimpleNamespace(steps=[])

    def select_runtime_mode(self, mode_key: str) -> None:
        self.runtime_mode = mode_key

    def get_spec(self):
        return self.spec


class _CheckStub:
    def __init__(self, checked: bool):
        self._checked = checked

    def isChecked(self) -> bool:
        return self._checked


class _DummySignal:
    def connect(self, *_args, **_kwargs):
        return None


class _PipelineEditorPanelStub(QWidget):
    def __init__(self):
        super().__init__()
        self.result_ready = _DummySignal()
        self._auto_tune_prompt_mode = "off"
        self._auto_tune_prompt_text = ""
        self._auto_tune_prompt_revision = 0
        self.mw = SimpleNamespace(settings_manager=None)

    def tr(self, text: str) -> str:
        return text


def _build_pipeline_vlm_button_editor(*, mode: str = "off", prompt: str = ""):
    editor = SimpleNamespace()
    editor._panel = SimpleNamespace(
        _auto_tune_prompt_mode=mode,
        _auto_tune_prompt_text=prompt,
        _auto_tune_prompt_revision=0,
    )
    editor.pipeline_vlm_btn = QToolButton()
    editor.pipeline_vlm_prompt_menu = QMenu(editor.pipeline_vlm_btn)
    editor.tr = lambda text: text
    editor.build_calls = []
    editor._on_pipeline_vlm_build_clicked = lambda: editor.build_calls.append(True)
    for name in (
        "_set_pipeline_vlm_prompt_mode",
        "_pipeline_vlm_prompt_mode_tooltip",
        "_rebuild_pipeline_vlm_prompt_menu",
        "_edit_pipeline_vlm_prompt",
        "_refresh_pipeline_vlm_prompt_controls",
        "_on_pipeline_vlm_button_clicked",
        "_on_pipeline_vlm_dictate_and_build_clicked",
        "_on_pipeline_vlm_dictated_prompt_ready",
    ):
        setattr(editor, name, MethodType(getattr(PipelineEditor, name), editor))
    return editor


class _SignalPanelStub(_PanelStub):
    def __init__(self):
        super().__init__()
        self.preset_box = QComboBox(self)
        self.save_preset_btn = QPushButton(self)
        self.export_presets_btn = QPushButton(self)
        self.import_preset_btn = QPushButton(self)
        self.recent_sessions_box = QComboBox(self)
        self.segment_geometry_box = QComboBox(self)


class _ApplySignalPanelStub(_SignalPanelStub):
    def _on_mode_changed(self, *_args):
        on_mode_changed(self)


def test_single_method_is_selected_through_separate_method_combo():
    panel = _PanelStub()

    assert set_current_algo_mode(panel, "Contours", emit_signal=False) is True

    assert get_current_algo_ui_mode(panel) == UI_MODE_SINGLE_METHOD
    assert get_current_single_method_key(panel) == "Contours"
    assert get_current_algo_mode_key(panel) == "Contours"
    assert "single_method_row" in get_algo_visible_groups(UI_MODE_SINGLE_METHOD)


def test_point_prompt_surface_is_independent_from_single_method_runtime():
    panel = _PanelStub()
    panel.point_prompt_method_box = QComboBox(panel)
    panel.point_prompt_method_box.addItem("Point provider", "point")

    assert set_current_algo_ui_mode(
        panel,
        UI_MODE_PIPELINE_LINEAR,
        emit_signal=False,
    )
    update_visible_groups_for_mode(panel)
    assert panel.point_prompt_group.isHidden() is False

    assert set_current_algo_ui_mode(
        panel,
        UI_MODE_NO_PROCESSING,
        emit_signal=False,
    )
    update_visible_groups_for_mode(panel)
    assert panel.point_prompt_group.isHidden() is True


def test_graph_mode_is_a_separate_ui_mode_with_pipeline_runtime():
    panel = _PanelStub()

    visible_modes = [
        panel.mode_box.itemData(i, MODE_KEY_ROLE)
        for i in range(panel.mode_box.count())
    ]

    assert UI_MODE_PIPELINE_LINEAR in visible_modes
    assert UI_MODE_PIPELINE_GRAPH in visible_modes
    assert set_current_algo_ui_mode(panel, UI_MODE_PIPELINE_GRAPH, emit_signal=False) is True
    assert get_current_algo_ui_mode(panel) == UI_MODE_PIPELINE_GRAPH
    assert get_current_algo_mode_key(panel) == "Pipeline"


def test_restore_algo_mode_selection_restores_top_level_and_method():
    panel = _PanelStub()

    assert restore_algo_mode_selection(
        panel,
        {
            "ui_mode": UI_MODE_SINGLE_METHOD,
            "single_method": "MSER",
        },
        emit_signal=False,
    )
    assert get_current_algo_mode_key(panel) == "MSER"

    assert restore_algo_mode_selection(
        panel,
        {
            "ui_mode": UI_MODE_PIPELINE_LINEAR,
            "single_method": "Edges",
        },
        emit_signal=False,
    )
    assert get_current_algo_ui_mode(panel) == UI_MODE_PIPELINE_LINEAR
    assert get_current_algo_mode_key(panel) == "Pipeline"

    assert restore_algo_mode_selection(
        panel,
        {
            "ui_mode": UI_MODE_PIPELINE_GRAPH,
            "single_method": "Edges",
        },
        emit_signal=False,
    )
    assert get_current_algo_ui_mode(panel) == UI_MODE_PIPELINE_GRAPH
    assert get_current_algo_mode_key(panel) == "Pipeline"


def test_restore_algo_mode_selection_rejects_unmigrated_cursor_pick_dict():
    panel = _PanelStub()

    assert not restore_algo_mode_selection(
        panel,
        {
            "ui_mode": "cursor_pick",
            "single_method": "Contours",
        },
        emit_signal=False,
    )


def test_visible_group_update_syncs_pipeline_workspace_runtime():
    panel = _PanelStub()

    assert set_current_algo_ui_mode(panel, UI_MODE_PIPELINE_LINEAR, emit_signal=False)
    update_visible_groups_for_mode(panel)
    assert panel.pipeline_editor.runtime_mode == UI_MODE_PIPELINE_LINEAR
    assert panel.pipeline_linear_group.isHidden() is False
    assert panel.pipeline_graph_group.isHidden() is True

    assert set_current_algo_ui_mode(panel, UI_MODE_PIPELINE_GRAPH, emit_signal=False)
    update_visible_groups_for_mode(panel)
    assert panel.pipeline_editor.runtime_mode == UI_MODE_PIPELINE_GRAPH
    assert panel.pipeline_linear_group.isHidden() is True
    assert panel.pipeline_graph_group.isHidden() is False


def test_auto_tune_toolbar_block_shows_for_supported_mode_before_panel_is_shown():
    panel = _PanelStub()

    assert set_current_algo_mode(panel, "Contours", emit_signal=False)

    update_visible_groups_for_mode(panel)

    assert panel.delegate_algo_chk.isHidden() is False
    assert panel.llm_settings_btn.isHidden() is False
    assert panel.auto_tune_toolbar_block.isHidden() is False


def test_supported_method_change_does_not_force_prompt_controls_visible(monkeypatch):
    from vision.auto_tune.config import AutoTuneConfig, TuningMode

    config = AutoTuneConfig()
    config.mode = TuningMode.LLM_ONLY
    config.llm.enabled = True
    monkeypatch.setattr("vision.auto_tune.config.get_config", lambda: config)
    panel = _PanelStub()

    assert set_current_algo_mode(panel, "Contours", emit_signal=False)

    update_visible_groups_for_mode(panel)

    assert panel.delegate_algo_chk.isHidden() is False
    assert panel.auto_apply_future_chk.isChecked() is False
    assert panel.auto_tune_prompt_mode_btn.isHidden() is True
    assert panel.auto_tune_prompt_mic_btn.isHidden() is True


def test_pipeline_editor_requests_shared_auto_recalculation():
    editor = SimpleNamespace(authoring_scope=None)
    requests = []
    editor._panel = SimpleNamespace(
        request_auto_recalculate_result=requests.append,
    )

    PipelineEditor._mark_panel_dirty(editor, maybe_apply=True)

    assert getattr(editor._panel, "_params_dirty", False) is True
    assert requests == ["linear_pipeline_changed"]


def test_pipeline_editor_without_auto_recalculation_callback_only_marks_dirty():
    editor = SimpleNamespace(authoring_scope=None)
    editor._panel = SimpleNamespace()

    PipelineEditor._mark_panel_dirty(editor, maybe_apply=True)

    assert getattr(editor._panel, "_params_dirty", False) is True


def test_method_params_editor_reloads_same_method_for_new_app_mode(monkeypatch):
    class _ScopedSettings:
        def __init__(self):
            self.app_mode = "general"
            self.values = {}

        def get_setting(self, key, default=None, expected_type=None):
            del expected_type
            if key == "cv.app_mode":
                return self.app_mode
            return self.values.get(key, default)

        def set_setting(self, key, value):
            self.values[key] = value
            return True

    method = SimpleNamespace(
        get_params_schema=lambda _panel: (),
        get_default_params=lambda _panel: {},
    )
    resolved = []
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.get_method",
        lambda name, *, cv_mode: resolved.append((name, cv_mode)) or method,
    )
    settings = _ScopedSettings()
    panel = QWidget()
    panel.mw = SimpleNamespace(settings_manager=settings)
    panel._method_params_by_mode = {}
    editor = MethodParamsEditor(panel, include_auto_tune=False)

    editor.set_mode("Shared-Method")
    settings.app_mode = "industrial"
    editor.set_mode("Shared-Method")

    assert resolved[0] == ("Shared-Method", AppMode.GENERAL)
    assert resolved[-1] == ("Shared-Method", AppMode.INDUSTRIAL)
    assert set(resolved) == {
        ("Shared-Method", AppMode.GENERAL),
        ("Shared-Method", AppMode.INDUSTRIAL),
    }
    first_industrial = resolved.index(("Shared-Method", AppMode.INDUSTRIAL))
    assert all(mode is AppMode.INDUSTRIAL for _, mode in resolved[first_industrial:])
    assert "general:Shared-Method" in panel._method_params_by_mode
    assert "industrial:Shared-Method" in panel._method_params_by_mode


def test_pipeline_editor_links_steps_and_preview_with_splitter(monkeypatch):
    monkeypatch.setattr(PipelineEditor, "_load_initial", lambda self: None)

    editor = PipelineEditor(_PipelineEditorPanelStub())

    assert isinstance(editor.pipeline_body_splitter, QSplitter)
    assert editor.pipeline_body_splitter.count() == 2
    assert editor.pipeline_body_splitter.childrenCollapsible() is False
    assert editor.pipeline_steps_pane.minimumWidth() > 0
    assert editor.pipeline_previews_pane.minimumWidth() > 0
    assert editor.stage_gallery_btn.icon().isNull() is False
    assert not editor.stage_gallery_btn.text()
    assert editor.stage_gallery_btn.objectName() == "CVExpandChain"
    assert editor.stage_gallery_btn.width() == 28
    # A compact glyph button: its name lives in the accessible name and tooltip.
    assert not editor.show_step_results_btn.text()
    assert editor.show_step_results_btn.icon().isNull() is False
    assert editor.show_step_results_btn.accessibleName()
    assert editor.show_step_results_btn.toolTip()
    assert not hasattr(editor, "apply_pipeline_btn")


def test_pipeline_editor_get_spec_returns_detached_authority(monkeypatch):
    monkeypatch.setattr(PipelineEditor, "_load_initial", lambda self: None)
    editor = PipelineEditor(_PipelineEditorPanelStub())

    detached = editor.get_spec()
    from screen_selector.cv.pipeline.models import new_step

    detached.steps.append(new_step("canny"))

    assert editor.get_spec().steps == []


def test_pipeline_editor_debounces_auto_save_and_flushes_on_close(
    monkeypatch,
):
    monkeypatch.setattr(PipelineEditor, "_load_initial", lambda self: None)

    class _CountingSettings:
        def __init__(self):
            self.values = {}
            self.set_calls = []

        def set_setting(self, key, value):
            self.set_calls.append(key)
            self.values[key] = value
            return True

    panel = _PipelineEditorPanelStub()
    settings = _CountingSettings()
    panel.mw.settings_manager = settings
    editor = PipelineEditor(panel)
    editor._on_changed()
    editor._on_changed()

    assert settings.set_calls == []
    assert editor._pipeline_save_timer.isActive()

    editor.close()
    QApplication.processEvents()

    assert settings.set_calls == [PIPELINE_SETTINGS_KEY]
    assert not editor._pipeline_save_timer.isActive()


def test_pipeline_editor_failed_save_is_visible_and_retry_succeeds(
    monkeypatch,
):
    monkeypatch.setattr(PipelineEditor, "_load_initial", lambda self: None)

    class _ToggleSettings:
        def __init__(self):
            self.fail = True
            self.values = {}

        def set_setting(self, key, value):
            if self.fail:
                return False
            self.values[key] = value
            return True

    panel = _PipelineEditorPanelStub()
    settings = _ToggleSettings()
    panel.mw.settings_manager = settings
    editor = PipelineEditor(panel)
    editor._schedule_pipeline_save()

    editor._persist_pipeline_spec()

    assert not editor._pipeline_save_timer.isActive()
    assert not editor.pipeline_save_status_label.isHidden()
    assert not editor.retry_pipeline_save_btn.isHidden()

    settings.fail = False
    editor._retry_pipeline_save()

    assert PIPELINE_SETTINGS_KEY in settings.values
    assert editor.pipeline_save_status_label.isHidden()
    assert editor.retry_pipeline_save_btn.isHidden()


def test_pipeline_editor_quarantine_is_visible_and_retry_cannot_overwrite():
    raw = {"json_role": "foreign", "schema_version_semver": "9.0.0"}

    class _Settings:
        def __init__(self):
            self.values = {PIPELINE_SETTINGS_KEY: raw}

        def get_setting(self, key, default=None, expected_type=None):
            return self.values.get(key, default)

        def set_setting(self, key, value):
            self.values[key] = value
            return True

    panel = _PipelineEditorPanelStub()
    settings = _Settings()
    panel.mw.settings_manager = settings
    editor = PipelineEditor(panel)

    assert editor.is_pipeline_artifact_quarantined()
    assert not editor.pipeline_save_status_label.isHidden()
    assert editor.retry_pipeline_save_btn.isHidden()
    assert not editor.recover_pipeline_btn.isHidden()

    editor._retry_pipeline_save()

    assert settings.values[PIPELINE_SETTINGS_KEY] is raw


def test_pipeline_editor_explicit_quarantine_recovery_uses_empty_mode_draft(
    monkeypatch,
):
    raw = {"json_role": "foreign", "schema_version_semver": "9.0.0"}

    class _Settings:
        def __init__(self):
            self.values = {
                "cv.app_mode": "gui_automation",
                PIPELINE_SETTINGS_KEY: raw,
            }

        def get_setting(self, key, default=None, expected_type=None):
            del expected_type
            return self.values.get(key, default)

        def set_setting(self, key, value):
            self.values[key] = value
            return True

    panel = _PipelineEditorPanelStub()
    settings = _Settings()
    panel.mw.settings_manager = settings
    editor = PipelineEditor(panel)
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )

    editor.recover_pipeline_btn.click()

    assert editor.is_pipeline_artifact_quarantined() is False
    assert editor.get_spec().steps == []
    assert settings.values[PIPELINE_SETTINGS_KEY]["cv_mode"] == "gui_automation"
    assert editor.recover_pipeline_btn.isHidden()


def test_pipeline_editor_preserves_invalid_terminal_order(monkeypatch):
    monkeypatch.setattr(PipelineEditor, "_load_initial", lambda self: None)
    editor = PipelineEditor(_PipelineEditorPanelStub())
    from screen_selector.cv.pipeline.models import new_step

    candidate = editor.get_spec()
    candidate.steps = [new_step("text_ocr"), new_step("canny")]
    editor.import_spec(candidate, silent=True)
    committed = editor.get_spec()

    assert [step.type for step in committed.steps] == [
        "text_ocr",
        "canny",
    ]
    assert committed.revision.semantic == 1
    from screen_selector.cv.pipeline.compiler import compile_pipeline_spec

    plan = compile_pipeline_spec(committed)
    assert plan.compatible is False
    assert plan.issue_code == "terminal_sequence_invalid"


def test_pipeline_editor_noop_does_not_publish_changed(monkeypatch):
    monkeypatch.setattr(PipelineEditor, "_load_initial", lambda self: None)
    editor = PipelineEditor(_PipelineEditorPanelStub())
    changed = []
    editor.changed.connect(lambda: changed.append(True))

    editor.import_spec(editor.get_spec(), silent=False)

    assert changed == []
    assert editor.get_pipeline_authority_generation() == 0


def test_pipeline_editor_authority_generation_rejects_aba(monkeypatch):
    monkeypatch.setattr(PipelineEditor, "_load_initial", lambda self: None)
    editor = PipelineEditor(_PipelineEditorPanelStub())
    from screen_selector.cv.pipeline.models import (
        PipelineSpec,
        new_step,
        pipeline_spec_semantic_digest,
    )
    from screen_selector.cv.pipeline.mutation_service import (
        PipelineMutationRejected,
    )
    import pytest

    original = editor.get_spec()
    replacement = PipelineSpec(steps=[new_step("canny")])
    editor.import_spec(replacement, silent=True)
    editor.import_spec(original, silent=True)
    proposed = editor.get_spec()
    proposed.steps.append(new_step("canny"))

    with pytest.raises(PipelineMutationRejected) as exc_info:
        editor.apply_spec_transition(
            proposed,
            expected_spec_id=original.spec_id,
            expected_revision=original.revision,
            expected_semantic_digest=pipeline_spec_semantic_digest(
                original
            ),
            expected_authority_generation=0,
            mutation_identity_policy="preserve",
            silent=True,
        )

    assert exc_info.value.code == "stale_authority_generation"
    assert editor.get_pipeline_authority_generation() == 2


def test_vlm_pipeline_draft_rejects_identity_aba(monkeypatch):
    monkeypatch.setattr(PipelineEditor, "_load_initial", lambda self: None)
    editor = PipelineEditor(_PipelineEditorPanelStub())
    from screen_selector.cv.pipeline.models import PipelineSpec, new_step
    from screen_selector.cv.pipeline.mutation_service import (
        PipelineMutationRejected,
    )
    import pytest

    base_spec = editor.get_spec()
    base_generation = editor.get_pipeline_authority_generation()
    editor.import_spec(
        PipelineSpec(steps=[new_step("canny")]),
        silent=True,
    )
    editor.import_spec(base_spec, silent=True)

    with pytest.raises(PipelineMutationRejected) as exc_info:
        editor._apply_vlm_pipeline_draft(
            PipelineSpec(steps=[new_step("canny")]),
            base_spec=base_spec,
            base_generation=base_generation,
        )

    assert exc_info.value.code == "stale_authority_generation"
    assert editor.get_spec().spec_id == base_spec.spec_id
    assert editor.get_spec().steps == []
    assert editor.get_pipeline_authority_generation() == 2


def test_vlm_pipeline_draft_uses_workspace_owned_pair_transition(monkeypatch):
    monkeypatch.setattr(PipelineEditor, "_load_initial", lambda self: None)
    from screen_selector.cv.pipeline.models import PipelineSpec, new_step

    panel = _PipelineEditorPanelStub()
    editor = PipelineEditor(panel)
    calls = []

    workspace = SimpleNamespace(
        linear_editor=editor,
        apply_spec_transition=lambda spec, **kwargs: calls.append(
            (spec, kwargs)
        )
        or "prepared",
    )
    panel.pipeline_editor = workspace
    base_spec = editor.get_spec()

    result = editor._apply_vlm_pipeline_draft(
        PipelineSpec(steps=[new_step("canny")]),
        base_spec=base_spec,
        base_generation=editor.get_pipeline_authority_generation(),
    )

    assert result == "prepared"
    assert len(calls) == 1
    assert calls[0][1]["require_graph_reconciliation_success"] is True
    assert calls[0][1]["mutation_origin"] == "vlm"


def test_pipeline_editor_rolls_back_authority_when_rebind_fails(
    monkeypatch,
):
    monkeypatch.setattr(PipelineEditor, "_load_initial", lambda self: None)
    editor = PipelineEditor(_PipelineEditorPanelStub())
    from screen_selector.cv.pipeline.models import new_step
    import pytest

    candidate = editor.get_spec()
    candidate.steps.append(new_step("canny"))
    reload_calls = 0

    def _reload(*, select_first=False):
        nonlocal reload_calls
        reload_calls += 1
        if reload_calls == 1:
            raise RuntimeError("rebind failed")

    monkeypatch.setattr(editor, "_reload_list", _reload)

    with pytest.raises(RuntimeError, match="rebind failed"):
        editor.import_spec(candidate, silent=True)

    assert editor.get_spec().steps == []
    assert editor.get_pipeline_authority_generation() == 0
    assert reload_calls == 2


def test_pipeline_vlm_split_button_hides_dictation_when_prompt_off():
    editor = _build_pipeline_vlm_button_editor(mode="off")

    editor._refresh_pipeline_vlm_prompt_controls()
    editor._on_pipeline_vlm_button_clicked()

    assert editor.pipeline_vlm_btn.text() == "VLM-сборка"
    assert editor.build_calls == [True]
    menu_texts = [
        action.text()
        for action in editor.pipeline_vlm_prompt_menu.actions()
        if action.text()
    ]
    assert "Собрать без новой диктовки" not in menu_texts


def test_pipeline_vlm_split_button_dictates_before_build_when_prompt_enabled(monkeypatch):
    editor = _build_pipeline_vlm_button_editor(mode="once")
    dictation_calls = []

    def _fake_start_dictation(panel, *, allow_without_auto_tune_controls, on_prompt_changed):
        dictation_calls.append(allow_without_auto_tune_controls)
        panel._auto_tune_prompt_text = "find selected button"
        on_prompt_changed(panel._auto_tune_prompt_text)

    monkeypatch.setattr(
        "screen_selector.cv.pipeline.ui.editor_widget.start_auto_tune_prompt_dictation",
        _fake_start_dictation,
    )

    editor._refresh_pipeline_vlm_prompt_controls()
    editor._on_pipeline_vlm_button_clicked()

    assert editor.pipeline_vlm_btn.text() == "VLM + голос"
    assert dictation_calls == [True]
    assert editor.build_calls == [True]
    assert "find selected button" in editor.pipeline_vlm_btn.toolTip()


def test_pipeline_vlm_split_menu_switches_prompt_mode():
    editor = _build_pipeline_vlm_button_editor(mode="off")

    editor._refresh_pipeline_vlm_prompt_controls()
    actions = {
        action.text(): action
        for action in editor.pipeline_vlm_prompt_menu.actions()
        if action.text()
    }
    actions["Prompt 1 раз"].trigger()

    assert editor._panel._auto_tune_prompt_mode == "once"
    assert editor.pipeline_vlm_btn.text() == "VLM + голос"


def test_mode_and_single_method_combo_changes_are_connected_to_on_mode_changed():
    panel = _SignalPanelStub()
    connect_preset_signals(panel)

    mode_calls_before = panel.mode_change_calls
    assert set_current_algo_ui_mode(panel, UI_MODE_PIPELINE_LINEAR, emit_signal=True)
    assert panel.mode_change_calls > mode_calls_before

    mode_calls_before = panel.mode_change_calls
    assert set_current_algo_mode(panel, "Contours", emit_signal=True)
    assert panel.mode_change_calls > mode_calls_before


def test_empty_linear_mode_selection_skips_apply_but_single_method_runs():
    panel = _ApplySignalPanelStub()
    connect_preset_signals(panel)

    assert set_current_algo_ui_mode(panel, UI_MODE_PIPELINE_LINEAR, emit_signal=True)
    assert panel.apply_calls == []
    assert "Добавьте" in panel.metrics_label.text()

    assert set_current_algo_mode(panel, "Contours", emit_signal=True)
    assert len(panel.apply_calls) == 1


def test_pipeline_editor_run_linear_pipeline_restores_auto_save_flag_after_runner_failure():
    editor = SimpleNamespace()
    editor._panel = SimpleNamespace(_auto_save_on_apply=True)

    class _BrokenWorkspace:
        @staticmethod
        def run_linear_pipeline(*, force_save: bool):
            raise RuntimeError("boom")

    editor._panel.pipeline_editor = _BrokenWorkspace()

    PipelineEditor._run_linear_pipeline(editor, force_save=True, ensure_auto_save=False)

    assert editor._panel._auto_save_on_apply is True


def test_invalid_top_level_mode_does_not_fallback_to_single_method():
    panel = _PanelStub()
    panel.mode_box.addItem("broken", "broken_mode")
    panel.mode_box.setCurrentIndex(panel.mode_box.count() - 1)

    assert get_current_algo_ui_mode(panel) == UI_MODE_INVALID
    assert get_current_algo_mode_key(panel) == ALGO_MODE_INVALID
    assert get_algo_visible_groups(get_current_algo_ui_mode(panel)) == []


def test_on_mode_changed_for_invalid_mode_stops_before_apply():
    panel = _PanelStub()
    panel.mode_box.addItem("broken", "broken_mode")
    panel.mode_box.setCurrentIndex(panel.mode_box.count() - 1)

    on_mode_changed(panel)

    assert get_current_algo_ui_mode(panel) == UI_MODE_INVALID
    assert panel.apply_calls == []
    assert panel.metrics_label.text()


def test_object_analysis_state_mode_projection_does_not_recalculate():
    panel = _PanelStub()
    panel._restoring_selection_analysis_state = True

    on_mode_changed(panel)

    assert panel.apply_calls == []
