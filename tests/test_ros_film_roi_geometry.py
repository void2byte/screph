from types import SimpleNamespace

from PySide6.QtCore import QEvent, QObject, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QWidget
import pytest

from application_test_lab.ros_film.roi_geometry import _GeometryShortcut, _approve_geometry_refresh
from screen_selector.selector.ui.dialogs.geometry_change_dialog import GeometryChangeDialog


@pytest.fixture
def geometry_owner(qtbot):
    ex = QObject()
    ex.selector = QWidget()
    qtbot.addWidget(ex.selector)
    subject = SimpleNamespace(id="A")
    ex.scene = SimpleNamespace(canvas=SimpleNamespace(
        selection_subject=subject, elements_map={"A": SimpleNamespace(name="Part A")}))
    leases, releases, deferred = [], [], []
    ex.context = SimpleNamespace(dialog_guard=SimpleNamespace(
        defer_dialog=lambda dialog, seconds: leases.append(dialog),
        release_dialog=releases.append))
    ex.clock = SimpleNamespace(paused=False)
    ex.cancel_requested = False
    ex.defer = deferred.append
    ex.set_host = lambda host: setattr(ex, "host", host)
    ex.leases, ex.releases = leases, releases
    scope = _GeometryShortcut(ex)
    # The real numeric editor exposes the same captured subject tuple.
    scope.dialog = SimpleNamespace(subjects=(subject,))
    yield ex, scope
    scope.dialog = None
    scope.close()


@pytest.mark.parametrize("mismatch", ["not_armed", "parent", "type", "name", "element", "selection"])
def test_geometry_approval_lease_rejects_unrelated_dialogs(geometry_owner, qtbot, mismatch):
    ex, scope = geometry_owner
    other = QWidget()
    qtbot.addWidget(other)
    dialog = (QDialog(ex.selector) if mismatch == "type" else GeometryChangeDialog(
        parent=other if mismatch == "parent" else ex.selector,
        element_name="Other" if mismatch == "element" else "Part A", refresh_defaults={}))
    qtbot.addWidget(dialog)
    dialog.setObjectName("wrong" if mismatch == "name" else "canvasGeometryChangeDialog")
    scope.expecting_approval = mismatch != "not_armed"
    if mismatch == "selection":
        ex.scene.canvas.selection_subject = SimpleNamespace(id="B")
    scope.eventFilter(dialog, QEvent(QEvent.Type.Show))
    assert not ex.leases
    assert scope.approval is None


def test_geometry_approval_is_leased_once_and_cleanup_rejects_owned_dialog(geometry_owner, qtbot):
    ex, scope = geometry_owner
    dialog = GeometryChangeDialog(parent=ex.selector, element_name="Part A", refresh_defaults={})
    qtbot.addWidget(dialog)
    scope.expecting_approval = True
    scope.eventFilter(dialog, QEvent(QEvent.Type.Show))
    scope.eventFilter(dialog, QEvent(QEvent.Type.Show))
    assert ex.leases == [dialog]
    assert scope.approval is dialog
    dialog.show()
    scope.dialog = None
    scope.close()
    assert not dialog.isVisible()
    assert dialog.result() == QDialog.DialogCode.Rejected
    assert ex.releases == [dialog]


@pytest.mark.parametrize("cv_available", [True, False])
def test_native_geometry_approval_refreshes_views_without_resetting_video(qtbot, monkeypatch, cv_available):
    dialog = GeometryChangeDialog(element_name="Part A",
        impacts={"cv": cv_available, "video_cv": True, "mode_workspaces": True},
        refresh_defaults={"cv": False, "video_cv": True, "mode_workspaces": False})
    qtbot.addWidget(dialog)
    dialog.show()
    clicks = []

    def click(control, *, position=None):
        clicks.append(control.objectName())
        QTest.mouseClick(control, Qt.MouseButton.LeftButton,
                         pos=position() if position else control.rect().center())
        yield None

    def commit(presenter, button, *, move, feedback):
        assert feedback is False
        assert ex.host is dialog
        QTest.mousePress(button, Qt.MouseButton.LeftButton)
        yield None
        # The modal must retain its presentation until the complete native click.
        assert ex.host is dialog and button.isDown()
        QTest.mouseRelease(button, Qt.MouseButton.LeftButton)
        assert dialog.decision().commit

    monkeypatch.setattr("application_test_lab.ros_film.roi_geometry.click_widget", commit)
    ex = SimpleNamespace(selector=QWidget())
    qtbot.addWidget(ex.selector)
    ex.set_host = lambda host: setattr(ex, "host", host)
    ex.presentation = SimpleNamespace(click=click, point=lambda widget: ())
    flow = _approve_geometry_refresh(ex, dialog)
    while True:
        try:
            next(flow)
        except StopIteration as done:
            targets = done.value
            break
    assert targets == (["cv", "mode_workspaces"] if cv_available else ["mode_workspaces"])
    assert dialog.decision().commit
    assert not dialog.video_checkbox.isChecked()
    assert ex.host is ex.selector
    assert "canvasGeometryResetVideoCheck" in clicks


@pytest.mark.parametrize("failure", ["checkbox", "commit"])
def test_geometry_approval_reports_native_click_failure_before_owner_proceeds(qtbot, monkeypatch, failure):
    dialog = GeometryChangeDialog(element_name="A", refresh_defaults={
        "cv": failure != "checkbox", "mode_workspaces": True})
    qtbot.addWidget(dialog)
    dialog.show()
    ex = SimpleNamespace(selector=QWidget())
    qtbot.addWidget(ex.selector)
    ex.set_host = lambda host: setattr(ex, "host", host)
    commits = []

    def missed_click(*args, **kwargs):
        yield None

    def missed_commit(*args, **kwargs):
        commits.append(True)
        if False:
            yield

    ex.presentation = SimpleNamespace(click=missed_click, point=lambda widget: ())
    monkeypatch.setattr("application_test_lab.ros_film.roi_geometry.click_widget", missed_commit)
    expected = "checkbox did not accept" if failure == "checkbox" else "commit=False.*expected=.*actual="
    with pytest.raises(RuntimeError, match=expected):
        list(_approve_geometry_refresh(ex, dialog))
    assert commits == ([] if failure == "checkbox" else [True])
    assert not dialog.decision().commit
