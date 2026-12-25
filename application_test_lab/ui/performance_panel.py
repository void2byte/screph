"""Uniform performance evidence for every scenario, including failed runs."""

from PySide6.QtWidgets import QHeaderView, QLabel, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget


class PerformancePanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        self.help = QLabel(self)
        self.help.setWordWrap(True)
        self.table = QTreeWidget(self)
        self.table.setObjectName("applicationTestLabPerformance")
        self.table.setRootIsDecorated(False)
        self.table.setUniformRowHeights(True)
        self.table.setStyleSheet("QTreeView::item { padding: 2px 4px; } QHeaderView::section { padding: 4px; }")
        self._metrics = []
        self.table.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.help)
        layout.addWidget(self.table)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.help.setText(self.tr("p95 — значение, которое не превышают 95% измерений. CPU учитывает потоки приложения; память измеряется выборочно. Общее время сценария включает тестовые паузы."))
        self.table.setHeaderLabels([self.tr("Метрика"), "N", "p50", "p95", self.tr("Максимум"),
                                   self.tr("Единица"), self.tr("Лимит p95")])
        self.table.header().setStretchLastSection(False)
        self.table.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self._populate()

    def show_report(self, report, *, children=()):
        self._metrics = list(report.get("metrics", []))
        for child in children:
            for result in child.get("report", {}).get("results", []):
                for metric in result.get("evidence", {}).get("performance_metrics", {}).get("metrics", []):
                    self._metrics.append(dict(metric, name="restart."+child["phase"]+"."+metric["name"]))
        self._populate()

    def _populate(self):
        self.table.clear()
        for metric in self._metrics:
            def number(key):
                value = metric.get(key)
                return "—" if value is None else f"{value:.2f}"
            row = QTreeWidgetItem([metric["name"], str(metric["count"]), number("p50"), number("p95"),
                                   number("max"), metric["unit"], number("budget")])
            if metric.get("within_budget") is False:
                row.setText(6, row.text(6)+" !")
                font = row.font(6)
                font.setBold(True)
                row.setFont(6, font)
            row.setToolTip(0, metric["name"]+"\n"+self.tr("Незавершённых операций: %1. Сохранено измерений: %2.")
                           .replace("%1", str(metric.get("failed", 0))).replace("%2", str(metric.get("retained", 0))))
            self.table.addTopLevelItem(row)
