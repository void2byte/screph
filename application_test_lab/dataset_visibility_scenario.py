"""Exercise dataset checkboxes through the real item delegate and Selector."""
from application_test_lab.selector_readiness import selector_ready

import json
from time import monotonic
import traceback
from uuid import uuid4

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionViewItem

from .execution import ScenarioExecution


class DatasetVisibilityExecution(ScenarioExecution):
    def __init__(self, context, parent=None):
        super().__init__(parent)
        self.context = context
        self.output = context.workspace_root / f"dataset-visibility-{uuid4().hex[:8]}"
        self.timer = QTimer(self)
        self.timer.setInterval(120)
        self.timer.timeout.connect(self._advance)
        self.done = False
        self.advancing = False
        self.ready = False
        self.pending = None
        self.records = []

    def start(self):
        self.output.mkdir(parents=True)
        self.deadline = monotonic() + 120
        self.selector = self.context.ensure_selector()
        self.selector.resize(1600, 1000)
        self.selector.show()
        self.timer.start()

    def cancel(self):
        self._finish("Dataset visibility scenario cancelled")

    def _advance(self):
        if self.done or self.advancing:
            return
        self.advancing = True
        try:
            if monotonic() >= self.deadline:
                raise TimeoutError("Dataset visibility scenario did not finish")
            if not self.ready:
                self._prepare()
                return
            if self.pending:
                identity, expected, deadline = self.pending
                index = self.widget.model.subject_index("element", identity)
                actual = identity not in self.canvas.hidden_element_ids
                checked = index.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked.value
                if actual != expected or checked != expected:
                    if monotonic() >= deadline:
                        raise TimeoutError(f"Checkbox and Canvas visibility did not agree: {identity}")
                    return
                self.records.append({"element_id": identity, "visible": actual})
                self.pending = None
                self.progress.emit(
                    int(90 * len(self.records) / len(self.actions)),
                    f"Dataset checkbox {len(self.records)}/{len(self.actions)}",
                )
            if len(self.records) < len(self.actions):
                self._click(self.actions[len(self.records)])
                return
            manager = self.canvas.data_manager
            if manager.autosave_in_progress:
                return
            if set(self.canvas.hidden_element_ids) != self.initial_hidden:
                raise AssertionError("Repeated toggles did not restore initial visibility")
            self._finish()
        except Exception as error:
            self._finish(str(error), traceback.format_exc())
        finally:
            self.advancing = False

    def _prepare(self):

        if not selector_ready(self.selector):
            return
        self.canvas = self.selector.canvas_controller
        panel = self.selector.info_panel_controller.view
        self.widget = panel.dataset_areas
        identities = [identity for kind, identity in self.widget.model.subjects
                      if kind == "element"][:3]
        if not identities:
            self._finish(
                "Restore an isolated project containing dataset areas before this scenario",
                "The isolated config-root needs projects/autosave/autosave_session.json "
                "and its artifacts with at least one dataset area.",
                blocked=True,
            )
            return
        self.initial_hidden = set(self.canvas.hidden_element_ids)
        # Pair every off/on transition, including previously hidden areas.
        self.actions = [identity for _ in range(4) for identity in identities for _ in range(2)]
        tabs = panel.element_tree_tabs
        bar = tabs.tabBar()
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton,
                         pos=bar.tabRect(tabs.indexOf(self.widget)).center())
        self.ready = True

    def _click(self, identity):
        tree = self.widget.tree
        index = self.widget.model.subject_index("element", identity)
        tree.expandAll()
        tree.scrollTo(index)
        option = QStyleOptionViewItem()
        option.initFrom(tree)
        tree.itemDelegate(index).initStyleOption(option, index)
        option.rect = tree.visualRect(index)
        check_rect = tree.style().subElementRect(
            QStyle.SubElement.SE_ItemViewItemCheckIndicator, option, tree,
        )
        if check_rect.isEmpty() or not tree.viewport().rect().contains(check_rect.center()):
            raise AssertionError("Dataset checkbox is outside the visible tree")
        expected = identity in self.canvas.hidden_element_ids
        self.pending = identity, expected, monotonic() + 15
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton,
                         pos=check_rect.center(), delay=20)

    def _finish(self, error="", detail="", *, blocked=False):
        if self.done:
            return
        self.done = True
        self.timer.stop()
        from utils.crash_reporting import get_crash_report_manager

        manager = get_crash_report_manager()
        if manager is not None:
            if error and not blocked:
                manager.record_handled_exception("test_lab.dataset_visibility", RuntimeError(error))
            manager.record_runtime_snapshot()
            manager.build_diagnostics_bundle(self.output / "diagnostics.zip")
        self.selector.grab().save(str(self.output / "selector.png"))
        report = {"status": "blocked" if blocked else "failed" if error else "passed", "error": error,
                  "detail": detail, "records": self.records,
                  "qt_platform": QApplication.platformName()}
        path = self.output / "report.json"
        path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        if blocked:
            self.blocked.emit(error, detail)
        elif error:
            self.failed.emit(error, detail)
        else:
            self.completed.emit({"report": str(path), "toggles": len(self.records)})
