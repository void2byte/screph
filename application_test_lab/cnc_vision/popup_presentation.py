"""Read-only pointing at native catalogue popups, retaining the main capture."""
from PySide6.QtCore import QPoint,Qt
from PySide6.QtGui import QInputMethodEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QAbstractSpinBox,QLineEdit
from application_test_lab.journeys.agent_demo_presentation import DemoPresentation
from application_test_lab.guided_tour.visibility import PositionedTarget,VisibleTarget,clipped_rect
from application_test_lab.demo_timing import emit_timing


def popup_for(widget,host):
    window=widget.window()
    return window if window is not host and window.windowType()==Qt.Popup else None


class ProcessingPresentation(DemoPresentation):
    def fill(self,widget,value,*,explain=False):
        """Insert a complete value through the visible editor, without key holds."""
        if explain:
            yield from super().fill(widget,value,explain=True)
            return
        if not isinstance(widget,(QAbstractSpinBox,QLineEdit)):
            raise TypeError('Expected a visible numeric or text editor')
        from application_test_lab.demo_gestures import _cancelled,_click_point
        from application_test_lab.live_session import scripted_key_dispatch
        original=self.timing
        self.timing=original.for_field_entry()
        try:
            yield from self.point(widget)
            if _cancelled(self):return
            position=_click_point(widget,self.host,None)
            self.cursor.click_pulse()
            emit_timing(self.ex,'click',target=widget.objectName() or type(widget).__name__)
            QTest.mouseClick(widget,Qt.LeftButton,pos=position)
            widget.setFocus(Qt.OtherFocusReason)
            target=widget.lineEdit() if isinstance(widget,QAbstractSpinBox) else widget
            if widget.window().focusWidget() not in (widget,target):
                raise RuntimeError('Numeric entry did not receive keyboard focus')
            with scripted_key_dispatch(widget,Qt.Key_A,Qt.ControlModifier):
                QTest.keyClick(widget,Qt.Key_A,Qt.ControlModifier)
            event=QInputMethodEvent();event.setCommitString(str(value))
            QApplication.sendEvent(target,event)
            emit_timing(self.ex,'value_entry',target=widget.objectName() or type(widget).__name__,characters=len(str(value)))
            with scripted_key_dispatch(widget,Qt.Key_Tab,Qt.NoModifier):
                QTest.keyClick(widget,Qt.Key_Tab)
            yield self.ex.settle(self.timing.feedback)
        finally:
            self.timing=original

    def key(self,widget,key,*,modifiers=Qt.KeyboardModifier.NoModifier):
        yield from super().key(widget,key,modifiers=modifiers)
        if isinstance(widget,QAbstractSpinBox) and key in (Qt.Key_Return,Qt.Key_Enter):
            # Numeric CV editors commit on focus loss. Move through the real
            # keyboard path before the recipe reads the last field's value.
            yield from super().key(widget,Qt.Key_Tab)

    def point(self,widget,*,position=None,allow_disabled=False):
        popup=popup_for(widget,self.host)
        if popup is None:
            yield from super().point(widget,position=position,allow_disabled=allow_disabled)
            return
        target=PositionedTarget(widget,position) if position is not None else widget
        rectangle=clipped_rect(target,popup,allow_disabled=allow_disabled)
        if rectangle.isEmpty():raise RuntimeError('Catalogue explanation target is outside the popup')
        # A popup is an independent native surface: clipping through its combo
        # would incorrectly limit it to the closed combo's tiny rectangle.
        self.cursor.set_host(popup)
        self.overlay.avoid(rectangle.translated(widget.mapTo(self.host,QPoint())))
        travel=self.cursor.point(lambda:VisibleTarget(target,popup,allow_disabled=allow_disabled),
            round(self.timing.pointer_move*1000),reduced_motion=self.ex.parameters.get('reduced_motion',False),adaptive=True)/1000
        name=widget.objectName() or type(widget).__name__
        emit_timing(self.ex,'pointer_start',target=name,planned_s=round(travel,3))
        yield self.ex.settle(travel)
        self.cursor.finish_point()
        emit_timing(self.ex,'pointer_end',target=name)
