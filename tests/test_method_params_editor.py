import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtWidgets import QApplication, QWidget

from screen_selector.cv.auto_tune.apply_params import apply_auto_tuned_params
from screen_selector.cv.methods.core.output_modes import build_output_preview_bundle
from screen_selector.cv.methods.core.params_editor import MethodParamsEditor
from screen_selector.cv.methods.core.schema import ParamDef


_APP = QApplication.instance() or QApplication([])


def test_parameter_help_follows_keyboard_focus_and_rebuild(qtbot):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QVBoxLayout

    panel = _PanelStub()
    qtbot.addWidget(panel)
    layout = QVBoxLayout(panel)
    editor = MethodParamsEditor(panel, include_auto_tune=False)
    layout.addWidget(editor)
    editor.set_mode("Edges")
    panel.resize(360, 480)
    panel.show()
    spin = editor.parameter_widget("threshold1")
    assert spin.objectName() == "cvParam_threshold1_input"
    spin.setFocus(Qt.FocusReason.TabFocusReason)
    qtbot.waitUntil(lambda: editor.parameter_help.isVisible())
    assert spin.accessibleDescription() in editor.parameter_help.text()
    assert editor._form.labelForField(editor._widgets["threshold1"]).buddy() is spin

    checkbox = editor.parameter_widget("l2gradient")
    checkbox.setFocus(Qt.FocusReason.TabFocusReason)
    qtbot.waitUntil(lambda: checkbox.hasFocus())
    assert checkbox.accessibleDescription() in editor.parameter_help.text()
    before = editor.get_params()
    editor.retranslate_ui()
    qtbot.waitUntil(lambda: editor.parameter_widget("l2gradient").hasFocus())
    assert editor.get_params() == before
    assert editor.parameter_widget("l2gradient") is not checkbox
    assert editor.parameter_widget("missing") is None
    editor.set_mode("")
    assert editor.parameter_widget("threshold1") is None
    assert editor.parameter_help.isHidden()


def test_parameter_help_and_values_survive_supported_languages(qtbot):
    from pathlib import Path
    from PySide6.QtCore import QTranslator, Qt
    from PySide6.QtWidgets import QCheckBox, QVBoxLayout

    panel = _PanelStub()
    qtbot.addWidget(panel)
    editor = MethodParamsEditor(panel, include_auto_tune=False)
    QVBoxLayout(panel).addWidget(editor)
    editor.set_mode("Edges")
    editor.update_params({"threshold1": 0, "blur": 0})
    panel.resize(360, 520)
    panel.show()
    for locale, expected in (("en_US", "Lower threshold"), ("zh_CN", "低阈值"), ("ru_RU", "Нижний порог")):
        translator = QTranslator()
        assert translator.load(str(Path(__file__).parents[1] / "i18n" / f"{locale}_auto.qm"))
        _APP.installTranslator(translator)
        try:
            editor.retranslate_ui()
            spin = editor.parameter_widget("threshold1")
            spin.setFocus(Qt.FocusReason.TabFocusReason)
            qtbot.waitUntil(lambda: expected in editor.parameter_help.text())
            assert spin.accessibleName() == expected
            assert editor.get_params()["threshold1"] == editor.get_params()["blur"] == 0
            outputs = editor.parameter_widget("output_mode")
            assert all(c.accessibleDescription() for c in outputs.findChildren(QCheckBox))
            assert editor.minimumSizeHint().width() <= 360
        finally:
            _APP.removeTranslator(translator)


class _PanelStub(QWidget):
    def __init__(self):
        super().__init__()
        self._params_dirty = False
        self._method_params_by_mode = {}
        self.mw = SimpleNamespace(
            settings_manager=SimpleNamespace(
                get_setting=lambda key, default=None, expected_type=None: (
                    "general" if key == "cv.app_mode" else default
                ),
                set_setting=lambda _key, _value: True,
            )
        )

    def _mark_params_dirty(self):
        self._params_dirty = True


def test_method_params_retranslate_preserves_draft_and_refreshes_schema(
    monkeypatch,
    qtbot,
):
    language = {"label": "first"}

    class _LocalizedStringMethod:
        def get_params_schema(self, _panel):
            return (
                ParamDef(
                    "query",
                    f"{language['label']}:query",
                    "str",
                    "stored",
                ),
            )

        def get_default_params(self, _panel):
            return {"query": "stored"}

    method = _LocalizedStringMethod()
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.params_editor.get_method",
        lambda mode, *, cv_mode: (
            method if mode == "Localized" and cv_mode.value == "general" else None
        ),
    )
    panel = _PanelStub()
    qtbot.addWidget(panel)
    editor = MethodParamsEditor(panel, include_auto_tune=False)
    editor.set_mode("Localized")
    line_edit = editor._widgets["query"]
    line_edit.setText("unfinished draft")
    line_edit.setModified(True)
    line_edit.setCursorPosition(6)

    language["label"] = "second"
    editor.retranslate_ui()

    translated_edit = editor._widgets["query"]
    assert translated_edit is not line_edit
    assert translated_edit.text() == "unfinished draft"
    assert translated_edit.isModified() is True
    assert translated_edit.cursorPosition() == 6
    assert editor._form.labelForField(translated_edit).text() == "second:query"
    assert editor.get_params()["query"] == "stored"

    translated_edit.editingFinished.emit()

    assert editor.get_params()["query"] == "unfinished draft"
    assert panel._method_params_by_mode["general:Localized"]["query"] == (
        "unfinished draft"
    )


def test_switching_method_inside_numeric_signal_defers_old_control_disposal(qtbot):
    from shiboken6 import isValid

    panel = _PanelStub()
    qtbot.addWidget(panel)
    editor = MethodParamsEditor(panel, include_auto_tune=False)
    editor.set_mode("Edges")
    old_control = editor._widgets["threshold1"]
    old_spin = old_control.primary_widget()
    old_spin.valueChanged.connect(lambda _value: editor.set_mode("AdaptiveThreshold"))

    old_spin.setValue(77)

    assert editor.get_mode() == "AdaptiveThreshold"
    assert "threshold1" not in editor.get_params()
    assert isValid(old_spin)  # The signal sender survives its active call stack.
    qtbot.waitUntil(lambda: not isValid(old_spin))
    assert not isValid(old_control)


def test_method_params_editor_normalizes_choice_values_and_drops_unknown_keys():
    panel = _PanelStub()
    editor = MethodParamsEditor(panel)
    editor.set_mode("Connected-Components")

    editor.apply_external_params(
        {
            "thresh_method": "ADAPTIVE",
            "area_min": 11,
            "area_max": 99,
            "unused_legacy_key": 123,
        }
    )

    params = editor.get_params()
    assert params["thresh_method"] == "adaptive"
    assert params["area_min"] == 11
    assert params["area_max"] == 99
    assert "unused_legacy_key" not in params
    assert panel._params_dirty is True


def test_method_params_editor_applies_external_params_through_boundary_normalizer():
    panel = _PanelStub()
    editor = MethodParamsEditor(panel)
    editor.set_mode("Color-KMeans")
    editor.apply_external_params({"kmeans_k": 4, "space": "hsv", "pick": "LARGEST"})

    params = editor.get_params()
    assert params["k"] == 4
    assert params["space"] == "HSV"
    assert params["pick"] == "largest"


def test_method_params_editor_converts_legacy_output_mode_shapes_to_multi_select():
    panel = _PanelStub()
    panel._method_params_by_mode["general:Edges"] = {"simple_cut": True}

    editor = MethodParamsEditor(panel)
    editor.set_mode("Edges")

    params = editor.get_params()
    assert params["output_mode"] == ["cutout"]
    assert "simple_cut" not in params

    editor.apply_external_params({"output_mode": "grayscale"})
    params = editor.get_params()
    assert params["output_mode"] == ["grayscale"]


def test_method_params_editor_exposes_local_vlm_auto_tune_controls():
    panel = _PanelStub()
    editor = MethodParamsEditor(panel)
    editor.set_mode("Contours")

    assert editor._auto_tune_controls.auto_tune_btn.text() == "Подобрать VLM"
    assert editor._auto_tune_controls.auto_tune_btn.isEnabled() is True


def test_build_output_preview_bundle_expands_preview_for_multi_select():
    roi = np.zeros((12, 16, 3), dtype=np.uint8)
    roi[:, :, 1] = 180
    mask = np.zeros((12, 16), dtype=np.uint8)
    mask[2:10, 4:12] = 255

    preview, tiles = build_output_preview_bundle(
        roi,
        mask,
        ["binary", "grayscale", "cutout"],
    )

    assert preview is not None
    assert len(tiles) == 3
    assert {tile["mode"] for tile in tiles} == {"binary", "grayscale", "cutout"}
    assert preview.width() > 16


def test_method_params_editor_supports_chip_style_multi_choice_updates():
    panel = _PanelStub()
    editor = MethodParamsEditor(panel)
    received = []
    editor.params_changed.connect(
        lambda mode, params: received.append((mode, dict(params)))
    )

    editor.set_mode("Edges")

    assert received
    assert received[-1][0] == "Edges"
    assert editor.get_params()["output_mode"] == ["binary"]

    assert editor.set_multi_choice_choice_state("output_mode", "grayscale", True) is True
    assert set(editor.get_params()["output_mode"]) == {"binary", "grayscale"}

    assert editor.set_multi_choice_choice_state("output_mode", "binary", False) is True
    assert editor.get_params()["output_mode"] == ["grayscale"]

    assert editor.set_multi_choice_choice_state("output_mode", "grayscale", False) is False
    assert editor.get_params()["output_mode"] == ["grayscale"]


def test_apply_auto_tuned_params_updates_method_editor_for_ui_tuning_flow():
    panel = _PanelStub()
    panel.method_params_editor = MethodParamsEditor(panel)

    ok = apply_auto_tuned_params(
        panel,
        "Contours",
        {
            "threshold1": 25,
            "threshold2": 90,
            "area_min": 12,
            "area_max": 34,
            "circularity_min": 0.4,
        },
    )

    assert ok is True
    params = panel.method_params_editor.get_params()
    assert params["threshold1"] == 25
    assert params["threshold2"] == 90
    assert params["contour_area_min"] == 12.0
    assert params["contour_area_max"] == 34.0
    assert params["contour_circ_min"] == 0.4
    assert "area_min" not in params
    assert "area_max" not in params
    assert "circularity_min" not in params


def test_apply_auto_tuned_params_preserves_requested_output_modes_when_llm_omits_them():
    panel = _PanelStub()
    panel.method_params_editor = MethodParamsEditor(panel)

    ok = apply_auto_tuned_params(
        panel,
        "Edges",
        {
            "threshold1": 25,
            "threshold2": 90,
        },
        preserved_output_modes=("grayscale", "cutout"),
    )

    assert ok is True
    params = panel.method_params_editor.get_params()
    assert params["output_mode"] == ["grayscale", "cutout"]


def test_apply_auto_tuned_params_keeps_user_output_modes_when_llm_returns_different_modes():
    panel = _PanelStub()
    panel.method_params_editor = MethodParamsEditor(panel)

    ok = apply_auto_tuned_params(
        panel,
        "Seg-GrabCut",
        {
            "iterations": 7,
            "output_mode": ["binary"],
        },
        preserved_output_modes=("cutout",),
    )

    assert ok is True
    params = panel.method_params_editor.get_params()
    assert params["iterations"] == 7
    assert params["output_mode"] == ["cutout"]


def test_apply_auto_tuned_params_for_text_ocr_injects_auto_language_when_missing():
    panel = _PanelStub()
    panel.method_params_editor = MethodParamsEditor(panel)

    ok = apply_auto_tuned_params(
        panel,
        "Text / OCR",
        {
            "ocr_psm": 7,
            "ocr_conf_min": 50,
        },
    )

    assert ok is True
    params = panel.method_params_editor.get_params()
    assert params["psm"] == 7
    assert params["conf_min"] == 50
    assert params["language"] == "auto"
