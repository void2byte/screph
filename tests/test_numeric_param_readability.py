from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from PySide6.QtCore import QLocale, Qt
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import (
    QApplication,
    QFormLayout,
    QStyle,
    QStyleFactory,
    QStyleOptionFrame,
    QWidget,
)

from gui.theme import GLOBAL_THEME_RULES
from screen_selector.cv.methods.core.schema import ParamDef
from screen_selector.shared.widgets.scrub_spinbox import NumericParamControl


@pytest.fixture(autouse=True)
def _installed_windows_font(qapp):
    # The offscreen backend does not discover Windows system fonts itself.
    path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/segoeui.ttf"
    if not path.is_file():
        pytest.skip("Installed Segoe UI font is unavailable")
    paths = [path, path.with_name("seguisym.ttf")]
    font_ids = [QFontDatabase.addApplicationFont(str(item)) for item in paths]
    assert all(font_id >= 0 for font_id in font_ids)
    yield
    for font_id in font_ids:
        QFontDatabase.removeApplicationFont(font_id)


def _native_host(qtbot, *, themed=False):
    host = QWidget()
    qtbot.addWidget(host)
    host.setFont(QFont("Segoe UI", 9))
    # WindowsVista needs an HWND; the Windows Qt style also paints offscreen.
    style = QStyleFactory.create("Windows")
    if style is None:
        pytest.skip("Windows native Qt style is unavailable")
    style.setParent(host)
    host.setStyle(style)
    if themed:
        host.setStyleSheet(GLOBAL_THEME_RULES)
    form = QFormLayout(host)
    return host, form, style


def _add_control(host, form, style, label, param, value, locale):
    control = NumericParamControl(param, value, host)
    control.setObjectName(label)
    control.primary_widget().setStyle(style)
    control.primary_widget().setLocale(QLocale(locale))
    form.addRow(label, control)
    return control


def _geometry(control):
    spin = control.primary_widget()
    editor = spin.lineEdit()
    option = QStyleOptionFrame()
    editor.initStyleOption(option)
    contents = editor.style().subElementRect(
        QStyle.SubElement.SE_LineEditContents, option, editor
    )
    margins = editor.textMargins()
    return {
        "text": editor.displayText(),
        "text_width": editor.fontMetrics().horizontalAdvance(editor.displayText()),
        # QLineEdit reserves two pixels at each side of its text viewport.
        "available_width": contents.width() - margins.left() - margins.right() - 4,
        "editor_width": editor.width(),
        "spin_width": spin.width(),
        "spin_size_hint": spin.sizeHint().width(),
        "spin_minimum_size_hint": spin.minimumSizeHint().width(),
        "spin_minimum_width": spin.minimumWidth(),
        "spin_maximum_width": spin.maximumWidth(),
        "control_width": control.width(),
        "control_minimum_size_hint": control.minimumSizeHint().width(),
        "host_width": control.window().width(),
        "font": editor.font().toString(),
        "locale": spin.locale().name(),
        "style": spin.style().objectName(),
        "value": control.value(),
    }


def _capture(qtbot, host, controls, directory, name):
    def readable():
        for control in controls:
            row = _geometry(control)
            assert row["text_width"] <= row["available_width"], row
            assert row["control_width"] >= row["control_minimum_size_hint"], row

    try:
        # Geometry changes propagate through nested layouts on the event loop.
        qtbot.waitUntil(readable, timeout=1500)
    finally:
        rows = {control.objectName(): _geometry(control) for control in controls}
        (directory / f"{name}.json").write_text(
            json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        assert host.grab().save(str(directory / f"{name}.png"))
    return rows


@pytest.mark.parametrize("themed", [False, True], ids=["native", "screph-theme"])
def test_numeric_display_is_readable(qtbot, tmp_path, themed):
    host, form, style = _native_host(qtbot, themed=themed)
    ratio = ParamDef("threshold", "Threshold", "float", 0.35, 0.0, 1.0, 0.01)
    controls = [
        _add_control(host, form, style, "RU threshold", ratio, 0.35, "ru_RU"),
        _add_control(host, form, style, "EN threshold", ratio, 0.35, "en_US"),
        _add_control(
            host, form, style, "RU negative",
            ParamDef("offset", "Offset", "float", 0.0, -1.0, 1.0, 0.01),
            -0.35, "ru_RU",
        ),
        _add_control(
            host, form, style, "RU suffix",
            ParamDef("duration", "Duration", "float", -0.35, -1.0, 1.0, 0.01,
                     suffix=" миллисекунд"), -0.35, "ru_RU",
        ),
        _add_control(
            host, form, style, "RU special text",
            ParamDef("size", "Size", "int", 0, 0, 100, 1,
                     special_value_text="Автоматический выбор"), 0, "ru_RU",
        ),
    ]
    host.show()
    qtbot.waitUntil(host.isVisible)
    controls[0].primary_widget().clearFocus()
    rows = _capture(qtbot, host, controls, tmp_path, "initial")
    assert rows["RU threshold"]["text"] == "0,350000"
    assert rows["EN threshold"]["text"] == "0.350000"
    assert rows["RU negative"]["text"] == "-0,350000"
    assert rows["RU suffix"]["text"] == "-0,350000 миллисекунд"
    assert rows["RU special text"]["text"] == "Автоматический выбор"
    # Extra row space belongs to the existing trailing stretch, not the field.
    widths = [control.primary_widget().width() for control in controls]
    host.resize(host.width() + 250, host.height())
    QApplication.processEvents()
    assert [control.primary_widget().width() for control in controls] == widths


def test_numeric_display_reflows_without_committing(qtbot, tmp_path):
    host, form, style = _native_host(qtbot, themed=True)
    param = ParamDef("threshold", "Threshold", "float", 0.35, -1.0, 1.0, 0.01)
    control = _add_control(host, form, style, "Threshold", param, 0.35, "ru_RU")
    spin = control.primary_widget()
    commits, changed, previews = [], [], []
    control.valueCommitted.connect(lambda old, new: commits.append((old, new)))
    control.valueChanged.connect(changed.append)
    control.previewValueChanged.connect(previews.append)
    host.show()
    qtbot.waitUntil(host.isVisible)
    _capture(qtbot, host, [control], tmp_path, "before")

    precise = -0.123456789012345
    control.set_value(precise)
    _capture(qtbot, host, [control], tmp_path, "precision")
    assert spin.decimals() == 15
    assert control.value() == precise

    font = QFont(spin.font())
    font.setPointSize(18)
    spin.setFont(font)
    spin.setLocale(QLocale("en_US"))
    spin.setPrefix("value = ")
    spin.setSuffix(" units")
    _capture(qtbot, host, [control], tmp_path, "font-locale-affixes")

    fusion = QStyleFactory.create("Fusion")
    fusion.setParent(host)
    spin.setStyle(fusion)
    host.setStyleSheet(GLOBAL_THEME_RULES + "\nQDoubleSpinBox { padding: 7px; }")
    _capture(qtbot, host, [control], tmp_path, "style")
    assert spin.lineEdit().displayText() == "value = -0.123456789012345 units"
    assert (spin.minimum(), spin.maximum(), spin.singleStep()) == (-1.0, 1.0, 0.01)
    assert control.value() == precise
    assert commits == changed == previews == []

    # A user edit and the existing reset action still each commit exactly once.
    spin.selectAll()
    qtbot.keyClicks(spin.lineEdit(), "0.42")
    qtbot.keyClick(spin.lineEdit(), Qt.Key.Key_Return)
    assert control.value() == 0.42
    qtbot.mouseClick(control._reset_button, Qt.MouseButton.LeftButton)
    assert control.value() == 0.35
    assert commits == [(precise, 0.42), (0.42, 0.35)]
    assert changed == [0.42, 0.35]
    assert previews == []
