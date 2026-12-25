"""Shared form conventions of the settings window pages."""

import gc

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QGroupBox, QLabel, QLayout, QLayoutItem, QVBoxLayout, QWidget,
)

import gui.theme as theme


def _form_page(alignment):
    page = QWidget()
    outer = QVBoxLayout(page)
    group = QGroupBox("Group", page)
    outer.addWidget(group)
    form = QFormLayout()
    group.setLayout(form)
    if alignment is not None:
        form.setLabelAlignment(alignment)
    form.addRow(QLabel("A long field caption:"), QComboBox())
    form.addRow(QLabel("Short:"), QComboBox())
    return page, form


def _layout_item_wrappers():
    """Python wrappers of QLayoutItem objects that are not layouts themselves."""
    gc.collect()
    return {id(obj) for obj in gc.get_objects()
            if isinstance(obj, QLayoutItem) and not isinstance(obj, QLayout)}


def test_every_form_of_a_page_gets_the_right_aligned_labels(qtbot):
    right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
    left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
    host = QWidget()
    qtbot.addWidget(host)
    layout = QVBoxLayout(host)
    forms = []
    for alignment in (None, left, right):
        page, form = _form_page(alignment)
        layout.addWidget(page)
        forms.append(form)
    before = _layout_item_wrappers()

    theme.apply_settings_page_conventions(host)

    assert all(form.labelAlignment() == right for form in forms)
    # Only QFormLayout objects are visited: no layout item is wrapped.
    assert not _layout_item_wrappers() - before
    theme.apply_settings_page_conventions(None)  # a page that is not created yet


def test_page_style_keeps_group_fonts_off_the_children(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    host.setStyleSheet(theme.settings_page_style_sheet())
    page, _form = _form_page(None)
    QVBoxLayout(host).addWidget(page)
    host.show()
    qtbot.waitExposed(host)
    group = page.findChild(QGroupBox)
    caption = group.findChild(QLabel)

    assert group.font().weight() > caption.font().weight()
