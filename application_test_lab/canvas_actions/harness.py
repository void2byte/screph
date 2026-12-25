"""Run every catalogued Canvas action on a copy of a real project.

A driver performs one action through real widgets, menus, keys and mouse
events (``CanvasScene`` input) and asserts what the user would see. The
harness adds the same invariant to every document action: the project changed
and gained one history entry; Undo restores it exactly, Redo reapplies the
same result, and a final Undo leaves the project as it was. After every action
the view is returned to a known state, so one failure does not spoil the rest.
"""

from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
import json
import logging
from time import perf_counter
import traceback

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QAbstractButton, QApplication, QDialog, QMenu, QMessageBox

from screen_selector.selector.domain.selection_subject import SelectionSubject


logger = logging.getLogger(__name__)


class ActionFailed(AssertionError):
    pass


class ActionSkipped(RuntimeError):
    """The copy offers no subject for this action on any frame."""


def require(condition, message):
    if not condition:
        raise ActionFailed(message)


def _payload(value):
    to_payload = getattr(value, "to_payload", None)
    if callable(to_payload):
        return to_payload()
    to_dict = getattr(value, "to_dict", None)
    return to_dict() if callable(to_dict) else repr(value)


def document_signature(canvas) -> str:
    """Digest of everything an authoring command may change."""
    return _digest(document_state(canvas))


def _digest(state) -> str:
    return sha256(json.dumps(state, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _field_difference(index, before, after) -> str:
    """One differing field; for a JSON object (properties) the keys that differ."""
    try:
        old, new = json.loads(before), json.loads(after)
    except (TypeError, ValueError):
        old = new = None
    if isinstance(old, dict) and isinstance(new, dict):
        keys = sorted(k for k in set(old) | set(new) if old.get(k) != new.get(k))
        return f"поле {index}: " + ", ".join(
            f"{k}: {json.dumps(old.get(k), ensure_ascii=False, default=str)[:120]} → "
            f"{json.dumps(new.get(k), ensure_ascii=False, default=str)[:120]}" for k in keys[:3])
    return f"поле {index}: {str(before)[:160]} → {str(after)[:160]}"


def state_difference(expected, actual, limit=4) -> str:
    """Where two document states differ, briefly: for a failed Undo/Redo check."""
    rows = []
    for part in ("elements", "features", "edges"):
        before, after = expected.get(part, {}), actual.get(part, {})
        for key in sorted(set(before) | set(after)):
            if before.get(key) == after.get(key):
                continue
            if key not in after:
                rows.append(f"{part}[{key}] пропал")
            elif key not in before:
                rows.append(f"{part}[{key}] лишний")
            else:
                fields = [i for i, (a, b) in enumerate(zip(before[key], after[key])) if a != b]
                detail = "; ".join(_field_difference(i, before[key][i], after[key][i]) for i in fields[:2])
                rows.append(f"{part}[{key}] {detail}")
    for part in ("hidden", "locked", "tracks"):
        if expected.get(part) != actual.get(part):
            rows.append(f"{part} отличается")
    return f"{len(rows)} расхождений: " + " | ".join(rows[:limit]) if rows else "расхождений нет"


def document_state(canvas) -> dict:
    """Everything an authoring command may change, as comparable plain values."""
    elements = {}
    for key, value in canvas.elements_map.items():
        geometry = getattr(value, "geometry_v1", None)
        elements[str(key)] = [
            value.x1, value.y1, value.x2, value.y2, value.name, value.description_human,
            str(getattr(value, "parent_id", "") or ""),
            _payload(geometry) if geometry is not None else None,
            json.dumps(value.properties or {}, sort_keys=True, default=str),
        ]
        elements[str(key)].append(str(getattr(value, "element_type", "") or ""))
    features = {str(key): [_payload(value.geometry), json.dumps(value.properties or {}, sort_keys=True, default=str),
                           json.dumps(getattr(value, "source", {}) or {}, sort_keys=True, default=str),
                           str(getattr(value, "kind", "")), str(getattr(value, "name", "") or ""),
                           str(getattr(value, "owner_element_id", "") or "")]
                for key, value in canvas.features_map.items()}
    edges = {}
    for key, edge in canvas.edges_map.items():
        edges[str(key)] = [str(getattr(edge, "edge_type", "")), repr(getattr(edge, "source", "")),
                           repr(getattr(edge, "target", "")), str(getattr(edge, "description", "") or "")]
    state = {
        "elements": elements, "features": features, "edges": edges,
        "hidden": [sorted(map(str, canvas.hidden_element_ids)), sorted(map(str, canvas.hidden_feature_ids)),
                   sorted(map(str, canvas.hidden_edge_ids))],
        "locked": sorted(f"{getattr(kind, 'value', kind)}:{key}"
                         for kind, key in getattr(canvas, "locked_canvas_objects", ()) or ()),
    }
    return json.loads(json.dumps(state, sort_keys=True, default=str))


class ActionHarness:
    def __init__(self, ex):
        self.ex = ex
        self.scene = ex.scene
        self.canvas = ex.canvas
        self.selector = ex.selector
        self.view = self.scene.view
        # Window messages on the real platform: the user's cursor and keyboard stay theirs.
        self.input = self.scene.input
        self.history = self.selector.project_undo_service
        self.results: dict[str, dict] = {}
        self.subjects: dict[str, object] = {}

    # --- state -------------------------------------------------------------------------------
    def stack_index(self) -> int:
        return int(self.history.stack.index())

    def state(self) -> dict:
        """The Canvas document and the temporal tracks (sidecar of the project, same undo history)."""
        state = document_state(self.canvas)
        provider = getattr(self.selector, "temporal_markup_service_provider", None)
        service = provider() if callable(provider) else None
        if service is not None:
            state["tracks"] = repr(sorted(service.snapshot().tracks, key=lambda track: track.track_id))
        return state

    def signature(self) -> str:
        return _digest(self.state())

    def tool_state(self) -> dict:
        checked = sorted(button.objectName() for button in self.selector.findChildren(QAbstractButton)
                         if button.objectName().startswith("ToolsPanel") and button.isCheckable()
                         and button.isChecked())
        return {"mode": self.canvas.mode.value, "checked": checked}

    def view_state(self) -> dict:
        scroll = self.scroll_area()
        return {
            "tools": self.tool_state(),
            "scale": round(float(self.view.scale_factor), 5),
            "scroll": [scroll.horizontalScrollBar().value(), scroll.verticalScrollBar().value()] if scroll else None,
            "selection": repr(self.canvas.selection_subject),
            "selection_set": sorted(map(repr, self.canvas.selection_set)),
            "object_display": str(self.canvas.object_display_mode),
            "isolated": sorted(map(repr, self.canvas.frame_action_state.isolated)),
            "hidden": [len(self.canvas.hidden_element_ids), len(self.canvas.hidden_feature_ids)],
        }

    def scroll_area(self):
        widget = self.view.parentWidget()
        while widget is not None and not hasattr(widget, "horizontalScrollBar"):
            widget = widget.parentWidget()
        return widget

    # --- subjects ---------------------------------------------------------------------------
    def subject(self, name) -> SelectionSubject:
        value = self.subjects.get(name)
        if value is None:
            raise ActionSkipped(f"На кадре копии нет объекта для роли «{name}»")
        return value

    def center(self, subject):
        x1, y1, x2, y2 = self.scene.bounds(subject)
        return (x1 + x2) / 2, (y1 + y2) / 2

    def inside(self, subject, fx=0.5, fy=0.5):
        x1, y1, x2, y2 = self.scene.bounds(subject)
        return x1 + (x2 - x1) * fx, y1 + (y2 - y1) * fy

    def select(self, subject):
        self.scene.tool("select")
        x, y = self.inside(subject, 0.5, 0.5)
        self.scene.click(x, y)
        if self.canvas.selection_subject != subject:
            # A frame under a child: pick it directly instead of guessing a free point.
            self.canvas.set_selection_subject(subject)
        require(self.canvas.selection_subject == subject, f"Не удалось выбрать {subject}")

    # --- menus and dialogs -------------------------------------------------------------------
    def active_menu(self) -> QMenu:
        menus = [menu for menu in getattr(self.view, "_active_context_menus", ()) if menu.isVisible()]
        if not menus:
            menus = [w for w in QApplication.topLevelWidgets() if isinstance(w, QMenu) and w.isVisible()]
        require(menus, "Контекстное меню не открылось")
        return menus[-1]

    def open_menu(self, subject=None, point=None):
        self.scene.tool("select")
        if point is None:
            point = self.inside(subject, 0.5, 0.5)
        self.scene.click(*point, button=Qt.MouseButton.RightButton)
        return self.active_menu()

    @staticmethod
    def menu_actions(menu):
        for action in menu.actions():
            yield action
            if action.menu() is not None:
                yield from ActionHarness.menu_actions(action.menu())

    def find_action(self, menu, *, name="", text="", data=None, enabled=True) -> QAction:
        for action in self.menu_actions(menu):
            if name and action.objectName() != name:
                continue
            if text and text not in action.text().replace("&", ""):
                continue
            if data is not None and action.data() != data:
                continue
            if enabled and not action.isEnabled():
                continue
            if name or text or data is not None:
                return action
        raise ActionFailed(f"В меню нет пункта name={name!r} text={text!r}")

    def trigger(self, menu, action):
        geometry = menu.actionGeometry(action)
        if action in menu.actions() and geometry.isValid() and not geometry.isEmpty():
            self.input.click(menu, geometry.center())
        else:
            action.trigger()
        self.close_menus()

    def close_menus(self):
        for widget in QApplication.topLevelWidgets():
            if isinstance(widget, QMenu) and widget.isVisible():
                widget.hide()

    @contextmanager
    def answer_dialogs(self, handler=None):
        """Answer modal dialogs opened by the action; ``handler(dialog)`` may fill fields first."""
        answered = []
        timer = QTimer(self.selector)
        timer.setInterval(25)

        def poll():
            dialog = QApplication.activeModalWidget()
            if dialog is None or dialog in answered:
                return
            answered.append(dialog)
            if handler is not None and handler(dialog):
                return
            if isinstance(dialog, QMessageBox):
                for role in (QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.Ok):
                    button = dialog.button(role)
                    if button is not None:
                        self.input.click(button, button.rect().center())
                        return
            if isinstance(dialog, QDialog):
                dialog.accept()

        timer.timeout.connect(poll)
        timer.start()
        try:
            yield answered
        finally:
            timer.stop()
            timer.deleteLater()

    # --- view restoration ------------------------------------------------------------------
    def reset_view(self):
        self.close_menus()
        popup = QApplication.activePopupWidget()
        if popup is not None:
            popup.hide()
        self.scene.reset_transient_interaction()
        if self.canvas.frame_action_state.isolated:
            self.canvas.frame_action_state.isolated = frozenset()
        self.scene.tool("select")
        self.canvas.clear_selection_set(reason="test_lab_action_reset")
        self.canvas.set_selection_subject(SelectionSubject.none())
        # A person works on a large project with the markup of the current frame;
        # only the drivers of the display switch itself show other images.
        self.canvas.set_object_display_mode("current_image")
        self.selector.fit_zoom()

    # --- running ----------------------------------------------------------------------------
    def undo(self):
        self.scene.action("selectorUndoAction")

    def redo(self):
        self.scene.action("selectorRedoAction")

    def rewind(self, index):
        guard = 0
        while self.stack_index() > index and self.history.can_undo and guard < 20:
            self.undo()
            guard += 1

    def forward(self, index):
        guard = 0
        while self.stack_index() < index and self.history.can_redo and guard < 20:
            self.redo()
            guard += 1

    def history_labels(self, start=0):
        """Labels of the history entries from ``start`` up to the current one, oldest first."""
        stack = self.history.stack
        return [stack.text(index) for index in range(max(0, start), stack.index())]

    def note(self, **evidence):
        """Attach evidence to the report record of the action being run."""
        if self.results:
            self.results[next(reversed(self.results))].update(evidence)

    def rebase(self):
        """End of the driver's preconditions: the invariant applies to what follows.

        A driver that first needs a document state made through the UI (an object
        to unlock, a polygon to edit) calls this after making it. The
        preconditions are undone together with the action afterwards.
        """
        state = self.state()
        self._baseline = (self.stack_index(), _digest(state), state)

    def _require_state(self, expected, message):
        actual = self.state()
        if _digest(actual) != _digest(expected):
            raise ActionFailed(f"{message}: {state_difference(expected, actual)}")

    def _remove_leftovers(self, record, origin_state):
        """Delete objects a failed Undo left behind: a frame over the working one would fail
        the actions that follow. The failure itself is already in the record."""
        left = [SelectionSubject.element(key) for key in self.canvas.elements_map if key not in origin_state["elements"]]
        left += [SelectionSubject.feature(key) for key in self.canvas.features_map if key not in origin_state["features"]]
        if left:
            record["removed_leftovers"] = [str(subject.id) for subject in left]
            self.canvas.delete_subjects(tuple(left))
            yield self.ex.settle(0.1)
        record["project_restored"] = _digest(self.state()) == _digest(origin_state)

    def run(self, action, driver):
        ex = self.ex
        record = {"surface": action.surface, "effect": action.effect, "title": action.title}
        self.results[action.id] = record
        origin_state = self.state()
        origin_index, origin_signature = self.stack_index(), _digest(origin_state)
        self._baseline = (origin_index, origin_signature, origin_state)
        started = perf_counter()
        try:
            yield from driver(self)
            yield ex.settle(0.1)
            start_index, start_signature, start_state = self._baseline
            if action.effect == "document":
                after_state = self.state()
                after = _digest(after_state)
                require(after != start_signature, "Действие не изменило проект")
                end_index = self.stack_index()
                require(end_index > start_index, "Действие не добавило запись в историю")
                if end_index > start_index + 1:  # one Undo does not take the whole action back
                    self.note(history=self.history_labels(start_index))
                self.rewind(start_index)
                yield ex.settle(0.1)
                self._require_state(start_state, "Отмена не вернула проект")
                # A write that arrives after Undo drops the Redo branch, also when it changes nothing.
                require(self.stack_index() == start_index and self.history.can_redo,
                        f"После отмены повтор недоступен; в историю попало: {self.history_labels(start_index)}, "
                        f"позиция {start_index} → {self.stack_index()}")
                self.forward(end_index)
                yield ex.settle(0.1)
                self._require_state(after_state, "Повтор дал другой результат")
                self.rewind(start_index)
                yield ex.settle(0.1)
                self._require_state(start_state, "Повторная отмена не вернула проект")
            if start_index != origin_index:
                self.rewind(origin_index)
                yield ex.settle(0.1)
                self._require_state(origin_state, "Отмена подготовки не вернула проект")
            record["status"] = "passed"
        except ActionSkipped as skipped:
            record.update(status="skipped", detail=str(skipped))
            self.rewind(origin_index)
            yield ex.settle(0.1)
            yield from self._remove_leftovers(record, origin_state)
        except Exception as error:  # one action must not stop the others
            record.update(status="failed", detail=str(error),
                          trace=traceback.format_exc(limit=6)[-1600:])
            self.close_menus()
            self.reset_view()
            self.rewind(origin_index)
            yield ex.settle(0.1)
            if self.signature() != origin_signature:
                yield from self._remove_leftovers(record, origin_state)
        finally:
            record["ms"] = round((perf_counter() - started) * 1000)
            # One line per action in the application log: a run cut by its time limit still shows them.
            logger.info("Canvas action %s: %s %s ms %s", action.id, record.get("status"), record["ms"],
                        str(record.get("detail") or "")[:300])
        self.reset_view()
        yield ex.settle(0.05)
