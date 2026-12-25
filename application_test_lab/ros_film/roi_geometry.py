"""Set a replay ROI through the native source-pixel geometry dialog."""
from hashlib import sha256

import numpy as np
from PySide6.QtCore import QEvent, QObject, QPoint, QTimer, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QAbstractButton, QDialogButtonBox
from shiboken6 import isValid

from application_test_lab.guided_tour.recording import image_digest
from application_test_lab.demo_gestures import click_widget
from application_test_lab.guided_tour.video_import import _ModalClick
from application_test_lab.lighting_demo.navigation import _ModalGestureOwner
from screen_selector.selector.ui.authoring.frames.context import selected_frames
from screen_selector.selector.ui.authoring.frames.geometry_dialog import FrameGeometryDialog
from screen_selector.selector.ui.canvas.interaction.frames.geometry import frame_geometry
from screen_selector.selector.ui.dialogs.geometry_change_dialog import GeometryChangeDialog


class _GeometryShortcut(QObject):
    def __init__(self, ex, actions=None):
        super().__init__(ex)
        self.ex, self.dialog = ex, None
        self.subject = ex.scene.canvas.selection_subject
        self.approval = self.click = None
        self.expecting_approval = False
        if actions is None:
            self.t = _ModalGestureOwner(ex)
        else:
            from .workflow_actions import NativeModalOwner
            self.t = NativeModalOwner(ex, actions)
        self.error, self.done, self.closed = "", False, False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.press)
        QApplication.instance().installEventFilter(self)
        ex.defer(self.close)

    def eventFilter(self, widget, event):
        if (not self.closed and event.type() == QEvent.Type.Show
                and isinstance(widget, FrameGeometryDialog)
                and widget.controller is self.ex.scene.canvas):
            self.dialog = widget
            self.ex.context.dialog_guard.defer_dialog(widget, 60)
        elif (not self.closed and self.expecting_approval
                and event.type() == QEvent.Type.Show
                and isinstance(widget, GeometryChangeDialog)
                and widget.objectName() == "canvasGeometryChangeDialog"
                and widget.parentWidget() is self.ex.selector
                and self.ex.scene.canvas.selection_subject == self.subject
                and self.dialog is not None and tuple(self.dialog.subjects) == (self.subject,)):
            element = self.ex.scene.canvas.elements_map.get(self.subject.id)
            expected_name = str(getattr(element, "name", "") or self.subject.id)
            if element is not None and widget._element_name == expected_name:
                self.expecting_approval = False
                self.approval = widget
                self.ex.context.dialog_guard.defer_dialog(widget, 60)
        return False

    def check(self):
        if self.error:
            raise RuntimeError(self.error)
        if self.ex.cancel_requested:
            raise InterruptedError("Replay ROI geometry adjustment cancelled")

    def fail(self, error):
        self.error = str(error)

    def begin_commit(self, button):
        self.expecting_approval = True
        self.click = _ModalClick(self, button, feedback=False)

    def press(self):
        try:
            # The native action uses exec(); its nested loop leaves the journey
            # free to operate the actual dialog and approve the owner transaction.
            QTest.keyClick(self.ex.scene.view, Qt.Key.Key_Return, Qt.KeyboardModifier.AltModifier)
        except Exception as error:
            self.error = str(error)
        finally:
            self.done = True

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.expecting_approval = False
        self.timer.stop()
        if self.click is not None:
            self.click.stop()
        QApplication.instance().removeEventFilter(self)
        if self.approval is not None and isValid(self.approval):
            self.ex.context.dialog_guard.release_dialog(self.approval)
            if self.approval.isVisible():
                self.approval.reject()
        if self.dialog is not None and isValid(self.dialog):
            self.ex.context.dialog_guard.release_dialog(self.dialog)
            if self.dialog.isVisible():
                self.ex.set_host(self.ex.selector)
                self.dialog.reject()


def _approve_geometry_refresh(ex, dialog, *, actions=None):
    """Use this edit's native refresh controls, without resetting video state."""
    ex.set_host(dialog)
    presenting = actions is None
    actions = actions or ex.presentation
    targets = []
    for control, key, wanted in (
        (dialog.cv_checkbox, "cv", True),
        (dialog.video_checkbox, "video_cv", False),
        (dialog.mode_checkbox, "mode_workspaces", True),
    ):
        checked = wanted and control.isEnabled()
        if control.isChecked() != checked:
            if not control.isEnabled():
                raise RuntimeError("Disabled geometry refresh control has an inconsistent state")
            yield from actions.click(
                control, position=lambda control=control: QPoint(8, control.height() // 2))
        if control.isChecked() != checked:
            raise RuntimeError(f"Geometry refresh checkbox did not accept its native click: "
                               f"{key}, expected={checked}, actual={control.isChecked()}")
        if checked:
            targets.append(key)
    # Reparenting the presentation between press/release can take activation
    # away from this modal and cancel the native button click. Read its result
    # synchronously after release, then leave before the nested exec unwinds and
    # the outer FrameGeometryDialog schedules deletion of its children.
    if presenting:
        yield from click_widget(ex.presentation, dialog.commit_button,
                                move=ex.presentation.point, feedback=False)
    else:
        yield from actions.click(dialog.commit_button, feedback=False)
    decision = dialog.decision()
    states = {key: {"checked": control.isChecked(), "enabled": control.isEnabled()}
              for key, control in (("cv", dialog.cv_checkbox),
                                   ("video_cv", dialog.video_checkbox),
                                   ("mode_workspaces", dialog.mode_checkbox))}
    ex.set_host(ex.selector)
    if not decision.commit or decision.refresh_targets != tuple(targets):
        raise RuntimeError("Geometry refresh approval differs from the selected native controls: "
                           f"commit={decision.commit}, expected={tuple(targets)}, "
                           f"actual={decision.refresh_targets}, controls={states}")
    return list(decision.refresh_targets)


def _bounds(element):
    bounds = frame_geometry(element).bounds
    return bounds.left, bounds.top, bounds.width, bounds.height


def set_exact_roi_geometry(ex, rect, *, expected_pixels_sha256=None, actions=None):
    """Generator returning evidence; callers recapture the owner input afterwards."""
    if (len(rect) != 4 or any(type(value) is not int for value in rect)
            or min(rect[:2]) < 0 or min(rect[2:]) < 1):
        raise ValueError("Replay ROI must contain integer source-pixel x/y/width/height")
    rect = tuple(rect)
    panel, canvas = ex.panel, ex.scene.canvas
    subjects = selected_frames(canvas)
    if len(subjects) != 1 or subjects[0] != canvas.selection_subject or subjects[0].kind.value != "element":
        raise ValueError("Exact replay geometry requires one selected element")
    if panel.context_ports.jobs.is_running or panel.auto_recalculate_result_chk.isChecked():
        raise ValueError("Set replay geometry before CV processing with automatic recalculation disabled")
    source = canvas.image_source
    image = source.image
    x, y, width, height = rect
    if x + width > image.width() or y + height > image.height():
        raise ValueError("Replay ROI exceeds the current source image")
    source_identity = (source.source_ref, source.frame_ref, image_digest(image))
    rgb = image.convertToFormat(QImage.Format.Format_RGB888)
    data = np.frombuffer(rgb.constBits(), np.uint8).reshape(rgb.height(), rgb.bytesPerLine())
    data = data[:, :rgb.width() * 3].reshape(rgb.height(), rgb.width(), 3)
    expected = np.ascontiguousarray(data[y:y + height, x:x + width, ::-1])
    expected_hash = sha256(expected.tobytes()).hexdigest()
    if expected_pixels_sha256 is not None and expected_hash != expected_pixels_sha256:
        raise ValueError("Recorded ROI pixels differ from the current real source")
    element = canvas.elements_map[subjects[0].id]
    before, revision = _bounds(element), element.geometry_revision
    keep_proportions = canvas.frame_action_state.keep_proportions
    scope = _GeometryShortcut(ex, actions)
    presenting = actions is None
    actions = actions or ex.presentation
    try:
        yield from (ex.presentation.panel_focus if presenting else ex.panel_focus).restore()
        select = ex.selector.findChild(QAbstractButton, "ToolsPanelModeButton_select")
        if select is None:
            raise RuntimeError("Canvas select tool is unavailable")
        advanced = ex.selector.findChild(QAbstractButton, "ToolsPanelAdvancedToggle")
        if not select.isVisible() and advanced is not None and not advanced.isChecked():
            yield from actions.click(advanced)
        if not select.isChecked():
            yield from actions.click(select)
        ex.selector.raise_()
        ex.selector.activateWindow()
        ex.scene.view.setFocus(Qt.FocusReason.OtherFocusReason)
        yield ex.wait(lambda: ex.selector.isActiveWindow() and ex.scene.view.hasFocus(),
                      "Canvas готов к точному вводу геометрии", 10)
        scope.timer.start(0)
        yield ex.wait(lambda: scope.dialog is not None or scope.done,
                      "Открыт редактор геометрии рамки", 10)
        if scope.dialog is None or scope.error:
            raise RuntimeError(scope.error or "Native geometry shortcut did not open its dialog")
        dialog = scope.dialog
        ex.set_host(dialog)
        if dialog.proportions.isChecked():
            yield from actions.click(dialog.proportions)
        for key, value in zip(("x", "y", "width", "height"), rect, strict=True):
            field = dialog.fields[key]
            if field.value() != value:
                yield from actions.click(field)
                field.lineEdit().selectAll()
                QTest.keyClicks(field.lineEdit(), str(value))
                yield from actions.key(field, Qt.Key.Key_Tab)
                if field.value() != value:
                    raise RuntimeError("Geometry control did not accept " + key)
        # Rounded spin-box values can already match while the mouse-authored
        # geometry is fractional. One ordinary up/down edit commits the integers.
        if _bounds(element) != rect:
            yield from actions.key(dialog.fields["x"], Qt.Key.Key_Up)
            yield from actions.key(dialog.fields["x"], Qt.Key.Key_Down)
        accept = dialog.buttons.button(QDialogButtonBox.StandardButton.Ok)
        scope.begin_commit(accept)
        yield ex.wait(lambda: scope.approval is not None or scope.click.done,
                      "Canvas подготовил подтверждение геометрии", 15)
        scope.check()
        refresh_targets = []
        if scope.approval is not None:
            refresh_targets = yield from _approve_geometry_refresh(ex, scope.approval,
                                                                 actions=None if presenting else actions)
        ex.set_host(ex.selector)
        yield ex.wait(lambda: scope.done and scope.click.done,
                      "Владелец сохранил геометрию рамки", 10)
        if scope.error or _bounds(element) != rect or (before != rect and element.geometry_revision <= revision):
            raise RuntimeError(scope.error or
                               f"Geometry owner did not commit the exact replay ROI: "
                               f"expected={rect}, actual={_bounds(element)}, before={before}, "
                               f"revision={revision}->{element.geometry_revision}")
        def fresh_input():
            snapshot = panel.context_ports.input.capture_selected_roi(panel)
            return (snapshot is not None and tuple(snapshot.rect) == rect
                    and panel.current_selection_context_token().geometry_revision == element.geometry_revision
                    and np.array_equal(snapshot.image, expected))
        yield ex.wait(fresh_input, "CV получил точный фрагмент текущего кадра", 10)
        current = canvas.image_source
        if source_identity != (current.source_ref, current.frame_ref, image_digest(current.image)):
            raise RuntimeError("Source changed while adjusting the replay ROI")
        return {"roi": list(rect), "input_sha256": expected_hash, "source_unchanged": True,
                "geometry_revision_before": revision, "geometry_revision_after": element.geometry_revision,
                "geometry_refresh_targets": refresh_targets,
                "entrypoint": "Canvas Alt+Return / frameGeometryDialog"}
    finally:
        scope.close()
        canvas.frame_action_state.keep_proportions = keep_proportions
        ex.set_host(ex.selector)
