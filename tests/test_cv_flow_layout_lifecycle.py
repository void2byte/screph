"""Qt must retire layout-item wrappers before their native addresses are reused."""
import os
from pathlib import Path
import subprocess
import sys

from PySide6.QtWidgets import QPushButton, QWidget
from shiboken6 import isValid

from screen_selector.cv.widgets.flow_layout import FlowLayout


def test_flow_item_transfer_and_removal_leave_the_widget_alive(qtbot):
    first, second = QWidget(), QWidget()
    qtbot.addWidget(first)
    qtbot.addWidget(second)
    source, target = FlowLayout(first), FlowLayout(second)
    button = QPushButton('Move', first)
    source.addWidget(button)
    original = source.itemAt(0)
    target.addWidget(button)
    assert source.count() == 0 and not isValid(original)
    assert target.count() == 1 and button.parentWidget() is second
    transferred = target.itemAt(0)
    target.removeWidget(button)
    assert target.count() == 0 and not isValid(transferred)
    assert isValid(button) and button.parentWidget() is second
    source.addWidget(button)
    assert source.count() == 1 and button.parentWidget() is first


def test_native_flow_teardown_cannot_alias_group_box_style_argument():
    # Retain wrappers as a long demo does; stale non-QObject bindings can
    # corrupt later widget construction, so isolate the native teardown.
    code = '''
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QGroupBox, QPushButton, QWidget
from shiboken6 import isValid
from screen_selector.cv.widgets.flow_layout import FlowLayout
from ui_common.icons import ScrephIconStyle
app = QApplication([])
app.setStyle(ScrephIconStyle())
retained = []
for iteration in range(20):
    owner = QWidget()
    layout = FlowLayout(owner)
    layout.addWidget(QPushButton('Child', owner))
    item = layout.itemAt(0)
    retained.append((layout, item))
    owner.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(layout) and not isValid(item)
    for index in range(20):
        group = QGroupBox('Selector settings')
        assert group.title() == 'Selector settings'
        group.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
print('native layout retirement passed')
'''
    result = subprocess.run([sys.executable, '-X', 'faulthandler', '-c', code],
        cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True,
        env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen'}, timeout=30,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    assert result.returncode == 0, result.stdout + result.stderr
    assert not result.stderr, result.stderr
    assert 'native layout retirement passed' in result.stdout
