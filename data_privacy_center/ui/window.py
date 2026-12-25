"""Functional, intentionally plain Data & Privacy Center window."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QDateTime, QLocale, QRunnable, Qt, QThreadPool, Slot
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from capability_registry.composition import build_default_capability_registry
from capability_registry.contracts import ProbeClass
from data_privacy_center.composition import build_default_data_privacy_service
from data_privacy_center.contracts import (
    CleanupAction,
    CleanupCapability,
    RetentionPolicy,
)
from ui_common.worker_result import WorkerResult

_SHOWN_ITEMS = 10


class _CallableJob(QRunnable):
    """One background call; the GUI thread also needs to know what it was for."""

    def __init__(
        self,
        key: str,
        callback: Callable[[], object],
        success_callback: Callable[[object], None],
        status_label: QLabel,
        button: QPushButton,
        deliver: Callable[[object], None],
    ) -> None:
        super().__init__()
        self.key = key
        self.callback = callback
        self.success_callback = success_callback
        self.status_label = status_label
        self.button = button
        self.result = WorkerResult(deliver)

    @Slot()
    def run(self) -> None:
        value, error_code = None, ""
        try:
            value = self.callback()
        except Exception as exc:
            error_code = type(exc).__name__
        self.result.deliver(self.key, value, error_code)


class DataPrivacyCenterWindow(QMainWindow):
    """Separate lazy window; opening it performs no owner writes."""

    def __init__(self, parent=None, *, project_entries=()) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.setWindowTitle(self.tr("Screph — Данные и приватность"))
        self.resize(980, 620)
        self._capability_registry = build_default_capability_registry()
        self._data_service = build_default_data_privacy_service(
            project_entries=project_entries
        )
        self._thread_pool = QThreadPool.globalInstance()
        self._jobs: dict[str, _CallableJob] = {}
        self._pending_cleanup_plan = None
        self._policy_controls_area_id = ""
        self._closing = False
        self._build_ui()
        self._populate_capability_definitions()
        self._populate_data_descriptors()

    def _build_ui(self) -> None:
        self.tabs = QTabWidget(self)
        self.tabs.addTab(self._build_capabilities_page(), self.tr("Возможности"))
        self.data_page = self._build_data_page()
        self.tabs.addTab(self.data_page, self.tr("Данные и приватность"))
        self.setCentralWidget(self.tabs)

    def select_data_area(self, area_id: str) -> None:
        """Show the data page with this area chosen, so that its cleanup controls are ready."""
        self.tabs.setCurrentWidget(self.data_page)
        for row in range(self.data_table.rowCount()):
            item = self.data_table.item(row, 0)
            if item.data(Qt.ItemDataRole.UserRole) == area_id:
                self.data_table.selectRow(row)
                self.data_table.scrollToItem(item)
                return
        raise ValueError(f"Unknown data area: {area_id}.")

    def _build_capabilities_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        controls = QHBoxLayout()
        self.capability_refresh_button = QPushButton(
            self.tr("Проверить локально"),
            page,
        )
        self.capability_refresh_button.clicked.connect(self.refresh_capabilities)
        self.capability_status = QLabel(
            self.tr("Проверки ещё не запускались"),
            page,
        )
        controls.addWidget(self.capability_refresh_button)
        controls.addWidget(self.capability_status, 1)
        layout.addLayout(controls)

        self.capability_table = QTableWidget(0, 5, page)
        self.capability_table.setHorizontalHeaderLabels(
            (
                self.tr("Возможность"),
                self.tr("Состояние"),
                self.tr("Категория"),
                self.tr("Владелец"),
                self.tr("Причины"),
            )
        )
        self.capability_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.capability_table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows
        )
        self.capability_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.capability_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.capability_table, 1)
        return page

    def _build_data_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        controls = QHBoxLayout()
        self.data_refresh_button = QPushButton(
            self.tr("Собрать инвентаризацию"),
            page,
        )
        self.data_refresh_button.clicked.connect(self.refresh_data)
        self.data_status = QLabel(
            self.tr("Файловая система ещё не сканировалась"),
            page,
        )
        controls.addWidget(self.data_refresh_button)
        controls.addWidget(self.data_status, 1)
        layout.addLayout(controls)

        self.data_table = QTableWidget(0, 7, page)
        self.data_table.setHorizontalHeaderLabels(
            (
                self.tr("Область"),
                self.tr("Состояние"),
                self.tr("Файлы"),
                self.tr("Размер"),
                self.tr("Класс"),
                self.tr("Очистка"),
                self.tr("Применение политики"),
            )
        )
        self.data_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.data_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.data_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.data_table.itemSelectionChanged.connect(self._on_data_selection_changed)
        self.data_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.data_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.data_table, 1)

        cleanup_controls = QHBoxLayout()
        self.cleanup_age_checkbox = QCheckBox(
            self.tr("Старше, дней:"),
            page,
        )
        self.cleanup_age_checkbox.setChecked(True)
        self.cleanup_age_days = QSpinBox(page)
        self.cleanup_age_days.setMaximum(36500)
        self.cleanup_age_days.setValue(90)
        self.cleanup_count_checkbox = QCheckBox(
            self.tr("Оставить последних:"),
            page,
        )
        self.cleanup_max_items = QSpinBox(page)
        self.cleanup_max_items.setRange(1, 10_000_000)
        self.cleanup_max_items.setValue(1000)
        self.cleanup_preview_button = QPushButton(
            self.tr("Сформировать план"),
            page,
        )
        self.cleanup_save_policy_button = QPushButton(
            self.tr("Сохранить правило"),
            page,
        )
        self.cleanup_reset_policy_button = QPushButton(
            self.tr("Сбросить правило"),
            page,
        )
        self.cleanup_execute_button = QPushButton(
            self.tr("Выполнить план"),
            page,
        )
        self.cleanup_preview_button.setEnabled(False)
        self.cleanup_save_policy_button.setEnabled(False)
        self.cleanup_reset_policy_button.setEnabled(False)
        self.cleanup_execute_button.setEnabled(False)
        self.cleanup_preview_button.clicked.connect(self.preview_selected_cleanup)
        self.cleanup_execute_button.clicked.connect(self.execute_pending_cleanup)
        self.cleanup_save_policy_button.clicked.connect(self.save_selected_policy)
        self.cleanup_reset_policy_button.clicked.connect(self.reset_selected_policy)
        cleanup_controls.addWidget(self.cleanup_age_checkbox)
        cleanup_controls.addWidget(self.cleanup_age_days)
        cleanup_controls.addWidget(self.cleanup_count_checkbox)
        cleanup_controls.addWidget(self.cleanup_max_items)
        cleanup_controls.addStretch(1)
        cleanup_controls.addWidget(self.cleanup_save_policy_button)
        cleanup_controls.addWidget(self.cleanup_reset_policy_button)
        cleanup_controls.addWidget(self.cleanup_preview_button)
        cleanup_controls.addWidget(self.cleanup_execute_button)
        layout.addLayout(cleanup_controls)
        self.policy_status = QLabel(page)
        self.policy_status.setWordWrap(True)
        layout.addWidget(self.policy_status)
        self.cleanup_status = QLabel(
            self.tr("Выберите область с поддержкой ручной очистки"),
            page,
        )
        self.cleanup_status.setWordWrap(True)
        layout.addWidget(self.cleanup_status)
        return page

    @Slot()
    def refresh_capabilities(self) -> None:
        if "capabilities" in self._jobs:
            return
        self.capability_refresh_button.setEnabled(False)
        self.capability_status.setText(self.tr("Проверка…"))
        self._start_job(
            "capabilities",
            self._refresh_local_capabilities,
            self._apply_capability_snapshots,
            self.capability_status,
            self.capability_refresh_button,
        )

    def _refresh_local_capabilities(self):
        passive = self._capability_registry.refresh_passive(max_workers=3)
        passive_io = self._capability_registry.refresh_probe_class(
            ProbeClass.PASSIVE_IO,
            max_workers=2,
        )
        return (*passive, *passive_io)

    @Slot()
    def refresh_data(self) -> None:
        if "data" in self._jobs:
            return
        self.data_refresh_button.setEnabled(False)
        self.data_status.setText(self.tr("Инвентаризация…"))
        self._start_job(
            "data",
            lambda: self._data_service.inventory(
                max_workers=3,
                max_entries_per_provider=50_000,
                max_seconds_per_provider=2.0,
            ),
            self._apply_data_summary,
            self.data_status,
            self.data_refresh_button,
        )

    def _start_job(
        self,
        key: str,
        callback: Callable[[], object],
        success_callback: Callable[[object], None],
        status_label: QLabel,
        button: QPushButton,
    ) -> None:
        job = _CallableJob(
            key, callback, success_callback, status_label, button, self._job_finished
        )
        self._jobs[key] = job
        self._thread_pool.start(job)

    @Slot(object)
    def _job_finished(self, values) -> None:
        key, value, error_code = values
        job = self._jobs[key]
        try:
            if error_code:
                job.status_label.setText(self.tr("Ошибка: {}").format(error_code))
            else:
                job.success_callback(value)
        finally:
            del self._jobs[key]
            if not self._closing:
                if key == "cleanup_execute":
                    job.button.setEnabled(self._pending_cleanup_plan is not None)
                elif key == "cleanup_preview":
                    job.button.setEnabled(self._selected_area_supports_cleanup())
                else:
                    job.button.setEnabled(True)

    def _populate_capability_definitions(self) -> None:
        definitions = self._capability_registry.definitions()
        self.capability_table.setRowCount(len(definitions))
        for row, definition in enumerate(definitions):
            snapshot = self._capability_registry.get_snapshot(definition.capability_id)
            state = snapshot.effective_state().value if snapshot is not None else "not_checked"
            reasons = _capability_reason_text(snapshot)
            _set_row(
                self.capability_table,
                row,
                (
                    definition.title,
                    state,
                    definition.category,
                    definition.owner_id,
                    reasons,
                ),
            )

    @Slot(object)
    def _apply_capability_snapshots(self, _snapshots) -> None:
        if self._closing:
            return
        self._populate_capability_definitions()
        checked = len(self._capability_registry.snapshots())
        self.capability_status.setText(
            self.tr("Проверено возможностей: {}").format(checked)
        )

    def _populate_data_descriptors(self, snapshot_by_id=None) -> None:
        snapshots = dict(snapshot_by_id or {})
        descriptors = self._data_service.registry.descriptors()
        selected_area_id = self._selected_data_area_id()
        self.data_table.setRowCount(len(descriptors))
        for row, descriptor in enumerate(descriptors):
            snapshot = snapshots.get(descriptor.area_id)
            _set_row(
                self.data_table,
                row,
                (
                    descriptor.title,
                    snapshot.status.value if snapshot else "not_scanned",
                    str(snapshot.file_count) if snapshot else "—",
                    _format_bytes(snapshot.byte_count) if snapshot else "—",
                    descriptor.data_class.value,
                    descriptor.cleanup_capability.value,
                    descriptor.enforcement_source.value,
                ),
            )
            title_item = self.data_table.item(row, 0)
            if title_item is not None:
                title_item.setData(
                    Qt.ItemDataRole.UserRole,
                    descriptor.area_id,
                )
            if descriptor.area_id == selected_area_id:
                self.data_table.selectRow(row)

    @Slot(object)
    def _apply_data_summary(self, summary) -> None:
        if self._closing:
            return
        by_id = {item.area_id: item for item in summary.snapshots}
        self._populate_data_descriptors(by_id)
        self.data_status.setText(
            self.tr(
                "Файлов: {files}; объём: {size}; неполных областей: {incomplete}"
            ).format(
                files=summary.total_files,
                size=_format_bytes(summary.total_bytes),
                incomplete=len(summary.incomplete_area_ids),
            )
        )

    @Slot()
    def _on_data_selection_changed(self) -> None:
        area_id = self._selected_data_area_id()
        supports_cleanup = self._selected_area_supports_cleanup()
        if area_id != self._policy_controls_area_id:
            self._load_policy_controls(area_id)
        if (
            self._pending_cleanup_plan is not None
            and self._pending_cleanup_plan.area_id != area_id
        ):
            self._pending_cleanup_plan = None
        self.cleanup_preview_button.setEnabled(
            supports_cleanup and "cleanup_preview" not in self._jobs
        )
        self.cleanup_save_policy_button.setEnabled(supports_cleanup)
        self.cleanup_reset_policy_button.setEnabled(
            self._data_service.policy_for_area(area_id) is not None
        )
        self.cleanup_execute_button.setEnabled(
            self._pending_cleanup_plan is not None
            and self._pending_cleanup_plan.area_id == area_id
            and "cleanup_execute" not in self._jobs
        )
        if not area_id:
            self.cleanup_status.setText(
                self.tr("Выберите область с поддержкой ручной очистки")
            )
        elif not supports_cleanup:
            self.cleanup_status.setText(
                self.tr("Для этой области доступна только безопасная инвентаризация")
            )
        elif self._pending_cleanup_plan is None:
            self.cleanup_status.setText(
                self.tr("Задайте ограничения и сначала сформируйте план")
            )

    @Slot()
    def preview_selected_cleanup(self) -> None:
        if "cleanup_preview" in self._jobs:
            return
        area_id = self._selected_data_area_id()
        descriptor = self._data_service.registry.descriptor(area_id)
        if descriptor is None:
            return
        max_age_days = (
            self.cleanup_age_days.value()
            if self.cleanup_age_checkbox.isChecked()
            else None
        )
        max_items = (
            self.cleanup_max_items.value()
            if self.cleanup_count_checkbox.isChecked()
            else None
        )
        if max_age_days is None and max_items is None:
            self.cleanup_status.setText(self.tr("Включите хотя бы одно ограничение"))
            return
        existing = self._data_service.policy_for_area(area_id)
        policy = self._policy_from_controls(
            area_id,
            revision=existing.revision if existing is not None else 1,
        )
        self._pending_cleanup_plan = None
        self.cleanup_execute_button.setEnabled(False)
        self.cleanup_preview_button.setEnabled(False)
        self.cleanup_status.setText(self.tr("Формирование плана…"))
        self._start_job(
            "cleanup_preview",
            lambda: self._data_service.preview_cleanup(area_id, policy),
            self._apply_cleanup_plan,
            self.cleanup_status,
            self.cleanup_preview_button,
        )

    @Slot()
    def save_selected_policy(self) -> None:
        area_id = self._selected_data_area_id()
        if not area_id or not self._selected_area_supports_cleanup():
            return
        if (
            not self.cleanup_age_checkbox.isChecked()
            and not self.cleanup_count_checkbox.isChecked()
        ):
            self.policy_status.setText(self.tr("Включите хотя бы одно ограничение"))
            return
        existing = self._data_service.policy_for_area(area_id)
        policy = self._policy_from_controls(
            area_id,
            revision=(existing.revision + 1 if existing is not None else 1),
        )
        try:
            saved = self._data_service.save_policy(policy)
        except Exception as exc:
            self.policy_status.setText(
                self.tr("Правило не сохранено: {}").format(type(exc).__name__)
            )
            return
        self.cleanup_reset_policy_button.setEnabled(True)
        self.policy_status.setText(
            self.tr("Сохранено ручное правило, ревизия {}").format(saved.revision)
        )

    @Slot()
    def reset_selected_policy(self) -> None:
        area_id = self._selected_data_area_id()
        if not area_id:
            return
        try:
            removed = self._data_service.remove_policy(area_id)
        except Exception as exc:
            self.policy_status.setText(
                self.tr("Правило не сброшено: {}").format(type(exc).__name__)
            )
            return
        if removed:
            self._policy_controls_area_id = ""
            self._load_policy_controls(area_id)
            self.policy_status.setText(self.tr("Пользовательское правило сброшено"))
        self.cleanup_reset_policy_button.setEnabled(False)

    @Slot(object)
    def _apply_cleanup_plan(self, plan) -> None:
        if self._closing:
            return
        if plan.area_id != self._selected_data_area_id():
            self._pending_cleanup_plan = None
            return
        self._pending_cleanup_plan = plan
        text = self.tr(
            "План: удалить {count} объектов ({size}); "
            "защищено: {protected}; действует до {expires}"
        ).format(
            count=plan.candidate_count,
            size=_format_bytes(plan.candidate_bytes),
            protected=plan.protected_count,
            expires=plan.expires_at,
        )
        # What will no longer be possible to return, newest first.
        for item in plan.items[:_SHOWN_ITEMS]:
            created = QDateTime.fromString(item.created_at, Qt.DateFormat.ISODateWithMs).toLocalTime()
            text += (
                f"\n{QLocale().toString(created, QLocale.FormatType.ShortFormat)} · "
                f"{_format_bytes(item.byte_count)} · {item.title}"
            )
        if len(plan.items) > _SHOWN_ITEMS:
            text += "\n" + self.tr("и ещё {count}").format(count=len(plan.items) - _SHOWN_ITEMS)
        self.cleanup_status.setText(text)
        self.cleanup_execute_button.setEnabled(plan.candidate_count > 0)

    @Slot()
    def execute_pending_cleanup(self) -> None:
        plan = self._pending_cleanup_plan
        if plan is None or "cleanup_execute" in self._jobs:
            return
        answer = QMessageBox.question(
            self,
            self.tr("Подтверждение очистки"),
            self.tr("Удалить {count} объектов ({size})? Действие необратимо.").format(
                count=plan.candidate_count,
                size=_format_bytes(plan.candidate_bytes),
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.cleanup_preview_button.setEnabled(False)
        self.cleanup_execute_button.setEnabled(False)
        self.cleanup_status.setText(self.tr("Очистка…"))
        self._start_job(
            "cleanup_execute",
            lambda: self._data_service.execute_cleanup(plan),
            self._apply_cleanup_receipt,
            self.cleanup_status,
            self.cleanup_execute_button,
        )

    @Slot(object)
    def _apply_cleanup_receipt(self, receipt) -> None:
        if self._closing:
            return
        self._pending_cleanup_plan = None
        self.cleanup_execute_button.setEnabled(False)
        details = self.tr(
            "Удалено: {count} ({size}); в карантине: {quarantined}; "
            "пропущено: {skipped}; ошибок: {failed}"
        ).format(
            count=receipt.removed_count,
            size=_format_bytes(receipt.removed_bytes),
            quarantined=receipt.quarantined_count,
            skipped=receipt.skipped_count,
            failed=receipt.failed_count,
        )
        if receipt.reason_codes:
            details += self.tr("; причины: {}").format(", ".join(receipt.reason_codes))
        self.cleanup_status.setText(details)
        if "data" not in self._jobs:
            self.refresh_data()

    def _selected_data_area_id(self) -> str:
        selected_rows = self.data_table.selectionModel().selectedRows()
        if not selected_rows:
            return ""
        item = self.data_table.item(selected_rows[0].row(), 0)
        if item is None:
            return ""
        return str(item.data(Qt.ItemDataRole.UserRole) or "").strip()

    def _selected_area_supports_cleanup(self) -> bool:
        descriptor = self._data_service.registry.descriptor(
            self._selected_data_area_id()
        )
        return bool(
            descriptor is not None
            and descriptor.cleanup_capability
            in {
                CleanupCapability.PREVIEW,
                CleanupCapability.MANUAL_CLEANUP,
                CleanupCapability.SCHEDULED_CLEANUP,
            }
        )

    def _policy_from_controls(
        self,
        area_id: str,
        *,
        revision: int,
    ) -> RetentionPolicy:
        return RetentionPolicy(
            policy_id=f"center.manual.{area_id}",
            area_id=area_id,
            revision=revision,
            action=CleanupAction.DELETE,
            max_age_days=(
                self.cleanup_age_days.value()
                if self.cleanup_age_checkbox.isChecked()
                else None
            ),
            max_items=(
                self.cleanup_max_items.value()
                if self.cleanup_count_checkbox.isChecked()
                else None
            ),
            minimum_retained_items=1,
            grace_period_hours=24,
        )

    def _load_policy_controls(self, area_id: str) -> None:
        self._policy_controls_area_id = area_id
        policy = self._data_service.policy_for_area(area_id)
        descriptor = self._data_service.registry.descriptor(area_id)
        self.cleanup_age_days.setMinimum(descriptor.minimum_age_days if descriptor is not None else 1)
        if policy is None:
            self.cleanup_age_checkbox.setChecked(True)
            self.cleanup_age_days.setValue(descriptor.cleanup_age_days if descriptor is not None else 90)
            self.cleanup_count_checkbox.setChecked(False)
            self.cleanup_max_items.setValue(1000)
            warnings = ", ".join(self._data_service.policy_warnings)
            self.policy_status.setText(
                (
                    self.tr("Сохранённого правила нет")
                    if not warnings
                    else self.tr("Сохранённого правила нет; предупреждения: {}").format(
                        warnings
                    )
                )
            )
            return
        self.cleanup_age_checkbox.setChecked(policy.max_age_days is not None)
        if policy.max_age_days is not None:
            self.cleanup_age_days.setValue(policy.max_age_days)
        self.cleanup_count_checkbox.setChecked(policy.max_items is not None)
        if policy.max_items is not None:
            self.cleanup_max_items.setValue(max(1, policy.max_items))
        self.policy_status.setText(
            self.tr("Сохранено правило, ревизия {}").format(policy.revision)
        )

    def closeEvent(self, event) -> None:
        self._closing = True
        super().closeEvent(event)

    def showEvent(self, event) -> None:
        self._closing = False
        super().showEvent(event)


def _set_row(table: QTableWidget, row: int, values) -> None:
    for column, value in enumerate(values):
        table.setItem(row, column, QTableWidgetItem(str(value)))


def _capability_reason_text(snapshot) -> str:
    if snapshot is None:
        return ""
    codes = [item.code for item in snapshot.blockers]
    codes.extend(snapshot.warnings)
    if snapshot.incomplete:
        codes.append("capability_snapshot_incomplete")
    if not snapshot.is_fresh():
        codes.append("capability_snapshot_stale")
    return ", ".join(codes)


def _format_bytes(value: int) -> str:
    amount = float(max(0, int(value)))
    units = ("B", "KiB", "MiB", "GiB", "TiB")
    for unit in units:
        if amount < 1024.0 or unit == units[-1]:
            return f"{amount:.0f} {unit}" if unit == "B" else f"{amount:.1f} {unit}"
        amount /= 1024.0
    return f"{amount:.1f} TiB"
