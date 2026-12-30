from __future__ import annotations

import math
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Optional

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QSignalBlocker, QSize, QTimer, Qt, Signal
from PySide6.QtGui import QCursor, QFocusEvent, QHideEvent, QMouseEvent
from PySide6.QtWidgets import (
    QApplication,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QStyle,
    QStyleOptionFrame,
    QStyleOptionSpinBox,
    QToolButton,
    QWidget,
)

from ui_common.widget_events import watch_widget_events


_LINEAR_TARGET_FULL_RANGE_PX = 360.0
_LINEAR_MIN_PX_PER_STEP = 2.0
_LINEAR_MAX_PX_PER_STEP = 16.0
_LINEAR_DEFAULT_FLOAT_PX_PER_STEP = 8.0
_LINEAR_DEFAULT_INT_PX_PER_STEP = 4.0
_LOG_PX_PER_OCTAVE = 120.0
_SHIFT_LOG_PX_PER_OCTAVE = 360.0
_ALT_LOG_PX_PER_OCTAVE = 960.0
_SCRUB_ACTIVE_MARGIN_PX = 100.0
_SCRUB_DEAD_ZONE_PX = 8.0
_SCRUB_TIMER_INTERVAL_MS = 35
_SCRUB_MIN_AUTO_PX_PER_SECOND = 20.0
_SCRUB_MAX_AUTO_PX_PER_SECOND = 260.0
_SCRUB_AUTO_SPEED_POWER = 1.15
_SCRUB_MANAGED_PROPERTY = "screphScrubManaged"
_GLOBAL_SCRUB_FILTER_ATTR = "_screph_global_spinbox_scrub_filter"

_LINEAR_NAME_HINTS = {
    "alpha",
    "angle",
    "aperture",
    "block",
    "blur",
    "brightness",
    "confidence",
    "count",
    "delta",
    "dpi",
    "height",
    "hue",
    "iteration",
    "kernel",
    "ksize",
    "level",
    "offset",
    "opacity",
    "padding",
    "probability",
    "rotation",
    "saturation",
    "score",
    "threshold",
    "thresh",
    "width",
}
_LOG_NAME_HINTS = {
    "area",
    "distance",
    "dist",
    "factor",
    "gamma",
    "perimeter",
    "radius",
    "scale",
    "sigma",
}


def _infer_decimals(step: object, fallback: int = 3) -> int:
    try:
        number = Decimal(str(step))
        if not number.is_finite():
            return fallback
        exponent = number.normalize().as_tuple().exponent
    except (InvalidOperation, TypeError, ValueError):
        return fallback
    return max(0, -exponent)


def _display_decimals(param: object, value: object) -> int:
    explicit = getattr(param, "decimals", None)
    if explicit is not None:
        return int(explicit)
    # The wheel/arrow increment does not limit the precision of typed, stored,
    # or fine-scrubbed values. Include bounds before QDoubleSpinBox rounds them.
    return max(
        6,
        *(
            _infer_decimals(item, 0)
            for item in (
                value,
                getattr(param, "min_value", None),
                getattr(param, "max_value", None),
                getattr(param, "step", None),
            )
        ),
    )


def _min_value(param: object) -> float | None:
    value = getattr(param, "min_value", None)
    if value is None:
        return None
    try:
        return float(value)
    except Exception:
        return None


def _max_value(param: object) -> float | None:
    value = getattr(param, "max_value", None)
    if value is None:
        return None
    try:
        return float(value)
    except Exception:
        return None


def _step_value(param: object) -> float:
    try:
        step = float(getattr(param, "step", None) or 0.0)
    except Exception:
        step = 0.0
    if step > 0:
        return step
    return 0.1 if str(getattr(param, "kind", "") or "") == "float" else 1.0


def _positive_floor(param: object) -> float:
    explicit = getattr(param, "log_floor", None)
    try:
        if explicit is not None and float(explicit) > 0:
            return float(explicit)
    except Exception:
        pass
    minimum = _min_value(param)
    if minimum is not None and minimum > 0:
        return minimum
    step = _step_value(param)
    if step > 0:
        return step
    return 1e-6


def _effective_param_value(param: object, value: object) -> object:
    if str(getattr(param, "value_rule", "") or "") != "odd_int":
        return value
    try:
        normalized = int(value)
    except Exception:
        normalized = int(getattr(param, "default", 1) or 1)
    minimum = _min_value(param)
    maximum = _max_value(param)
    if minimum is not None:
        normalized = max(normalized, int(minimum))
    if maximum is not None:
        normalized = min(normalized, int(maximum))
    if normalized % 2 == 0:
        candidate = normalized + 1
        if maximum is not None and candidate > int(maximum):
            candidate = normalized - 1
        normalized = candidate
    return normalized


def normalize_param_value(param: object, value: object) -> object:
    kind = str(getattr(param, "kind", "") or "")
    if kind == "int":
        try:
            normalized = int(value)
        except Exception:
            normalized = int(getattr(param, "default", 0) or 0)
        minimum = _min_value(param)
        maximum = _max_value(param)
        if minimum is not None:
            normalized = max(normalized, int(minimum))
        if maximum is not None:
            normalized = min(normalized, int(maximum))
        return _effective_param_value(param, normalized)
    if kind == "float":
        try:
            normalized = float(value)
        except Exception:
            normalized = float(getattr(param, "default", 0.0) or 0.0)
        if not math.isfinite(normalized):
            normalized = float(getattr(param, "default", 0.0) or 0.0)
            if not math.isfinite(normalized):
                normalized = 0.0
        minimum = _min_value(param)
        maximum = _max_value(param)
        if minimum is not None:
            normalized = max(normalized, minimum)
        if maximum is not None:
            normalized = min(normalized, maximum)
        decimals = getattr(param, "decimals", None)
        if decimals is not None:
            normalized = round(normalized, int(decimals))
        return normalized
    return value


def scrub_scale_for_param(param: object) -> str:
    explicit = str(getattr(param, "scrub_scale", "") or "").strip().lower()
    if explicit in {"linear", "log"}:
        return explicit
    if str(getattr(param, "value_rule", "") or "") == "odd_int":
        return "linear"

    name = str(getattr(param, "name", "") or "").strip().lower()
    label = str(getattr(param, "label", "") or "").strip().lower()
    text = f"{name} {label}"
    if _has_name_hint(text, _LINEAR_NAME_HINTS):
        return "linear"

    minimum = _min_value(param)
    maximum = _max_value(param)
    if minimum is None or maximum is None or maximum <= minimum:
        return "linear"
    if minimum <= 0:
        wide_zero_based_area = maximum >= max(_step_value(param) * 1000.0, 1000.0)
        if _has_name_hint(text, {"area", "perimeter"}) and wide_zero_based_area:
            return "log"
        return "linear"

    ratio = maximum / minimum
    if _has_name_hint(text, _LOG_NAME_HINTS) and ratio >= 16.0:
        return "log"
    if ratio >= 1000.0:
        return "log"
    return "linear"


def _has_name_hint(text: str, hints: set[str]) -> bool:
    tokens = [token for token in re.split(r"[^a-z0-9]+", text.lower()) if token]
    for token in tokens:
        if any(token == hint or token.startswith(hint) for hint in hints):
            return True
    return False


def _linear_px_per_step(param: object) -> float:
    step = _step_value(param)
    minimum = _min_value(param)
    maximum = _max_value(param)
    if minimum is not None and maximum is not None and maximum > minimum and step > 0:
        steps_in_range = (maximum - minimum) / step
        if steps_in_range > 0:
            px_per_step = _LINEAR_TARGET_FULL_RANGE_PX / steps_in_range
            return max(_LINEAR_MIN_PX_PER_STEP, min(px_per_step, _LINEAR_MAX_PX_PER_STEP))
    if str(getattr(param, "kind", "") or "") == "float":
        return _LINEAR_DEFAULT_FLOAT_PX_PER_STEP
    return _LINEAR_DEFAULT_INT_PX_PER_STEP


def _snap_to_step(param: object, value: float) -> float:
    step = _step_value(param)
    if step <= 0:
        return value
    minimum = _min_value(param)
    origin = minimum if minimum is not None else 0.0
    return origin + round((value - origin) / step) * step


def calculate_scrubbed_numeric_value(param: object, start_value: object, dx: float, modifiers) -> object:
    modifiers = modifiers or Qt.KeyboardModifier.NoModifier
    step = _step_value(param)
    shift = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
    ctrl = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
    alt = bool(modifiers & Qt.KeyboardModifier.AltModifier)

    try:
        start = float(start_value)
    except Exception:
        start = float(getattr(param, "default", 0.0) or 0.0)

    if scrub_scale_for_param(param) == "log":
        px_per_octave = _LOG_PX_PER_OCTAVE
        if shift:
            px_per_octave = _SHIFT_LOG_PX_PER_OCTAVE
        if alt:
            px_per_octave = _ALT_LOG_PX_PER_OCTAVE
        base = max(start, _positive_floor(param))
        value = base * (2.0 ** (float(dx) / px_per_octave))
    else:
        speed = step / _linear_px_per_step(param)
        if shift:
            speed *= 0.1
        if alt:
            speed *= 0.01
        value = start + float(dx) * speed

    if ctrl:
        value = _snap_to_step(param, value)
    if str(getattr(param, "kind", "") or "") == "int":
        value = round(value)
    return normalize_param_value(param, value)


def _event_global_position(event: object) -> QPointF:
    try:
        return event.globalPosition()
    except Exception:
        pass
    try:
        point = event.globalPos()
        return QPointF(float(point.x()), float(point.y()))
    except Exception:
        return QPointF()


def _place_text_cursor(spin: QSpinBox | QDoubleSpinBox, event: object) -> None:
    """Finish a click with a caret, after Qt's focus-time selection has run."""
    spin.setFocus(Qt.FocusReason.MouseFocusReason)
    editor = spin.lineEdit()
    position = editor.mapFromGlobal(_event_global_position(event).toPoint())
    editor.setCursorPosition(editor.cursorPositionAt(position))


@dataclass(frozen=True, slots=True)
class _SpinBoxParam:
    name: str
    label: str
    kind: str
    default: object
    min_value: object
    max_value: object
    step: object
    decimals: int | None = None
    scrub_scale: str = ""
    value_rule: str = ""


def _param_for_spinbox(spin: QSpinBox | QDoubleSpinBox) -> _SpinBoxParam:
    is_float = isinstance(spin, QDoubleSpinBox)
    scrub_scale = str(spin.property("scrubScale") or "").strip().lower()
    return _SpinBoxParam(
        name=str(spin.objectName() or ""),
        label=str(spin.accessibleName() or spin.toolTip() or ""),
        kind="float" if is_float else "int",
        default=spin.value(),
        min_value=spin.minimum(),
        max_value=spin.maximum(),
        step=spin.singleStep(),
        decimals=spin.decimals() if is_float else None,
        scrub_scale=scrub_scale,
    )


class GlobalSpinBoxScrubFilter(QObject):
    """Application-wide Photoshop-style horizontal scrubbing for Qt spinboxes."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._spin: QSpinBox | QDoubleSpinBox | None = None
        self._editor: QLineEdit | None = None
        self._param: _SpinBoxParam | None = None
        self._pressed = False
        self._scrubbing = False
        self._pressed_moved = False
        self._paused_outside_zone = False
        self._cursor_overridden = False
        self._saved_cursor: QCursor | None = None
        self._press_x = 0.0
        self._current_x = 0.0
        self._accum_dx = 0.0
        self._last_effective_dx = 0.0
        self._zone_left = 0.0
        self._zone_right = 0.0
        self._start_value: object = 0
        self._modifiers = Qt.KeyboardModifier.NoModifier
        self._timer = QTimer(self)
        self._timer.setInterval(_SCRUB_TIMER_INTERVAL_MS)
        self._timer.timeout.connect(self._timer_tick)
        app = QApplication.instance()
        if app is not None:
            app.applicationStateChanged.connect(self._on_application_state_changed)

    @property
    def active_spinbox(self) -> QSpinBox | QDoubleSpinBox | None:
        return self._spin

    @staticmethod
    def _spinbox_for_editor(obj: QObject) -> QSpinBox | QDoubleSpinBox | None:
        if not isinstance(obj, QLineEdit):
            return None
        parent = obj.parentWidget()
        while parent is not None and not isinstance(
            parent,
            (QSpinBox, QDoubleSpinBox),
        ):
            parent = parent.parentWidget()
        if not isinstance(parent, (QSpinBox, QDoubleSpinBox)):
            return None
        if parent.lineEdit() is not obj:
            return None
        if bool(parent.property(_SCRUB_MANAGED_PROPERTY)):
            return None
        return parent

    def _update_zone(self) -> None:
        editor = self._editor
        if editor is None:
            return
        top_left = editor.mapToGlobal(QPoint(0, 0))
        left = float(top_left.x())
        self._zone_left = left - _SCRUB_ACTIVE_MARGIN_PX
        self._zone_right = left + float(editor.width()) + _SCRUB_ACTIVE_MARGIN_PX

    def _effective_dx(self, global_x: float) -> float:
        dx = global_x - self._press_x
        if dx == 0.0:
            return 0.0
        sign = 1.0 if dx > 0.0 else -1.0
        return sign * max(0.0, abs(dx) - _SCRUB_DEAD_ZONE_PX)

    def _auto_velocity(self) -> float:
        dx = self._current_x - self._press_x
        if dx == 0.0:
            return 0.0
        sign = 1.0 if dx > 0.0 else -1.0
        side_limit = (
            self._zone_right - self._press_x
            if dx > 0.0
            else self._press_x - self._zone_left
        )
        span = max(1.0, side_limit - _SCRUB_DEAD_ZONE_PX)
        normalized = min(
            1.0,
            max(0.0, abs(dx) - _SCRUB_DEAD_ZONE_PX) / span,
        )
        if normalized <= 0.0:
            return 0.0
        speed_range = _SCRUB_MAX_AUTO_PX_PER_SECOND - _SCRUB_MIN_AUTO_PX_PER_SECOND
        speed = _SCRUB_MIN_AUTO_PX_PER_SECOND + speed_range * (
            normalized**_SCRUB_AUTO_SPEED_POWER
        )
        return sign * speed

    def _apply_value(self) -> None:
        spin = self._spin
        param = self._param
        if spin is None or param is None:
            return
        value = calculate_scrubbed_numeric_value(
            param,
            self._start_value,
            self._accum_dx,
            self._modifiers,
        )
        spin.setValue(value)

    def _set_scrub_cursor(self) -> None:
        if self._cursor_overridden or self._editor is None:
            return
        # A gesture belongs to this editor, never to QApplication's global
        # cursor stack (which may be owned by another window or busy task).
        self._saved_cursor = self._editor.cursor()
        self._editor.setCursor(Qt.CursorShape.SizeHorCursor)
        self._cursor_overridden = True

    def _release_capture(self) -> None:
        self._timer.stop()
        if self._saved_cursor is not None and self._editor is not None:
            self._editor.setCursor(self._saved_cursor)
        self._saved_cursor = None
        self._cursor_overridden = False

    def _clear_gesture(self) -> None:
        self._release_capture()
        if self._editor is not None:
            self._editor.destroyed.disconnect(self._on_editor_destroyed)
        self._spin = None
        self._editor = None
        self._param = None
        self._pressed = False
        self._scrubbing = False
        self._pressed_moved = False
        self._paused_outside_zone = False
        self._last_effective_dx = 0.0

    def _on_editor_destroyed(self) -> None:
        # The native editor is already being destroyed; do not call its API.
        self._editor = None
        self._clear_gesture()

    def _on_application_state_changed(self, state: Qt.ApplicationState) -> None:
        if state != Qt.ApplicationState.ApplicationActive and self._pressed:
            self._clear_gesture()

    def _timer_tick(self) -> None:
        if not self._pressed or not self._scrubbing or self._paused_outside_zone:
            return
        self._modifiers = QApplication.keyboardModifiers()
        velocity = self._auto_velocity()
        if not math.isfinite(velocity) or velocity == 0.0:
            return
        self._accum_dx += velocity * (_SCRUB_TIMER_INTERVAL_MS / 1000.0)
        self._apply_value()

    def _press(
        self,
        spin: QSpinBox | QDoubleSpinBox,
        editor: QLineEdit,
        event: object,
    ) -> bool:
        try:
            if event.button() != Qt.MouseButton.LeftButton:
                return False
        except Exception:
            return False
        if not spin.isEnabled() or spin.isReadOnly():
            return False
        if self._pressed:
            self._clear_gesture()
        spin.interpretText()
        global_x = float(_event_global_position(event).x())
        self._spin = spin
        self._editor = editor
        editor.destroyed.connect(self._on_editor_destroyed)
        self._param = _param_for_spinbox(spin)
        self._pressed = True
        self._scrubbing = False
        self._pressed_moved = False
        self._paused_outside_zone = False
        self._press_x = global_x
        self._current_x = global_x
        self._accum_dx = 0.0
        self._last_effective_dx = 0.0
        self._start_value = spin.value()
        try:
            self._modifiers = event.modifiers()
        except Exception:
            self._modifiers = QApplication.keyboardModifiers()
        self._update_zone()
        event.accept()
        return True

    def _move(self, event: object) -> bool:
        if not self._pressed:
            return False
        try:
            if not (event.buttons() & Qt.MouseButton.LeftButton):
                return self._release(event)
        except Exception:
            pass
        global_x = float(_event_global_position(event).x())
        self._current_x = global_x
        try:
            self._modifiers = event.modifiers()
        except Exception:
            self._modifiers = QApplication.keyboardModifiers()
        if abs(global_x - self._press_x) >= QApplication.startDragDistance():
            self._pressed_moved = True
        if not self._zone_left <= global_x <= self._zone_right:
            self._paused_outside_zone = True
            self._timer.stop()
            event.accept()
            return True
        if self._paused_outside_zone:
            self._paused_outside_zone = False
            self._last_effective_dx = self._effective_dx(global_x)
            if self._scrubbing:
                self._timer.start()
            event.accept()
            return True
        effective_dx = self._effective_dx(global_x)
        if not self._scrubbing and effective_dx == 0.0:
            return True
        if not self._scrubbing:
            self._scrubbing = True
            self._set_scrub_cursor()
            self._timer.start()
        delta = effective_dx - self._last_effective_dx
        self._last_effective_dx = effective_dx
        if delta != 0.0:
            self._accum_dx += delta
            self._apply_value()
        event.accept()
        return True

    def _release(self, event: object) -> bool:
        if not self._pressed:
            return False
        if (isinstance(event, QMouseEvent)
                and event.type() == QEvent.Type.MouseButtonRelease
                and event.button() != Qt.MouseButton.LeftButton):
            return False
        spin = self._spin
        was_click = (
            not self._scrubbing and not self._pressed_moved
            and self._editor is not None
            and self._editor.rect().contains(self._editor.mapFromGlobal(
                _event_global_position(event).toPoint()))
        )
        self._clear_gesture()
        if was_click and spin is not None:
            _place_text_cursor(spin, event)
        event.accept()
        return True

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if self._pressed:
            if isinstance(event, QMouseEvent):
                event_type = event.type()
                if event_type == QEvent.Type.MouseMove:
                    return self._move(event)
                if event_type == QEvent.Type.MouseButtonRelease:
                    return self._release(event)
            elif obj in {self._editor, self._spin} and isinstance(
                event,
                (QFocusEvent, QHideEvent),
            ):
                self._clear_gesture()
                return False

        # Only inspect concrete input wrappers. Querying unrelated events
        # during nested language changes has crashed PySide on Windows.
        if not isinstance(event, QMouseEvent):
            return False
        # Do not walk editor parents during widget construction or teardown.
        spin = self._spinbox_for_editor(obj)
        if spin is None:
            return False
        event_type = event.type()
        if event_type == QEvent.Type.MouseButtonPress:
            return self._press(spin, obj, event)
        if event_type == QEvent.Type.MouseButtonDblClick:
            if event.button() != Qt.MouseButton.LeftButton:
                return False
            self._clear_gesture()
            spin.setFocus(Qt.FocusReason.MouseFocusReason)
            spin.selectAll()
            return True
        return False


def install_global_spinbox_scrubbing(
    app: QApplication | None = None,
) -> GlobalSpinBoxScrubFilter:
    """Install one idempotent filter covering current and future numeric fields."""

    application = app or QApplication.instance()
    if application is None:
        raise RuntimeError("QApplication is required for spinbox scrubbing")
    installed = getattr(application, _GLOBAL_SCRUB_FILTER_ATTR, None)
    if isinstance(installed, GlobalSpinBoxScrubFilter):
        return installed
    scrub_filter = GlobalSpinBoxScrubFilter(application)
    watch_widget_events(
        application, scrub_filter,
        QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick,
        QEvent.Type.MouseMove, QEvent.Type.MouseButtonRelease,
        QEvent.Type.FocusAboutToChange, QEvent.Type.FocusIn, QEvent.Type.FocusOut,
        QEvent.Type.Hide,
    )
    setattr(application, _GLOBAL_SCRUB_FILTER_ATTR, scrub_filter)
    return scrub_filter


class _NumericSpinBoxSizing:
    """Keep Qt's range sizing, also reserving the editor's full visible text."""

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        editor = self.lineEdit()
        metrics = editor.fontMetrics()
        margins = editor.textMargins()
        # QLineEdit has two internal horizontal pixels on each side, in
        # addition to its public text margins and the style's spinbox chrome.
        width = max(
            metrics.horizontalAdvance(self.text()),
            metrics.horizontalAdvance(self.specialValueText()),
        ) + margins.left() + margins.right() + 4
        option = QStyleOptionSpinBox()
        self.initStyleOption(option)
        option.rect = QRect(QPoint(), hint)
        edit_rect = self.style().subControlRect(
            QStyle.ComplexControl.CC_SpinBox,
            option,
            QStyle.SubControl.SC_SpinBoxEditField,
            self,
        )
        editor_option = QStyleOptionFrame()
        editor.initStyleOption(editor_option)
        editor_option.rect = QRect(QPoint(), edit_rect.size())
        text_rect = editor.style().subElementRect(
            QStyle.SubElement.SE_LineEditContents, editor_option, editor
        )
        hint.setWidth(hint.width() + max(0, width - text_rect.width()))
        return hint

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()


class _NumericDoubleSpinBox(_NumericSpinBoxSizing, QDoubleSpinBox):
    pass


class _NumericIntSpinBox(_NumericSpinBoxSizing, QSpinBox):
    pass


class NumericParamControl(QWidget):
    """Numeric spinbox whose value field can be scrubbed horizontally."""

    valueChanged = Signal(object)
    previewValueChanged = Signal(object)
    valueCommitted = Signal(object, object)

    def __init__(self, param: object, value: object, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.param = param
        self._pressed = False
        self._scrubbing = False
        self._cursor_overridden = False
        self._saved_cursor: QCursor | None = None
        self._pressed_moved = False
        self._paused_outside_zone = False
        self._press_x = 0.0
        self._current_x = 0.0
        self._last_active_x = 0.0
        self._accum_dx = 0.0
        self._last_effective_dx = 0.0
        self._zone_left = 0.0
        self._zone_right = 0.0
        self._start_value = normalize_param_value(param, value)
        self._last_committed_value = self._start_value
        self._setting_spin = False
        self._scrub_modifiers = Qt.KeyboardModifier.NoModifier
        self._scrub_target: QLineEdit | None = None
        self._scrub_timer = QTimer(self)
        self._scrub_timer.setInterval(_SCRUB_TIMER_INTERVAL_MS)
        self._scrub_timer.timeout.connect(self._scrub_timer_tick)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        kind = str(getattr(param, "kind", "") or "")
        if kind == "float":
            spin: QDoubleSpinBox | QSpinBox = _NumericDoubleSpinBox(self)
            spin.setDecimals(_display_decimals(param, value))
            minimum = _min_value(param)
            maximum = _max_value(param)
            if minimum is not None:
                spin.setMinimum(float(minimum))
            if maximum is not None:
                spin.setMaximum(float(maximum))
            spin.setSingleStep(float(_step_value(param)))
        else:
            spin = _NumericIntSpinBox(self)
            minimum = _min_value(param)
            maximum = _max_value(param)
            if minimum is not None:
                spin.setMinimum(int(minimum))
            if maximum is not None:
                spin.setMaximum(int(maximum))
            spin.setSingleStep(max(1, int(_step_value(param))))

        suffix = str(getattr(param, "suffix", "") or "")
        if suffix:
            spin.setSuffix(suffix)
        special = str(getattr(param, "special_value_text", "") or "")
        if special:
            spin.setSpecialValueText(special)
        spin.setKeyboardTracking(False)
        # Opt these precision-preserving fields out of the theme's compact
        # maximum (-1 is unconstrained Qt stylesheet geometry). The existing
        # trailing stretch still keeps each field at its size hint.
        spin.setStyleSheet("QAbstractSpinBox { max-width: -1px; }")
        spin.textChanged.connect(spin.updateGeometry)

        help_text = str(getattr(param, "help", "") or "").strip()
        label = str(getattr(param, "label", "") or getattr(param, "name", "") or "")
        spin.setAccessibleName(label)
        scrub_tooltip = self.tr(
            "Drag the value to adjust. Shift = fine, Alt = ultra-fine, Ctrl = snap."
        )
        if help_text:
            spin.setToolTip(help_text)
            spin.setAccessibleDescription(help_text)
            scrub_tooltip = self.tr(
                "{help}\nDrag the value to adjust. Shift = fine, Alt = ultra-fine, Ctrl = snap."
            ).format(help=help_text)

        self._spin = spin
        spin.setProperty(_SCRUB_MANAGED_PROPERTY, True)
        self._scrub_target = spin.lineEdit()
        self._scrub_target.setToolTip(scrub_tooltip)
        self._scrub_target.installEventFilter(self)
        self._scrub_target.destroyed.connect(self._on_scrub_target_destroyed)
        app = QApplication.instance()
        if app is not None:
            app.applicationStateChanged.connect(self._on_application_state_changed)
        self._effective_label = QLabel("", self)
        self._effective_label.setVisible(False)
        self._reset_button = QToolButton(self)
        self._reset_button.setText("↺")
        self._reset_button.setToolTip(self.tr("Reset {label} to default").format(label=label))
        self._reset_button.setAccessibleName(self.tr("Reset {label}").format(label=label))
        self._reset_button.clicked.connect(self.reset_to_default)

        layout.addWidget(spin, 0)
        layout.addWidget(self._reset_button, 0)
        layout.addWidget(self._effective_label, 0)
        layout.addStretch(1)

        self.set_value(value)
        spin.valueChanged.connect(lambda *_args: self._on_spin_value_changed())
        self._update_effective_label()

    def primary_widget(self) -> QWidget:
        return self._spin

    def set_value(self, value: object) -> None:
        self._set_spin_value(value, emit_spin=False, preserve_precision=True)
        normalized = self.value()
        self._last_committed_value = normalized
        self._update_effective_label()

    def reset_to_default(self) -> None:
        self._commit_value(getattr(self.param, "default", 0))

    def value(self) -> object:
        return normalize_param_value(self.param, self._spin.value())

    def raw_value(self) -> object:
        return self._spin.value()

    def _set_spin_value(
        self, value: object, *, emit_spin: bool, preserve_precision: bool = False
    ) -> None:
        blocker = None
        if not emit_spin:
            blocker = QSignalBlocker(self._spin)
        self._setting_spin = True
        try:
            if isinstance(self._spin, QDoubleSpinBox):
                if preserve_precision:
                    decimals = _display_decimals(self.param, value)
                    if decimals > self._spin.decimals():
                        self._spin.setDecimals(decimals)
                self._spin.setValue(float(value or 0.0))
            else:
                self._spin.setValue(int(value or 0))
        finally:
            self._setting_spin = False
            if blocker is not None:
                del blocker
        self._spin.updateGeometry()
        self._update_effective_label()

    def _commit_value(self, value: object) -> None:
        old_value = self._last_committed_value
        self._set_spin_value(value, emit_spin=False, preserve_precision=True)
        new_value = self.value()
        if new_value == old_value:
            return
        self._last_committed_value = new_value
        self.valueChanged.emit(new_value)
        self.valueCommitted.emit(old_value, new_value)

    def _on_spin_value_changed(self) -> None:
        if self._setting_spin or self._scrubbing:
            return
        self._update_effective_label()
        new_value = self.value()
        old_value = self._last_committed_value
        if new_value == old_value:
            return
        self._last_committed_value = new_value
        self.valueChanged.emit(new_value)
        self.valueCommitted.emit(old_value, new_value)

    def _update_effective_label(self) -> None:
        effective = self.value()
        raw = self._spin.value()
        suffix = str(getattr(self.param, "suffix", "") or "")
        if str(getattr(self.param, "value_rule", "") or "") == "odd_int" and int(effective) != int(raw):
            self._effective_label.setText(
                self.tr("effective: {value}{suffix}").format(
                    value=effective,
                    suffix=suffix,
                )
            )
            self._effective_label.setVisible(True)
        else:
            self._effective_label.setText("")
            self._effective_label.setVisible(False)

    def _update_scrub_zone(self) -> None:
        if self._scrub_target is None:
            self._zone_left = 0.0
            self._zone_right = 0.0
            return
        top_left = self._scrub_target.mapToGlobal(QPoint(0, 0))
        left = float(top_left.x())
        right = left + float(self._scrub_target.width())
        self._zone_left = left - _SCRUB_ACTIVE_MARGIN_PX
        self._zone_right = right + _SCRUB_ACTIVE_MARGIN_PX

    def _inside_scrub_zone(self, global_x: float) -> bool:
        return self._zone_left <= global_x <= self._zone_right

    def _effective_dx_from_press_anchor(self, global_x: float) -> float:
        dx = global_x - self._press_x
        if dx == 0.0:
            return 0.0
        sign = 1.0 if dx > 0.0 else -1.0
        return sign * max(0.0, abs(dx) - _SCRUB_DEAD_ZONE_PX)

    def _normalized_anchor_distance(self) -> tuple[float, float]:
        dx = self._current_x - self._press_x
        if dx == 0.0:
            return 0.0, 0.0
        sign = 1.0 if dx > 0.0 else -1.0
        side_limit = self._zone_right - self._press_x if dx > 0.0 else self._press_x - self._zone_left
        span = max(1.0, side_limit - _SCRUB_DEAD_ZONE_PX)
        magnitude = max(0.0, abs(dx) - _SCRUB_DEAD_ZONE_PX)
        return sign, min(1.0, magnitude / span)

    def _scrub_auto_px_per_second(self) -> float:
        sign, normalized = self._normalized_anchor_distance()
        if normalized <= 0.0:
            return 0.0
        speed_range = _SCRUB_MAX_AUTO_PX_PER_SECOND - _SCRUB_MIN_AUTO_PX_PER_SECOND
        speed = _SCRUB_MIN_AUTO_PX_PER_SECOND + speed_range * (normalized**_SCRUB_AUTO_SPEED_POWER)
        return sign * speed

    def _apply_scrub_dx(self) -> None:
        value = calculate_scrubbed_numeric_value(
            self.param,
            self._start_value,
            self._accum_dx,
            self._scrub_modifiers,
        )
        old_value = self.value()
        self._set_spin_value(value, emit_spin=False)
        new_value = self.value()
        if new_value != old_value:
            self.previewValueChanged.emit(new_value)

    def _start_scrub_timer(self) -> None:
        if not self._scrub_timer.isActive():
            self._scrub_timer.start()

    def _stop_scrub_timer(self) -> None:
        if self._scrub_timer.isActive():
            self._scrub_timer.stop()

    def _set_scrub_cursor(self) -> None:
        if self._cursor_overridden or self._scrub_target is None:
            return
        self._saved_cursor = self._scrub_target.cursor()
        self._scrub_target.setCursor(Qt.CursorShape.SizeHorCursor)
        self._cursor_overridden = True

    def _release_scrub_capture(self) -> None:
        self._stop_scrub_timer()
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        if self._saved_cursor is not None and self._scrub_target is not None:
            self._scrub_target.setCursor(self._saved_cursor)
        self._saved_cursor = None
        self._cursor_overridden = False

    def _on_application_state_changed(self, state: Qt.ApplicationState) -> None:
        if state != Qt.ApplicationState.ApplicationActive and self._pressed:
            self._cancel_scrub_gesture()

    def _on_scrub_target_destroyed(self) -> None:
        # A parameter panel may remove its editor during a live gesture.
        # Teardown must not read or restore a value through the dead spinbox.
        self._scrub_target = None
        self._pressed = False
        self._scrubbing = False
        self._release_scrub_capture()

    def _cancel_scrub_gesture(self) -> None:
        previous_value = self._last_committed_value
        preview_value = self.value()
        self._pressed = False
        self._scrubbing = False
        self._pressed_moved = False
        self._paused_outside_zone = False
        self._last_effective_dx = 0.0
        self._release_scrub_capture()
        if preview_value != previous_value:
            self._set_spin_value(previous_value, emit_spin=False)
            self.valueChanged.emit(previous_value)
            self.valueCommitted.emit(preview_value, previous_value)

    def _scrub_timer_tick(self) -> None:
        if not self._pressed or not self._scrubbing or self._paused_outside_zone:
            return
        self._scrub_modifiers = QApplication.keyboardModifiers()
        velocity = self._scrub_auto_px_per_second()
        if not math.isfinite(velocity) or velocity == 0.0:
            return
        self._accum_dx += velocity * (_SCRUB_TIMER_INTERVAL_MS / 1000.0)
        self._apply_scrub_dx()

    def _scrub_press(self, event: object) -> bool:
        try:
            if event.button() != Qt.MouseButton.LeftButton:
                return False
        except Exception:
            return False
        if not self._spin.isEnabled() or self._spin.isReadOnly():
            return False
        if self._pressed:
            self._cancel_scrub_gesture()
        self._spin.interpretText()
        global_x = float(_event_global_position(event).x())
        self._pressed = True
        self._scrubbing = False
        self._pressed_moved = False
        self._paused_outside_zone = False
        self._press_x = global_x
        self._current_x = global_x
        self._last_active_x = global_x
        self._accum_dx = 0.0
        self._last_effective_dx = 0.0
        self._start_value = self.value()
        try:
            self._scrub_modifiers = event.modifiers()
        except Exception:
            self._scrub_modifiers = QApplication.keyboardModifiers()
        self._update_scrub_zone()
        app = QApplication.instance()
        if app is not None:
            # Releases can be delivered to another widget after leaving the
            # editor. Observe them only for the lifetime of this gesture.
            app.installEventFilter(self)
        try:
            event.accept()
        except Exception:
            pass
        return True

    def _scrub_move(self, event: object) -> bool:
        if not self._pressed:
            return False
        try:
            if not (event.buttons() & Qt.MouseButton.LeftButton):
                return self._scrub_release(event)
        except Exception:
            pass
        global_x = float(_event_global_position(event).x())
        self._current_x = global_x
        try:
            self._scrub_modifiers = event.modifiers()
        except Exception:
            self._scrub_modifiers = QApplication.keyboardModifiers()
        if abs(global_x - self._press_x) >= QApplication.startDragDistance():
            self._pressed_moved = True
        if not self._inside_scrub_zone(global_x):
            self._paused_outside_zone = True
            self._stop_scrub_timer()
            try:
                event.accept()
            except Exception:
                pass
            return True
        if self._paused_outside_zone:
            self._paused_outside_zone = False
            self._last_active_x = global_x
            self._last_effective_dx = self._effective_dx_from_press_anchor(global_x)
            if self._scrubbing:
                self._start_scrub_timer()
            try:
                event.accept()
            except Exception:
                pass
            return True
        self._last_active_x = global_x
        effective_dx = self._effective_dx_from_press_anchor(global_x)
        if not self._scrubbing and abs(effective_dx) <= 0.0:
            return True
        if not self._scrubbing:
            self._scrubbing = True
            self._set_scrub_cursor()
            self._start_scrub_timer()
        effective_delta = effective_dx - self._last_effective_dx
        self._last_effective_dx = effective_dx
        if effective_delta != 0.0:
            self._accum_dx += effective_delta
            self._apply_scrub_dx()
        try:
            event.accept()
        except Exception:
            pass
        return True

    def _scrub_release(self, event: object) -> bool:
        if not self._pressed:
            return False
        if (isinstance(event, QMouseEvent)
                and event.type() == QEvent.Type.MouseButtonRelease
                and event.button() != Qt.MouseButton.LeftButton):
            return False
        was_scrubbing = self._scrubbing
        was_click = (
            not was_scrubbing and not self._pressed_moved
            and self._scrub_target is not None
            and self._scrub_target.rect().contains(self._scrub_target.mapFromGlobal(
                _event_global_position(event).toPoint()))
        )
        self._pressed = False
        self._scrubbing = False
        self._pressed_moved = False
        self._paused_outside_zone = False
        self._release_scrub_capture()
        if was_scrubbing:
            old_value = self._last_committed_value
            new_value = self.value()
            if new_value != old_value:
                self._last_committed_value = new_value
                self.valueChanged.emit(new_value)
                self.valueCommitted.emit(old_value, new_value)
        elif was_click:
            _place_text_cursor(self._spin, event)
        try:
            event.accept()
        except Exception:
            pass
        return True

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if self._pressed:
            if isinstance(event, QMouseEvent):
                if event.type() == QEvent.Type.MouseMove:
                    return self._scrub_move(event)
                if event.type() == QEvent.Type.MouseButtonRelease:
                    return self._scrub_release(event)
            elif obj in (self, self._spin, self._scrub_target, self.window()):
                if event.type() in (
                    QEvent.Type.WindowDeactivate, QEvent.Type.FocusOut,
                    QEvent.Type.Hide, QEvent.Type.Close,
                ):
                    self._cancel_scrub_gesture()
                    return False
        if obj is self._scrub_target:
            event_type = event.type()
            if event_type == QEvent.Type.MouseButtonPress:
                return self._scrub_press(event)
            if event_type == QEvent.Type.MouseMove:
                return self._scrub_move(event)
            if event_type == QEvent.Type.MouseButtonRelease:
                return self._scrub_release(event)
            if event_type == QEvent.Type.MouseButtonDblClick:
                if event.button() != Qt.MouseButton.LeftButton:
                    return False
                if self._pressed:
                    self._scrub_release(event)
                self._spin.setFocus(Qt.FocusReason.MouseFocusReason)
                try:
                    self._spin.selectAll()
                except Exception:
                    pass
                return True
        return super().eventFilter(obj, event)
