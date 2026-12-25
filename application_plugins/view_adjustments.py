"""Apply view adjustments to the live windows of the program and take them back.

An adjustment is a closed record: one control, one operation, no code. It comes from the person
(the setting ``application_plugins.view_adjustments``) or from a signed change. The person's own
record wins over a received one for the same control. The engine starts with the first record;
a program without adjustments only pays for the name of each window.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
from weakref import ref

from PySide6.QtCore import QEvent, QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid

from runtime.program_changes.documents import MAX_VIEW_RECORDS
from ui_common.context_picker.widget_lookup import named_widgets

from . import view_rules as rules
from .settings_schema import VIEW_ADJUSTMENTS_KEY
from .view_operations import AdjustmentRefused, caption_of, locate, make_operation
from .view_records import adjustment_key, own_adjustment, record_part, valid_view_adjustments
from .window_kinds import is_adjustable, window_kind

logger = logging.getLogger(__name__)

# States of one adjustment.
APPLIED, CLOSED, MISSING, REFUSED = "applied", "closed", "missing", "refused"
REPLACED, OFF = "replaced", "off"


@dataclass(frozen=True)
class DeliveredRecord:
    record: dict
    number: int  # of the request that the signed change answers


@dataclass(frozen=True)
class AdjustmentRow:
    """One line of the list in the Extensions window."""

    record: dict
    number: int | None  # None: the person's own adjustment
    state: str
    reason: str
    original: str

    @property
    def can_give_back(self) -> bool:
        """The person removes any own record; a received one is switched off only while it acts."""
        return self.number is None or self.state in (APPLIED, CLOSED, MISSING)


@dataclass
class _Window:
    ref: object
    kind: str
    records: dict = field(default_factory=dict)
    operations: dict = field(default_factory=dict)
    states: dict = field(default_factory=dict)  # key -> state, reason, original caption
    pending: bool = False

    def widget(self) -> QWidget | None:
        window = self.ref()
        return window if window is not None and isValid(window) else None


def delivered_records() -> tuple[DeliveredRecord, ...]:
    from runtime.program_changes.startup import current

    return tuple(DeliveredRecord(record, change.request_number)
                 for change in current().applied.values() for record in change.view)


class ViewAdjustments(QObject):
    """Owner of the adjustments in one process. All calls belong to the GUI thread."""

    changed = Signal()

    def __init__(self, settings_manager=None, *, delivered=delivered_records, parent=None) -> None:
        super().__init__(parent)
        if settings_manager is None:
            from settings_modules.settings_manager import SettingsManager

            settings_manager = SettingsManager.instance()
        self._manager = settings_manager
        self._delivered = delivered()
        self._windows: dict[int, _Window] = {}
        self._filtering = False
        self._chosen = self._records()

    # --- Records --------------------------------------------------------------------------------

    def _own(self) -> list[dict]:
        value = self._manager.get_setting(VIEW_ADJUSTMENTS_KEY, [])
        return value if valid_view_adjustments(value) else []

    def _records(self) -> dict[tuple, dict]:
        """The adjustments in force. A record that is switched off also hides the received one."""
        chosen = {adjustment_key(item.record): item.record for item in self._delivered}
        for item in self._own():
            key = adjustment_key(item)
            chosen.pop(key, None)
            if item["enabled"]:
                chosen[key] = record_part(item)
        return chosen

    def _save(self, after: list[dict]) -> None:
        if len(after) > MAX_VIEW_RECORDS:
            raise ValueError("view_adjustments_limit")
        before = self._own()
        if after != before and not self._manager.apply_settings_patch(
                {VIEW_ADJUSTMENTS_KEY: after}, {VIEW_ADJUSTMENTS_KEY: before}):
            raise OSError("view_adjustments_save_failed")
        self.refresh()

    def _without(self, record: dict) -> list[dict]:
        key = adjustment_key(record)
        return [item for item in self._own() if adjustment_key(item) != key]

    def add(self, record: dict, caption: str = "") -> None:
        """Save the person's own adjustment and show it at once."""
        code = rules.refusal(record)
        if code:
            raise AdjustmentRefused(code)
        self._save([*self._without(record), own_adjustment(record, caption=caption)])

    def give_back(self, row: AdjustmentRow) -> None:
        """Return the control to what the program shows. A received record stays, switched off."""
        after = self._without(row.record)
        if row.number is not None:
            after.append(own_adjustment(row.record, caption=row.original, enabled=False))
        self._save(after)

    def resume(self, row: AdjustmentRow) -> None:
        """Show a received adjustment again."""
        self._save(self._without(row.record))

    def give_back_all(self) -> None:
        received = {adjustment_key(item.record): item.record for item in self._delivered}
        self._save([own_adjustment(record, enabled=False) for record in received.values()
                    if not rules.refusal(record)])

    def rows(self) -> tuple[AdjustmentRow, ...]:
        """Every adjustment, the person's and the received ones, with what became of it."""
        own = {adjustment_key(item): item for item in self._own()}
        latest = {adjustment_key(item.record): item for item in self._delivered}
        result = [self._row(record_part(item), None, item["caption"])
                  for item in own.values() if item["enabled"]]
        for item in self._delivered:
            key = adjustment_key(item.record)
            mine = own.get(key)
            if mine is not None or latest[key] is not item:
                state = OFF if mine is not None and not mine["enabled"] else REPLACED
                result.append(AdjustmentRow(item.record, item.number, state, "",
                                            mine["caption"] if mine is not None else ""))
            else:
                result.append(self._row(item.record, item.number, ""))
        return tuple(result)

    def _row(self, record: dict, number: int | None, caption: str) -> AdjustmentRow:
        reason = rules.refusal(record)
        found = [] if reason else [window.states[key] for window in self._windows.values()
                                   if window.widget() is not None
                                   and (key := adjustment_key(record)) in window.states]
        # Two windows of one kind may differ, for example while a panel of one is not built yet.
        order = (APPLIED, REFUSED, MISSING)
        state, live_reason, original = min(
            found, key=lambda item: order.index(item[0]), default=(REFUSED if reason else CLOSED, reason, ""))
        return AdjustmentRow(record, number, state, live_reason, original or caption)

    # --- Windows --------------------------------------------------------------------------------

    def watch(self, window: QWidget) -> None:
        if not is_adjustable(window):
            return
        known = self._windows.get(id(window))
        if known is None or known.widget() is not window:
            key = id(window)
            known = self._windows[key] = _Window(ref(window), window_kind(window))
            window.destroyed.connect(lambda *_: self._forget(key, known))
            for signal in getattr(window, "_view_refresh_signals", ()):
                signal.connect(lambda *_: self._schedule(known))
            self._sync_filter()
        self._schedule(known)

    def _forget(self, key: int, known: _Window) -> None:
        if self._windows.get(key) is known:
            del self._windows[key]

    def open_windows(self) -> list[QWidget]:
        return [window for window in QApplication.topLevelWidgets()
                if is_adjustable(window) and window.isVisible()]

    def refresh(self) -> None:
        """Bring every open window to the saved records now."""
        self._chosen = self._records()
        self._sync_filter()
        for known in list(self._windows.values()):
            self._apply(known)
        self.changed.emit()

    def _sync_filter(self) -> None:
        # A window that is hidden now still holds its adjustments and takes them back when it opens.
        needed = bool(self._windows and (self._chosen or any(known.records for known in self._windows.values())))
        if needed != self._filtering:
            self._filtering = needed
            app = QApplication.instance()
            (app.installEventFilter if needed else app.removeEventFilter)(self)

    def eventFilter(self, watched, event) -> bool:
        # Show covers a new page, a window that opens and a control that its owner shows again.
        if (isinstance(event, QEvent) and event.type() in (QEvent.Type.Show, QEvent.Type.LanguageChange)
                and isinstance(watched, QWidget) and isValid(watched)):
            current = watched
            while current is not None:
                known = self._windows.get(id(current))
                if known is not None and known.widget() is current:
                    self._schedule(known)
                    break
                current = current.parentWidget()
        return False

    def _schedule(self, known: _Window) -> None:
        """Wait until the owner has finished its own work, then do everything once."""
        if known.pending or not isValid(self):
            return
        known.pending = True

        def run() -> None:
            known.pending = False
            if self._apply(known):
                self.changed.emit()

        QTimer.singleShot(0, self, run)

    def _apply(self, known: _Window) -> bool:
        window = known.widget()
        if window is None or not window.isVisible():
            return False
        before, records = dict(known.states), {
            key: record for key, record in self._chosen.items() if key[0] == known.kind}
        if records != known.records:
            for operation in known.operations.values():
                operation.undo()
            known.records, known.operations, known.states = records, {}, {}
            self._sync_filter()
        for key, operation in list(known.operations.items()):
            if not operation.alive():
                del known.operations[key]
        wanted = [record["path"] for key, record in records.items() if key not in known.operations]
        found = named_widgets(window, wanted)
        for key, record in records.items():
            try:
                known.states[key] = self._put(known, window, key, record, found)
            except Exception:  # one adjustment must not cost the window or the others
                logger.warning("A view adjustment failed: %s", key, exc_info=True)
                known.operations.pop(key, None)
                known.states[key] = (MISSING, "", "")
        return known.states != before

    @staticmethod
    def _put(known: _Window, window: QWidget, key: tuple, record: dict,
             found: list[QWidget]) -> tuple[str, str, str]:
        operation = known.operations.get(key)
        if operation is None:
            control = locate(window, record["target"], record["path"], found)
            if control is None:
                return MISSING, "", ""
            try:
                operation = make_operation(window, control, record)
            except AdjustmentRefused as error:
                return REFUSED, error.code, caption_of(control)
            known.operations[key] = operation
        operation.apply()
        if operation.contested:
            return REFUSED, rules.MANAGED, operation.original
        return APPLIED, "", operation.original


_running: ViewAdjustments | None = None


def running() -> bool:
    return _running is not None and isValid(_running)


def view_adjustments(settings_manager=None) -> ViewAdjustments:
    """The engine of this process; the first call finds the windows that are already open."""
    global _running
    if not running():
        _running = ViewAdjustments(settings_manager, parent=QApplication.instance())
        for window in QApplication.topLevelWidgets():
            _running.watch(window)
    return _running
