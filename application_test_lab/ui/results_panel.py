"""Bounded progress log and inspectable structured per-test evidence."""

import json
from ui_common.compact_icons import set_compact_icon

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHeaderView, QPlainTextEdit, QPushButton, QSplitter, QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget
from .performance_panel import PerformancePanel


class ResultsPanel(QWidget):
    replay_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        splitter = QSplitter(self)
        splitter.setChildrenCollapsible(False)
        self.results = QTreeWidget(splitter)
        self.results.setObjectName("applicationTestLabResults")
        self.results.setHeaderLabels([self.tr("Тест"), self.tr("Повтор"), self.tr("Результат")])
        self.results.header().setStretchLastSection(False)
        self.results.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.results.setMinimumWidth(230)
        tabs = QTabWidget(splitter)
        self.steps = QTreeWidget(tabs)
        self.steps.setObjectName("applicationTestLabSteps")
        self.steps.setHeaderLabels([self.tr("Действие"), self.tr("Ожидалось"), self.tr("Получено"), self.tr("мс")])
        self.steps.setWordWrap(True)
        self.evidence = QPlainTextEdit(tabs)
        self.evidence.setReadOnly(True)
        self.evidence.setObjectName("applicationTestLabEvidence")
        self.evidence.setMaximumBlockCount(3000)
        tabs.addTab(self.steps, self.tr("Шаги"))
        self.performance = PerformancePanel(tabs)
        tabs.addTab(self.performance, self.tr("Производительность"))
        tabs.addTab(self.evidence, "JSON")
        self.tabs = tabs
        # Give the evidence table room for units and budgets as the window grows.
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([320, 900])
        self._records = []
        self.results.currentItemChanged.connect(self._selected)
        layout.addWidget(splitter)
        self.replay_button = QPushButton(self.tr("Повторить этот тест"), self)
        self.replay_button.setObjectName("applicationTestLabReplayButton")
        self.replay_button.setEnabled(False)
        self.replay_button.clicked.connect(self._replay)
        layout.addWidget(self.replay_button)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.results.setHeaderLabels([self.tr("Тест"), self.tr("Повтор"), self.tr("Результат")])
        self.steps.setHeaderLabels([self.tr("Действие"), self.tr("Ожидалось"), self.tr("Получено"), self.tr("мс")])
        self.tabs.setTabText(0, self.tr("Шаги"))
        self.tabs.setTabText(1, self.tr("Производительность"))
        self.performance.retranslate_ui()
        set_compact_icon(self.replay_button, self.tr("Повторить этот тест"), glyph="refresh",
                         tooltip=self.tr("Начать новый запуск выбранного теста с теми же параметрами."))

    def reset(self) -> None:
        self.results.clear()
        self.evidence.clear()
        self.steps.clear()
        self.performance.show_report({})
        self.replay_button.setEnabled(False)
        self._records.clear()

    def add_result(self, result: dict) -> None:
        self._records.append(result)
        item = QTreeWidgetItem([str(result["scenario_id"]), str(result.get("iteration", 1)), str(result["status"])])
        item.setToolTip(0, str(result["scenario_id"]))
        self.results.addTopLevelItem(item)
        self.results.setCurrentItem(item)

    def _selected(self, item, _previous) -> None:
        self.steps.clear()
        self.performance.show_report({})
        self.replay_button.setEnabled(item is not None)
        if item is not None:
            result = self._records[self.results.indexOfTopLevelItem(item)]
            self.evidence.setPlainText(json.dumps(result, ensure_ascii=False, indent=2))
            evidence = result.get("evidence", {})
            self.performance.show_report(evidence.get("performance_metrics", {}), children=evidence.get("child_reports", ()))
            for step in result.get("evidence", {}).get("steps", []):
                if not isinstance(step, dict):
                    self.steps.addTopLevelItem(QTreeWidgetItem([str(step), "", "", ""]))
                    continue
                row = QTreeWidgetItem([str(step.get("action", "")), str(step.get("expected", "")),
                                       str(step.get("actual", step.get("status", ""))), str(step.get("duration_ms", ""))])
                row.setToolTip(0, str(step.get("error", step.get("screenshot", ""))))
                self.steps.addTopLevelItem(row)

    def _replay(self):
        item = self.results.currentItem()
        if item is not None:
            self.replay_requested.emit(self._records[self.results.indexOfTopLevelItem(item)]["scenario_id"])
