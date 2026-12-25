"""Persistent, local status rows for demonstration window recordings."""

from __future__ import annotations

import json
from pathlib import Path

from ui_common.compact_icons import set_compact_icon

from PySide6.QtCore import QCoreApplication, QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from application_test_lab.demonstrations import DEMONSTRATIONS


class DemoRecordingsWidget(QGroupBox):
    """Show every export reported by the run-owned video export queue."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("applicationTestLabDemoRecordings")
        self._records: dict[Path, dict] = {}
        self._close_waiting = False
        layout = QVBoxLayout(self)
        self.explanation = QLabel(self)
        self.explanation.setObjectName("applicationTestLabDemoRecordingsExplanation")
        self.explanation.setWordWrap(True)
        self.explanation.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.explanation)

        self.record_video = QCheckBox(self)
        self.record_video.setObjectName("applicationTestLabDemoRecordVideo")
        self.record_video.setChecked(True)
        layout.addWidget(self.record_video)

        root_row = QHBoxLayout()
        self.recordings_root = QLineEdit(self)
        self.recordings_root.setObjectName("applicationTestLabDemoRecordingsRoot")
        self.recordings_root.setReadOnly(True)
        self.copy_root = QPushButton(self)
        self.copy_root.clicked.connect(lambda: self._copy(self.recordings_root.text()))
        root_row.addWidget(self.recordings_root, 1)
        root_row.addWidget(self.copy_root)
        layout.addLayout(root_row)

        self.status = QLabel(self)
        self.status.setObjectName("applicationTestLabDemonstrationsExportStatus")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)

        self.list = QTreeWidget(self)
        self.list.setObjectName("applicationTestLabDemoRecordingsList")
        self.list.setRootIsDecorated(False)
        self.list.setAlternatingRowColors(True)
        self.list.setSelectionBehavior(QTreeWidget.SelectionBehavior.SelectRows)
        self.list.setSelectionMode(QTreeWidget.SelectionMode.SingleSelection)
        self.list.currentItemChanged.connect(self._show_current)
        layout.addWidget(self.list)

        self.detail = QLabel(self)
        self.detail.setObjectName("applicationTestLabDemoRecordingDetail")
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.detail)

        paths = QFormLayout()
        self.recording_path = QLineEdit(self)
        self.recording_path.setObjectName("applicationTestLabDemoRecordingPath")
        self.recording_path.setReadOnly(True)
        self.video_path = QLineEdit(self)
        self.video_path.setObjectName("applicationTestLabDemoRecordingVideoPath")
        self.video_path.setReadOnly(True)
        layout.addLayout(paths)
        self._paths = paths

        self.copy_folder = QPushButton(self)
        self.copy_folder.clicked.connect(lambda: self._copy(self.recording_path.text()))
        self.open_folder = QPushButton(self)
        self.open_folder.clicked.connect(lambda: self._open(self.recording_path.text()))
        self.copy_video = QPushButton(self)
        self.copy_video.clicked.connect(lambda: self._copy(self.video_path.text()))
        self.open_video = QPushButton(self)
        self.open_video.clicked.connect(lambda: self._open(self.video_path.text()))
        # Each action stays next to the path it operates on. Nested layouts keep
        # the original QWidget parents used by recorded demonstration targets.
        self._recording_row = QHBoxLayout()
        self._video_row = QHBoxLayout()
        for row, field, copy, open_button in (
            (self._recording_row, self.recording_path, self.copy_folder, self.open_folder),
            (self._video_row, self.video_path, self.copy_video, self.open_video),
        ):
            row.addWidget(field, 1)
            row.addWidget(copy)
            row.addWidget(open_button)
            paths.addRow(QLabel(self), row)
        focus_order = (self.recording_path, self.copy_folder, self.open_folder,
                       self.video_path, self.copy_video, self.open_video)
        for previous, following in zip(focus_order, focus_order[1:]):
            self.setTabOrder(previous, following)
        self.retranslate_ui()
        self._show_current(None)

    @staticmethod
    def _partial_video(root: Path) -> Path | None:
        for name in ("tour.partial.mp4", "tour.mp4"):
            path = root / name
            if path.is_file():
                return path
        return None

    def set_export_status(self, status: str, path: str = "", detail: str = "") -> None:
        if status == "waiting_close":
            self._close_waiting = True
            self._refresh_status()
            return
        self._close_waiting = False
        if not path:
            return
        candidate = Path(path).expanduser().resolve(strict=False)
        video_statuses = {"passed", "already_exported"}
        root = candidate.parent if status in video_statuses else candidate
        record = self._records.setdefault(root, {"status": status, "video": None, "detail": ""})
        record["status"] = status
        record["detail"] = detail
        if status in video_statuses:
            record["video"] = candidate
        elif status == "failed":
            record["video"] = self._partial_video(root) or record["video"]
        self._render_records(current=self._selected_root() or root)

    def set_recording_root(self, path: str | Path) -> None:
        """Expose the configured session workspace before its first export."""
        root = Path(path).expanduser().resolve(strict=False)
        self.recordings_root.setText(str(root))
        self.copy_root.setEnabled(True)

    def _render_records(self, *, current: Path | None = None) -> None:
        selected = current or self._selected_root()
        self.list.clear()
        for root, record in self._records.items():
            item = QTreeWidgetItem(self.list)
            item.setData(0, Qt.ItemDataRole.UserRole, str(root))
            item.setText(0, self._scenario_name(root))
            item.setText(1, self._status_text(record))
            item.setText(2, str(root))
            item.setText(3, str(record["video"] or ""))
            detail = self._detail_text(record)
            for column in range(4):
                item.setToolTip(column, detail)
            if root == selected:
                self.list.setCurrentItem(item)
        self._refresh_status()
        if self.list.currentItem() is None:
            self._show_current(None)
        self.list.resizeColumnToContents(0)
        self.list.resizeColumnToContents(1)

    def _selected_root(self) -> Path | None:
        item = self.list.currentItem()
        return Path(item.data(0, Qt.ItemDataRole.UserRole)) if item is not None else None

    def _show_current(self, item, _previous=None) -> None:
        root = Path(item.data(0, Qt.ItemDataRole.UserRole)) if item is not None else None
        record = self._records.get(root) if root is not None else None
        self.recording_path.setText(str(root or ""))
        video = record["video"] if record is not None else None
        self.detail.setText(self._detail_text(record) if record is not None else "")
        self.video_path.setText(str(video or ""))
        has_folder = root is not None and root.is_dir()
        has_video = video is not None and video.is_file()
        for button in (self.copy_folder, self.open_folder):
            button.setEnabled(has_folder)
        for button in (self.copy_video, self.open_video):
            button.setEnabled(has_video)

    def _refresh_status(self) -> None:
        if self._close_waiting:
            self.status.setText(self.tr("Закрытие лаборатории ждёт завершения экспорта видео."))
        elif not self._records:
            self.status.setText(self.tr("Записей окон демонстраций пока нет."))
        else:
            self.status.clear()

    def _status_text(self, record: dict) -> str:
        status = record["status"]
        video = record.get("video")
        if status in {"passed", "already_exported"} and video is not None and video.name.endswith(".partial.mp4"):
            return self.tr("Частичная запись готова")
        return {
            "queued": self.tr("Ожидает экспорта"),
            "running": self.tr("Экспортируется"),
            "passed": self.tr("MP4 готов"),
            "already_exported": self.tr("MP4 уже готов"),
            "failed": self.tr("Ошибка экспорта"),
        }.get(status, status)

    def _detail_text(self, record: dict) -> str:
        status = self._status_text(record)
        detail = str(record.get("detail") or "")
        video = record.get("video")
        if video is not None and video.name.endswith(".partial.mp4"):
            partial_note = self.tr(
                "Частичная запись не подтверждает успешное завершение сценария."
            )
            return "\n".join(part for part in (status, detail, partial_note) if part)
        return "\n".join(part for part in (status, detail) if part)

    def _scenario_name(self, root: Path) -> str:
        """Return a bounded, plain-text label from the run's own report."""
        report = root / "tour-report.json"
        try:
            if not report.is_file():
                return root.name
            with report.open("rb") as source:
                raw = source.read(1_000_001)
            if len(raw) > 1_000_000:
                return root.name
            payload = json.loads(raw.decode("utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            return root.name
        if not isinstance(payload, dict):
            return root.name
        scenario_id = (
            "agent.annotation-demo.external" if payload.get("preset") == "agent-annotation"
            else {"Edges": "demo.cv-practice-edges", "Color": "demo.cv-practice-color",
                  "AdaptiveThreshold": "demo.cv-practice-threshold"}.get(str(payload.get("method_id")))
        )
        chapter = payload.get("chapter")
        for definition in DEMONSTRATIONS:
            if definition.scenario_id == scenario_id or (isinstance(chapter, str) and definition.chapter == chapter):
                return QCoreApplication.translate("ApplicationTestLabCatalog", definition.title)
        return root.name

    @staticmethod
    def _copy(value: str) -> None:
        if value:
            QApplication.clipboard().setText(value)

    @staticmethod
    def _open(value: str) -> None:
        path = Path(value)
        if path.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def retranslate_ui(self) -> None:
        self.setTitle(self.tr("Записи окон демонстраций"))
        self.explanation.setText(self.tr(
            "Здесь показаны только запись окна демонстрации и экспорт MP4. Ошибка сценария остаётся в результатах запуска."
        ))
        self.record_video.setText(self.tr("Записывать окна демонстраций"))
        self.record_video.setToolTip(self.tr(
            "Записывается окно демонстрации, а не импортируемое учебное видео."
        ))
        self.recordings_root.setPlaceholderText(self.tr("Каталог записи появится после настройки сессии"))
        set_compact_icon(self.copy_root, self.tr("Копировать путь к каталогу записей"), glyph="copy")
        self.list.setHeaderLabels((
            self.tr("Демонстрация"),
            self.tr("Экспорт"),
            self.tr("Каталог записи"),
            self.tr("MP4"),
        ))
        self._paths.labelForField(self._recording_row).setText(self.tr("Каталог"))
        self._paths.labelForField(self._video_row).setText(self.tr("Видео"))
        set_compact_icon(self.copy_folder, self.tr("Копировать путь к каталогу выбранной записи"), glyph="copy")
        set_compact_icon(self.open_folder, self.tr("Открыть каталог выбранной записи в проводнике"), glyph="folder-external")
        set_compact_icon(self.copy_video, self.tr("Копировать путь к MP4"), glyph="copy")
        set_compact_icon(self.open_video, self.tr("Открыть MP4 во внешнем проигрывателе"), glyph="external")
        self._render_records()
