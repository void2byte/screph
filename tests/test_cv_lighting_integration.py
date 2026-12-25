from copy import deepcopy
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtWidgets import QComboBox, QDialog, QVBoxLayout, QWidget

from screen_selector.cv.lighting import integration
from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot


@pytest.fixture
def lighting_owner(monkeypatch, qtbot):
    state = SimpleNamespace(
        image=np.full((12, 18, 3), 80, dtype=np.uint8), revision=1,
        mask=None, full=False, scope={"generation": 1}, key="selection-1",
        rect=(3, 2, 8, 6), has_selection=True,
    )

    class Editor(QWidget):
        def __init__(self):
            super().__init__()
            self._cv_mode = "general"
            self.mode = "Lighting"
            self.params = {"gamma": 1.0}
            self.commits = []

        def get_mode(self):
            return self.mode

        def get_params(self):
            return deepcopy(self.params)

        def apply_external_params(self, params):
            self.commits.append(deepcopy(params))
            self.params = deepcopy(params)

    editor = Editor()
    qtbot.addWidget(editor)

    def snapshot(_panel, *, selected=False):
        if selected and not state.has_selection:
            return None
        x, y, width, height = state.rect if selected else (0, 0, 18, 12)
        return CVPanelInputSnapshot(
            image=state.image[y:y + height, x:x + width], rect=(x, y, width, height), canonical_source_ref="fixture",
            source_revision=state.revision, context_revision=1,
            scope_token=state.scope, roi_shape_mask=state.mask if selected else None,
        )

    panel = SimpleNamespace(
        method_params_editor=editor,
        context_ports=SimpleNamespace(input=SimpleNamespace(
            capture_selected_roi=lambda panel: snapshot(panel, selected=True),
            capture_full_image=snapshot, capture_full_material=snapshot,
        )),
        apply_to_full_image_chk=SimpleNamespace(isChecked=lambda: state.full),
        current_selection_context_token=lambda: SimpleNamespace(stable_key=state.key),
        apply=lambda: pytest.fail("Accept must not run CV"),
    )
    editor._panel = panel
    monkeypatch.setattr(integration, "get_current_algo_ui_mode", lambda _panel: "single_method")
    monkeypatch.setattr(integration, "get_current_single_method_key", lambda _panel: "Lighting")
    method = SimpleNamespace(step_type="image_lighting")
    monkeypatch.setattr(integration, "get_method", lambda *args, **kwargs: method)
    warnings = []
    from ui_common import notifications
    monkeypatch.setattr(notifications, "warning", lambda *args: warnings.append(args[-1]))
    return editor, state, warnings


def _fake_dialog(monkeypatch, *, accepted, during_exec=None):
    from screen_selector.cv.lighting import dialog as dialog_module

    class Dialog:
        def __init__(self, image, params, parent=None, **kwargs):
            assert not image.flags.writeable
            self.params = deepcopy(params)
            self.params["gamma"] = 0.7
            self.fullscreen = False
            self.closed = False

        def showFullScreen(self):
            self.fullscreen = True

        def exec(self):
            assert self.fullscreen
            if during_exec:
                during_exec()
            return QDialog.DialogCode.Accepted if accepted else QDialog.DialogCode.Rejected

        def get_params(self):
            return self.params

        def close(self):
            self.closed = True

        def deleteLater(self):
            assert self.closed

    monkeypatch.setattr(dialog_module, "LightingDialog", Dialog)


def test_lighting_cancel_preserves_params_and_source(lighting_owner, monkeypatch):
    editor, state, warnings = lighting_owner
    original = state.image.copy()
    _fake_dialog(monkeypatch, accepted=False)
    assert integration.open_lighting_editor(editor) is False
    assert editor.params == {"gamma": 1.0}
    assert editor.commits == []
    assert np.array_equal(state.image, original)
    assert not warnings


def test_lighting_accept_commits_params_only(lighting_owner, monkeypatch):
    editor, state, warnings = lighting_owner
    _fake_dialog(monkeypatch, accepted=True)
    assert integration.open_lighting_editor(editor) is True
    assert editor.commits == [{"gamma": 0.7}]
    assert np.all(state.image == 80)
    assert not warnings


@pytest.mark.parametrize("change", ["pixels", "roi_pixels", "rect", "revision", "scope", "params", "full", "selection", "editor"])
def test_lighting_accept_rejects_stale_owner(lighting_owner, monkeypatch, change):
    editor, state, warnings = lighting_owner

    def mutate():
        if change == "pixels":
            state.image[0, 0] = 20
        elif change == "roi_pixels":
            state.image[3, 4] = 20
        elif change == "rect":
            state.rect = (4, 2, 8, 6)
        elif change == "revision":
            state.revision += 1
        elif change == "scope":
            state.scope["generation"] += 1
        elif change == "params":
            editor.params["gamma"] = 1.2
        elif change == "full":
            state.full = True
        elif change == "selection":
            state.key = "selection-2"
        elif change == "editor":
            editor._panel.method_params_editor = object()

    _fake_dialog(monkeypatch, accepted=True, during_exec=mutate)
    assert integration.open_lighting_editor(editor) is False
    assert not editor.commits
    assert warnings


def test_lighting_snapshot_detaches_pixels_and_rejects_shape_roi(lighting_owner):
    editor, state, _ = lighting_owner
    context = integration.LightingDraftContext(editor)
    state.image[0, 0] = 1
    assert np.all(context.image == 80)
    state.mask = np.ones((6, 8), dtype=np.uint8)
    state.mask[0, 0] = 0
    with pytest.raises(integration.LightingContextError, match="маски"):
        integration.LightingDraftContext(editor)


def test_lighting_pixel_budget_precedes_draft_allocation(lighting_owner, monkeypatch):
    editor, _, _ = lighting_owner
    monkeypatch.setattr(integration, "MAX_LIGHTING_PIXELS", 10)
    with pytest.raises(integration.LightingContextError, match="мегапикселей"):
        integration.LightingDraftContext(editor)


def test_roi_opens_with_full_material_and_detached_selection_without_changing_scope(lighting_owner):
    editor, state, _ = lighting_owner
    context = integration.LightingDraftContext(editor)
    assert not context.full_image and not state.full
    assert context.image.shape == (12, 18, 3)
    assert context.selection_rect == (3, 2, 8, 6)
    assert context.validate()
    assert not state.full


def test_no_selection_can_inspect_full_context_but_does_not_change_cv_scope(lighting_owner):
    editor, state, _ = lighting_owner
    state.has_selection = False
    context = integration.LightingDraftContext(editor)
    assert context.selection_rect is None
    assert context.source_label == "Область не выбрана"
    assert context.image.shape == state.image.shape
    assert not state.full
    assert context.validate()
    state.has_selection = True
    with pytest.raises(integration.LightingContextError):
        context.validate()


@pytest.mark.parametrize("mismatch", ["pixels", "source", "pane", "rect"])
def test_roi_and_context_must_belong_to_the_same_exact_material(lighting_owner, mismatch):
    from dataclasses import replace
    editor, _, _ = lighting_owner
    port = editor._panel.context_ports.input
    selected = port.capture_selected_roi(editor._panel)
    patch = {"pixels": {"image": selected.image + 1}, "source": {"canonical_source_ref": "other"},
             "pane": {"pane_id": "other"}, "rect": {"rect": (30, 2, 8, 6)}}[mismatch]
    port.capture_selected_roi = lambda _panel: replace(selected, **patch)
    with pytest.raises(integration.LightingContextError):
        integration.LightingDraftContext(editor)


@pytest.mark.parametrize("presentation", [False, True])
def test_lighting_full_image_uses_owner_port_without_roi_fallback(lighting_owner, presentation):
    from screen_selector.cv.panel.roles import CVPanelRole
    editor, state, _ = lighting_owner
    state.full = not presentation
    if presentation:
        editor._panel.execution_context = SimpleNamespace(
            role=CVPanelRole.PRESENTATION_FULL_IMAGE, owner_id="presentation-fixture",
        )
    port = editor._panel.context_ports.input
    port.capture_selected_roi = lambda _panel: pytest.fail("Full input must not capture selected ROI")
    context = integration.LightingDraftContext(editor)
    assert context.full_image
    assert np.array_equal(context.image, state.image)
    assert context.validate()
    port.capture_full_image = lambda _panel: None
    with pytest.raises(integration.LightingContextError):
        context.validate()


def test_lighting_proxy_and_chain_do_not_receive_editor(lighting_owner, monkeypatch):
    editor, _, _ = lighting_owner
    editor._panel.method_params_editor = object()
    assert integration.lighting_editor_unavailable_reason(editor)
    editor._panel.method_params_editor = editor
    monkeypatch.setattr(integration, "get_current_algo_ui_mode", lambda _panel: "pipeline_linear")
    assert integration.lighting_editor_unavailable_reason(editor)


def test_lighting_button_survives_schema_and_language_refresh(qtbot, monkeypatch):
    from screen_selector.cv.methods.core import params_editor
    from screen_selector.cv.methods.core.schema import ParamDef
    from screen_selector.cv.panel.constants import MODE_KEY_ROLE, get_current_single_method_key

    panel = QWidget()
    qtbot.addWidget(panel)
    panel.context_ports = SimpleNamespace(input=object())
    panel._mark_params_dirty = lambda: None
    panel.mode_box = QComboBox(panel)
    panel.mode_box.addItem("Одна операция")
    panel.mode_box.setItemData(0, "single_method", MODE_KEY_ROLE)
    panel.single_method_box = QComboBox(panel)
    for key in ("Other", "Lighting"):
        panel.single_method_box.addItem(key)
        panel.single_method_box.setItemData(panel.single_method_box.count() - 1, key, MODE_KEY_ROLE)
    method = SimpleNamespace(
        step_type="image_lighting",
        get_params_schema=lambda _panel: (ParamDef("gamma", "Гамма", "float", 1.0, 0.2, 3.0, 0.1),),
        get_default_params=lambda _panel: {"gamma": 1.0},
    )
    other_method = SimpleNamespace(**vars(method))
    other_method.step_type = "other"
    resolve_method = lambda name, **_kwargs: method if name == "Lighting" else other_method
    monkeypatch.setattr(params_editor, "get_method", resolve_method)
    monkeypatch.setattr(integration, "get_method", resolve_method)
    monkeypatch.setattr(params_editor, "cv_method_catalog_mode_for_panel", lambda *_args, **_kwargs: "general")
    monkeypatch.setattr(params_editor, "load_method_params", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(params_editor, "save_method_params", lambda *_args, **_kwargs: None)
    editor = params_editor.MethodParamsEditor(panel, include_auto_tune=False)
    panel.method_params_editor = editor
    QVBoxLayout(panel).addWidget(editor)
    editor.set_mode("Other")
    # Production sync_mode / _on_mode_changed read currentData in this signal:
    # the selector must already expose Lighting when the form is rendered.
    panel.single_method_box.currentIndexChanged.connect(
        lambda _index: editor.set_mode(get_current_single_method_key(panel))
    )
    panel.single_method_box.setCurrentIndex(1)
    panel.show()
    assert editor.lighting_editor_button.isVisible()
    assert editor.lighting_editor_button.isEnabled()
    editor.update_params({"gamma": 0.8})
    editor.retranslate_ui()
    assert editor.lighting_editor_button.isVisible()
    assert editor.lighting_editor_button.objectName() == "cvLightingEditor"
    assert editor.lighting_editor_button.accessibleName()
    assert editor.get_params()["gamma"] == 0.8
    method.step_type = "other"
    editor._render()
    assert not editor.lighting_editor_button.isVisible()
