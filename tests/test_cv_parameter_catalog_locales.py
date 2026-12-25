"""Real compiled catalogs must translate CV schemas without changing authored data."""
from pathlib import Path
import pytest
from PySide6.QtCore import QTranslator
from PySide6.QtWidgets import QApplication, QVBoxLayout
from screen_selector.cv.methods.core.params_editor import MethodParamsEditor
from screen_selector.cv.methods.core.registry import get_method
from tests.test_method_params_editor import _PanelStub


@pytest.mark.parametrize("mode,param,value,english,chinese", [
    ("Contours", "threshold1", 20, "Threshold 1", "阈值 1"),
    ("Contours", "contour_area_min", 3000., "Area min", "最小面积"),
    ("Seg-GrabCut", "iterations", 4, "Iterations", "迭代次数"),
    ("Seg-GrabCut", "close_k", 3, "Close", "闭运算"),
])
def test_compiled_schema_labels_switch_without_value_changes(qtbot, mode, param, value, english, chinese):
    panel = _PanelStub()
    qtbot.addWidget(panel)
    editor = MethodParamsEditor(panel, include_auto_tune=False)
    QVBoxLayout(panel).addWidget(editor)
    editor.set_mode(mode)
    editor.update_params({param: value})
    baseline = editor.get_params()
    defaults = dict(editor._defaults)
    panel.resize(460, 800)
    panel.show()
    app = QApplication.instance()
    for locale, expected in (("zh_CN", chinese), ("en_US", english), ("zh_CN", chinese)):
        translator = QTranslator()
        assert translator.load(str(Path(__file__).parents[1] / "i18n" / f"{locale}_auto.qm"))
        app.installTranslator(translator)
        try:
            editor.retranslate_ui()
            control = editor.parameter_widget(param)
            assert control.accessibleName() == expected
            assert editor._form.labelForField(editor._widgets[param]).text() == expected
            assert editor.get_params() == baseline
            assert editor._defaults == defaults
            assert editor.minimumSizeHint().width() <= 460
            assert all(not any("\u0400" <= c <= "\u04ff" for c in p.label)
                       for p in editor._schema)
        finally:
            app.removeTranslator(translator)


def test_method_display_names_switch_without_descriptor_identity_change(qtbot):
    from screen_selector.cv.methods.contours.method import ContoursCVMethod
    from screen_selector.cv.methods.seg_grabcut.method import GrabCutCVMethod
    from screen_selector.cv.methods.lighting.method import LightingCVMethod
    methods = [(ContoursCVMethod(), "轮廓"), (GrabCutCVMethod(), "分割（GrabCut）")]
    before = [(m.name, m.step_type, m.get_default_params(None)) for m, _ in methods]
    translator = QTranslator()
    assert translator.load(str(Path(__file__).parents[1] / "i18n/zh_CN_auto.qm"))
    app = QApplication.instance()
    app.installTranslator(translator)
    try:
        for m, expected in methods:
            assert m.display_name == expected
            assert m.get_descriptor().display_name == expected
        assert [(m.name, m.step_type, m.get_default_params(None)) for m, _ in methods] == before
    finally:
        app.removeTranslator(translator)
