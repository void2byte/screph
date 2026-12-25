from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from ui_common.notifications import counted


def test_repeat_updates_same_modeless_window_and_counter(qtbot, monkeypatch):
    owner = QWidget()
    qtbot.addWidget(owner)
    sounds = []
    monkeypatch.setattr(QApplication, 'beep', lambda: sounds.append(True))
    first = counted(owner, key='route.wait', title='Waiting', text='Still waiting', count=1, sound=True)
    second = counted(owner, key='route.wait', title='Waiting', text='Waiting again', count=2)
    assert second is first
    assert len(owner._non_blocking_dialogs) == 1
    assert first.text() == 'Waiting again'
    assert first.informativeText() == 'Occurrences: 2'
    assert first.isModal() is False
    assert first.windowModality() == Qt.WindowModality.NonModal
    assert first.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    assert first.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    assert sounds == [True]
    first.close()


def test_dismiss_does_not_reset_owner_count_and_keys_stay_separate(qtbot):
    owner = QWidget()
    qtbot.addWidget(owner)
    first = counted(owner, key='a', title='Problem', text='A', count=1)
    second = counted(owner, key='b', title='Problem', text='B', count=1)
    assert len(owner._non_blocking_dialogs) == 2
    first.button(QMessageBox.StandardButton.Close).click()
    assert first not in owner._non_blocking_dialogs
    repeated = counted(owner, key='a', title='Problem', text='A', count=3)
    assert repeated is not first
    assert repeated.informativeText() == 'Occurrences: 3'
    second.close()
    repeated.close()


def test_automation_notice_passes_native_input_through(qtbot):
    owner=QWidget();qtbot.addWidget(owner)
    dialog=counted(owner,key='automation.wait',title='Waiting',text='Continues',count=1,input_transparent=True)
    assert dialog.windowFlags() & Qt.WindowType.WindowTransparentForInput
    assert dialog.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    assert not dialog.button(QMessageBox.StandardButton.Close).isVisible()
    dialog.close()
