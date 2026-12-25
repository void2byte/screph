"""First vertical UI for the universal «Sequences» workspace."""

from __future__ import annotations

from ui_common.icons import set_icon_text

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from threading import Event

from PySide6.QtCore import (
    QCoreApplication,
    QEvent,
    QRunnable,
    QThreadPool,
    QTimer,
    Qt,
    QT_TRANSLATE_NOOP,
    Signal,
    Slot,
)
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from screen_selector.cv.tracking import TRACKING_WORKSPACE_CONTRIBUTION
from ui_common.scroll_area import install_scroll_area_content_guard
from ui_common.worker_result import WorkerResult

from ..adapters.capture_source import CaptureSequenceContextAdapter
from ..adapters.canvas import SequenceCanvasPresentationAdapter
from ..adapters.cv_panel_authoring import SequenceCVAuthoringAdapter
from ..adapters.execution import SequenceExecutionAdapter
from ..adapters.timeline import SequenceTimelineAdapter
from ..application.view_model import SequenceWorkspaceViewModel
from ..contracts import (
    SequenceAuthoringRequest,
    SequenceAuthoringStateSnapshot,
    SequenceContext,
    SequenceExperimentReadPresentation,
    SequenceMethodCardSnapshot,
    SequenceOutputPresentation,
    SequenceOutputViewKind,
    SequencePose3DSample,
    SequencePresentationStatus,
    SequenceQualificationMetricObservation,
    SequenceSampleComparison,
    SequenceScope,
    SequenceTransform2DSample,
    SequenceWorkspaceSnapshot,
)
from .experiment_read_worker import (
    ExperimentReadCancellation, ExperimentReadCompletion,
    ExperimentReadWorker,
)
from .inline_settings_panel import SequenceInlineSettingsPanel
from .plot_view import SequencePlotView
from .readiness_checklist import (
    ReadinessItem,
    ReadinessLevel,
    SequenceReadinessChecklist,
)
from .trajectory_view import SequenceTrajectoryView

sequence_logger = logging.getLogger("screen_selector.cv.sequence_runtime")


@dataclass(frozen=True, slots=True)
class SequenceWorkspaceActionState:
    """Owner-published commands; the embedding shell reads no widget fields."""

    can_configure: bool
    configure_reason: str
    can_run: bool
    run_reason: str
    running: bool
    can_cancel: bool
    status_message: str = ""
    configuration_source: str = ""


class _TranslatedTextMap(dict[str, str]):
    def get(self, key: str, default: str | None = None) -> str | None:
        source = super().get(key)
        if source is None:
            return default
        return QCoreApplication.translate("SequenceWorkspace", source)


_EXECUTION_ISSUE_TEXT = _TranslatedTextMap({
    "sequence_provider_unavailable_in_program_mode": QT_TRANSLATE_NOOP(
        "SequenceWorkspace",
        "Выбранная операция недоступна в текущем каталоге. Параметры сохранены; "
        "вернитесь в совместимый режим или явно выберите другую операцию.",
    ),
    "sequence_method_required": QT_TRANSLATE_NOOP("SequenceWorkspace", "выберите профиль и операцию"),
    "sequence_authoring_binding_required": (QT_TRANSLATE_NOOP("SequenceWorkspace", "выберите операцию и подтвердите параметры")),
    "sequence_authored_recipe_unavailable": (QT_TRANSLATE_NOOP("SequenceWorkspace", "настройки операции ещё не подтверждены")),
    "sequence_authoring_context_stale": (
        QT_TRANSLATE_NOOP("SequenceWorkspace", "проект или таймлайн изменился — настройте операцию заново")
    ),
    "sequence_authoring_method_mismatch": (
        QT_TRANSLATE_NOOP("SequenceWorkspace", "выбрана другая операция — выберите её ещё раз")
    ),
    "sequence_capability_unavailable": (
        QT_TRANSLATE_NOOP("SequenceWorkspace", "выбранная операция недоступна в текущем окружении")
    ),
    "sequence_provider_unavailable": QT_TRANSLATE_NOOP("SequenceWorkspace", "обработчик операции недоступен"),
    "sequence_provider_params_invalid": (QT_TRANSLATE_NOOP("SequenceWorkspace", "параметры операции не прошли проверку")),
    "sequence_provider_param_validation_failed": (
        QT_TRANSLATE_NOOP("SequenceWorkspace", "проверка параметров операции завершилась ошибкой")
    ),
    "sequence_seed_bbox_required": (
        QT_TRANSLATE_NOOP("SequenceWorkspace", "для выбранного трекера нужна исходная рамка (bbox)")
    ),
    "sequence_provider_binding_changed": (QT_TRANSLATE_NOOP("SequenceWorkspace", "в настройках выбран другой обработчик")),
    "sequence_method_binding_changed": (QT_TRANSLATE_NOOP("SequenceWorkspace", "контракт выбранной операции изменился")),
    "sequence_scope_binding_changed": (
        QT_TRANSLATE_NOOP("SequenceWorkspace", "режим обработки изменился и больше не соответствует диапазону")
    ),
    "sequence_pre_post_roll_contract_unavailable": (
        QT_TRANSLATE_NOOP("SequenceWorkspace", "предварительные и последующие кадры пока не поддерживаются "
        "для запуска из «Последовательностей»")
    ),
    "sequence_selection_context_stale": (
        QT_TRANSLATE_NOOP("SequenceWorkspace", "область интереса, рамка или маски относятся к другому кадру")
    ),
    "sequence_frame_pair_requires_two_frames": (QT_TRANSLATE_NOOP("SequenceWorkspace", "для операции нужны два доступных кадра")),
    "sequence_default_execution_unsupported": (
        QT_TRANSLATE_NOOP("SequenceWorkspace", "для выбранной операции требуется предварительная настройка")
    ),
    "sequence_camera_calibration_required": (
        QT_TRANSLATE_NOOP("SequenceWorkspace", "для одометрии требуется точная калибровка камеры")
    ),
    "sequence_named_artifact_authoring_required": (
        QT_TRANSLATE_NOOP("SequenceWorkspace", "выбранный артефакт нужно подтвердить в настройках операции")
    ),
    "sequence_authored_recipe_requires_refresh": (
        QT_TRANSLATE_NOOP("SequenceWorkspace", "сохранённые настройки устарели — выберите операцию и подтвердите заново")
    ),
    "sequence_authored_recipe_available": (
        QT_TRANSLATE_NOOP("SequenceWorkspace", "для операции уже подготовлены подтверждённые настройки")
    ),
    "sequence_source_unavailable": QT_TRANSLATE_NOOP("SequenceWorkspace", "источник кадров недоступен"),
    "sequence_active_input_unavailable": (QT_TRANSLATE_NOOP("SequenceWorkspace", "не удалось построить входную пару или окно")),
    "sequence_active_input_context_mismatch": (
        QT_TRANSLATE_NOOP("SequenceWorkspace", "входная пара или окно принадлежит другому контексту")
    ),
    "sequence_active_input_incomplete": (QT_TRANSLATE_NOOP("SequenceWorkspace", "входная пара или окно неполны")),
    "sequence_pair_reference_outside_scope": (
        QT_TRANSLATE_NOOP("SequenceWorkspace", "для пары кадров нужен предыдущий кадр внутри диапазона, "
        "а опорный кадр стоит на первом кадре диапазона")
    ),
    "sequence_pair_target_outside_scope": (
        QT_TRANSLATE_NOOP("SequenceWorkspace", "для пары кадров нужен следующий кадр внутри диапазона, "
        "а опорный кадр стоит на последнем кадре диапазона")
    ),
    "sequence_context_stale": (
        QT_TRANSLATE_NOOP("SequenceWorkspace", "проект или таймлайн изменился — выбор нужно обновить")
    ),
    "sequence_context_unavailable": QT_TRANSLATE_NOOP("SequenceWorkspace", "контекст таймлайна недоступен"),
    "sequence_profile_required": QT_TRANSLATE_NOOP("SequenceWorkspace", "выберите профиль операций"),
    "sequence_live_execution_contract_unavailable": (
        QT_TRANSLATE_NOOP("SequenceWorkspace", "обработка живого источника из «Последовательностей» не поддерживается")
    ),
})

_PRESENTATION_STATUS_TEXT = _TranslatedTextMap({
    "idle": QT_TRANSLATE_NOOP("SequenceWorkspace", "ожидание"),
    "loading": QT_TRANSLATE_NOOP("SequenceWorkspace", "загрузка"),
    "cancelled": QT_TRANSLATE_NOOP("SequenceWorkspace", "чтение отменено"),
    "ready": QT_TRANSLATE_NOOP("SequenceWorkspace", "готово"),
    "empty": QT_TRANSLATE_NOOP("SequenceWorkspace", "нет данных"),
    "partial": QT_TRANSLATE_NOOP("SequenceWorkspace", "частичный результат"),
    "stale": QT_TRANSLATE_NOOP("SequenceWorkspace", "результат устарел"),
    "unavailable": QT_TRANSLATE_NOOP("SequenceWorkspace", "представление недоступно"),
    "failed": QT_TRANSLATE_NOOP("SequenceWorkspace", "ошибка представления"),
})

_OUTPUT_VIEW_TEXT = _TranslatedTextMap({
    "table": QT_TRANSLATE_NOOP("SequenceWorkspace", "таблица"),
    "plot": QT_TRANSLATE_NOOP("SequenceWorkspace", "график"),
    "trajectory": QT_TRANSLATE_NOOP("SequenceWorkspace", "траектория"),
})

_REVIEW_STATUS_TEXT = _TranslatedTextMap({
    "unavailable": QT_TRANSLATE_NOOP("SequenceWorkspace", "недоступно"),
    "pending": QT_TRANSLATE_NOOP("SequenceWorkspace", "ожидает решения"),
    "accepted": QT_TRANSLATE_NOOP("SequenceWorkspace", "принят"),
    "rejected": QT_TRANSLATE_NOOP("SequenceWorkspace", "отклонён"),
    "deferred": QT_TRANSLATE_NOOP("SequenceWorkspace", "отложен"),
})

_SELECTION_KIND_TEXT = _TranslatedTextMap({
    "frame": QT_TRANSLATE_NOOP("SequenceWorkspace", "кадр"),
    "pair": QT_TRANSLATE_NOOP("SequenceWorkspace", "пара"),
    "window": QT_TRANSLATE_NOOP("SequenceWorkspace", "окно"),
    "sample": QT_TRANSLATE_NOOP("SequenceWorkspace", "выборка"),
    "entity": QT_TRANSLATE_NOOP("SequenceWorkspace", "объект"),
    "observation": QT_TRANSLATE_NOOP("SequenceWorkspace", "наблюдение"),
    "issue": QT_TRANSLATE_NOOP("SequenceWorkspace", "проблема"),
    "output": QT_TRANSLATE_NOOP("SequenceWorkspace", "результат"),
})


def _localized_input_summary(summary: str) -> str:
    normalized = str(summary or "")
    for source, target in (
        ("pair ", QT_TRANSLATE_NOOP("SequenceWorkspace", "пара ")),
        ("window ", QT_TRANSLATE_NOOP("SequenceWorkspace", "окно ")),
        ("sample ", QT_TRANSLATE_NOOP("SequenceWorkspace", "выборка ")),
    ):
        if normalized.startswith(source):
            return QCoreApplication.translate("SequenceWorkspace", target) + normalized[len(source) :]
    return normalized


class _OneLineStatusLabel(QLabel):
    """Status line of constant height above the scrolled workspace.

    A wrapping label changed the height of the pinned run bar with every
    message and shifted everything below it, also under the pointer. Long
    text is elided on screen; ``text()``, the accessible description and the
    tooltip keep the full message.
    """

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._full_text = ""
        self._detail_tip = ""
        self.setWordWrap(False)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(0)
        self.setText(text)

    def setText(self, text: str) -> None:  # noqa: N802 - Qt API
        self._full_text = str(text or "")
        self.setAccessibleDescription(self._full_text)
        self._apply_elision()

    def text(self) -> str:
        return self._full_text

    def setToolTip(self, text: str) -> None:  # noqa: N802 - Qt API
        self._detail_tip = str(text or "")
        self._apply_elision()

    def toolTip(self) -> str:  # noqa: N802 - Qt API
        return QLabel.toolTip(self)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._apply_elision()

    def _apply_elision(self) -> None:
        width = self.contentsRect().width()
        shown = (self.fontMetrics().elidedText(self._full_text, Qt.TextElideMode.ElideRight, width)
                 if width > 0 else self._full_text)
        QLabel.setText(self, shown)
        tip = self._full_text if shown != self._full_text else ""
        if self._detail_tip:
            tip = (tip + chr(10) if tip else "") + self._detail_tip
        QLabel.setToolTip(self, tip)


# Upper bound for the whole-timeline scope; the Capture context adapter
# clamps it to the source's current last frame on every read.
_WHOLE_SOURCE_END = 2**62


def _execution_issue_text(issue_codes: tuple[str, ...]) -> str:
    messages = []
    for code in issue_codes:
        normalized = str(code or "").strip()
        if not normalized:
            continue
        messages.append(_EXECUTION_ISSUE_TEXT.get(normalized, normalized))
    return "; ".join(dict.fromkeys(messages))


def _method_unavailable_reason(method: SequenceMethodCardSnapshot) -> str:
    code = "sequence_provider_unavailable_in_program_mode"
    if code in method.capability_issue_codes:
        return _execution_issue_text((code,))
    return method.unavailable_reason


@dataclass(frozen=True, slots=True)
class _SequencePresentationWorkResult:
    generation: int
    context_digest: str
    run_id: str
    viewport: tuple[int, int] | None = None
    presentation: object | None = None
    sample_comparison: object | None = None
    error: str = ""


class _SequencePresentationRunnable(QRunnable):
    def __init__(
        self,
        *,
        generation: int,
        context,
        run_id: str,
        context_digest: str,
        viewport: tuple[int, int] | None,
        selection,
        sample_comparison_request,
        loader,
        sample_comparison_loader,
        deliver,
    ) -> None:
        super().__init__()
        self._generation = generation
        self._context = context
        self._run_id = run_id
        self._context_digest = context_digest
        self._viewport = viewport
        self._selection = selection
        self._sample_comparison_request = sample_comparison_request
        self._loader = loader
        self._sample_comparison_loader = sample_comparison_loader
        # Survives deletion of the workspace, whose slot Qt then disconnects.
        self._result = WorkerResult(deliver)

    def run(self) -> None:
        try:
            if self._viewport is None:
                presentation = self._loader(
                    self._context,
                    self._run_id,
                    selection=self._selection,
                )
            else:
                presentation = self._loader(
                    self._context,
                    self._run_id,
                    viewport=self._viewport,
                    selection=self._selection,
                )
            sample_comparison = None
            if self._sample_comparison_request is not None:
                (
                    baseline_ref,
                    run_comparison,
                    selection,
                ) = self._sample_comparison_request
                sample_comparison = self._sample_comparison_loader(
                    self._context,
                    self._run_id,
                    presentation,
                    baseline_ref=baseline_ref,
                    run_comparison=run_comparison,
                    selection=selection,
                )
            result = _SequencePresentationWorkResult(
                generation=self._generation,
                context_digest=self._context_digest,
                run_id=self._run_id,
                viewport=self._viewport,
                presentation=presentation,
                sample_comparison=sample_comparison,
            )
        except Exception as exc:
            result = _SequencePresentationWorkResult(
                generation=self._generation,
                context_digest=self._context_digest,
                run_id=self._run_id,
                viewport=self._viewport,
                error=str(exc),
            )
        self._result.deliver(result)


class SequenceWorkspace(QWidget):
    """Typed run workspace using existing CV, review, and Selector owners."""

    authoring_requested = Signal(object)
    context_changed = Signal(object)
    snapshot_changed = Signal(object)
    action_state_changed = Signal()
    playhead_requested = Signal(int)

    def __init__(
        self,
        *,
        context_adapter: CaptureSequenceContextAdapter,
        view_model: SequenceWorkspaceViewModel,
        authoring_adapter: SequenceCVAuthoringAdapter,
        execution_adapter: SequenceExecutionAdapter | None = None,
        canvas_presentation_adapter: SequenceCanvasPresentationAdapter | None = None,
        tracking_review_adapter=None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("sequence_workspace")
        self._context_adapter = context_adapter
        self._view_model = view_model
        self._authoring_adapter = authoring_adapter
        self._execution_adapter = execution_adapter
        self._canvas_presentation_adapter = canvas_presentation_adapter
        self._tracking_review_adapter = tracking_review_adapter
        self._tracking_review_selection: tuple[str, ...] = ()
        self._tracking_review_run_id = ""
        self._tracking_review_context_digest = ""
        self._tracking_batch_plan = None
        self._tracking_batch_report = ""
        self._canvas_presentation_enabled = True
        self._timeline_adapter: SequenceTimelineAdapter | None = None
        self._snapshot: SequenceWorkspaceSnapshot | None = None
        self._scope_override: SequenceScope | None = None
        # True while no Timeline interval is committed: the scope is the whole
        # source and grows with frames appended later (see _requested_scope).
        self._scope_follows_source = True
        self._rendering = False
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(150)
        self._refresh_timer.timeout.connect(self.refresh_from_host)
        self._timeline_height_sync_timer = QTimer(self)
        self._timeline_height_sync_timer.setSingleShot(True)
        self._timeline_height_sync_timer.timeout.connect(
            self._sync_timeline_content_height
        )
        self._execution_poll_timer = QTimer(self)
        self._execution_poll_timer.setInterval(200)
        self._execution_poll_timer.timeout.connect(self._poll_execution_lifecycle)
        self._presentation_generation = 0
        self._presentation_inflight = False
        self._presentation_pending = None
        self._pending_inline_provider_id = ""
        self._pending_inline_context_digest = ""
        self._active_execution_run_id = ""
        self._pending_result_reveal_run_id = ""
        self._inventory_loading_sections: set[str] = set()
        # Run the user asked to cancel, and the outcome sentence of each
        # finished run, shown when its result is revealed.
        self._cancel_requested_run_id = ""
        self._execution_outcomes: dict[str, str] = {}
        self._closing = False
        self._replay_program_action = None
        self._experiment_read_active = None
        self._experiment_read_pending = None
        self._experiment_read_request_id = ""
        self._experiment_read_cancellation = ExperimentReadCancellation()
        self.destroyed.connect(self._experiment_read_cancellation.cancel)
        self._build_ui()

    def eventFilter(self, watched, event) -> bool:
        if watched is getattr(self, "timeline_presentation_host", None) and (
            event.type()
            in {
                QEvent.Type.ChildAdded,
                QEvent.Type.ChildRemoved,
                QEvent.Type.LayoutRequest,
            }
        ):
            self._timeline_height_sync_timer.start(0)
        return super().eventFilter(watched, event)

    def retranslate_ui(self) -> None:
        """Refresh persistent Sequence controls after a runtime language change."""

        self.method_title.setText(self.tr("② Профиль задачи и операция"))
        self.profile_title.setText(self.tr("Профиль задачи"))
        self.method_list_title.setText(self.tr("Операции"))
        self.profile_box.setToolTip(
            self.tr("Выбрать профиль задачи и показать совместимые операции.")
        )
        self.method_list.setToolTip(
            self.tr("Выберите операцию. Её параметры появятся ниже.")
        )
        self.input_previous_button.setToolTip(
            self.tr("Предыдущая пара/окно/выборка")
        )
        self.input_previous_button.setAccessibleName(self.input_previous_button.toolTip())
        self.input_next_button.setToolTip(self.tr("Следующая пара/окно/выборка"))
        self.input_next_button.setAccessibleName(self.input_next_button.toolTip())
        set_icon_text(self.run_button, self.tr("▶  Запустить операцию"), glyph='play')
        self.run_button.setToolTip(
            self.tr("Запустить выбранную операцию для зафиксированного диапазона.")
        )
        self.cancel_run_button.setText(self.tr("Отменить"))
        self.cancel_run_button.setToolTip(
            self.tr("Отменить обработку, запущенную из «Последовательностей».")
        )
        self.canvas_dual_view_check.setText(self.tr("Два кадра на канвасе"))
        self.timeline_title.setText(self.tr("① Таймлайн и диапазон обработки"))
        self.refresh_button.setText(self.tr("Обновить"))
        self.timeline_hint.setText(
            self.tr(
                "Выделите интервал мышью на таймлайне. Он станет диапазоном "
                "обработки; запуск — кнопкой «Запустить операцию» вверху панели."
            )
        )
        self.results_title.setText(self.tr("⑤ Результаты"))
        self.run_header.setText(self.tr("Запуски текущего таймлайна"))
        self.run_table.setHorizontalHeaderLabels(
            (
                self.tr("Запуск"),
                self.tr("Обработчик"),
                self.tr("Состояние"),
                self.tr("Покрытие"),
                self.tr("Проблемы"),
            )
        )
        self.open_runtime_button.setText(
            self.tr("Открыть в окне «Запуск и проверка»")
        )
        self.open_replay_program_button.setText(self.tr("Открыть программу в Screph Code"))
        self.open_replay_program_button.setAccessibleName(self.open_replay_program_button.text())
        self.open_replay_program_button.setToolTip(
            self.tr("Открыть рабочую копию подготовленной программы и её данных для просмотра."))
        for index, translated in enumerate(
            (
                self.tr("Источник"),
                self.tr("Результат"),
                self.tr("Инвентарь"),
                self.tr("Сравнение"),
            )
        ):
            self.presentation_tabs.setTabText(index, translated)
        self.presentation_tabs.setTabText(
            self._tracking_tab_index,
            self.tr("Трекинг"),
        )
        self.inline_settings.retranslate_ui()
        self.readiness_checklist.retranslate_ui()
        self.typed_output_plot.retranslate_ui()
        self.compare_sample_plot.retranslate_ui()
        self._retranslate_experiment_read()
        if self._snapshot is not None:
            self._render(self._snapshot)

    def _sync_timeline_content_height(self) -> None:
        """Keep mounted timeline tall enough for its own vertical layout."""

        host = getattr(self, "timeline_presentation_host", None)
        layout = host.layout() if host is not None else None
        if layout is None:
            return
        layout.activate()
        required_height = max(120, layout.sizeHint().height())
        if host.minimumHeight() != required_height:
            host.setMinimumHeight(required_height)

    @property
    def snapshot(self) -> SequenceWorkspaceSnapshot | None:
        return self._snapshot

    def submit_execution(self, request):
        """Submit through the shared execution port; no local executor exists."""

        if self._execution_adapter is None:
            raise RuntimeError("Sequence execution command port is not connected.")
        return self._execution_adapter.submit(request)

    def command_snapshot(self) -> SequenceWorkspaceSnapshot:
        """Read current owners synchronously for revision-checked commands."""
        if self._closing:
            raise RuntimeError("sequence_workspace_closing")
        context = self._context_adapter.read_context(self._requested_scope())
        self._scope_override = context.scope
        self._snapshot = self._view_model.refresh(context)
        self._render(self._snapshot)
        return self._snapshot

    def _range_phrase(self, context) -> str:
        """Where the range comes from and its frames, numbered from 1 as on the timeline."""
        scope = getattr(context, "scope", None)
        if scope is None:
            return ""
        origin = (self.tr("весь таймлайн") if self._scope_follows_source
                  else self.tr("интервал таймлайна"))
        return self.tr("{origin}, кадры {start}–{end}").format(
            origin=origin, start=scope.start_frame + 1, end=scope.end_frame + 1)

    def _run_progress(self) -> tuple[int, int] | None:
        adapter = self._execution_adapter
        try:
            progress = adapter.progress if adapter is not None else None
        except Exception:
            return None
        if progress is None or progress[1] <= 0:
            return None
        return min(progress[0], progress[1]), progress[1]

    @staticmethod
    def _pair_anchor_fix(active) -> int | None:
        """The nearest anchor whose frame pair lies inside the range, if that is the issue."""
        codes = set(getattr(active, "issue_codes", ()) or ())
        if "sequence_pair_reference_outside_scope" in codes:
            target = getattr(active, "next_anchor_frame", None)
        elif "sequence_pair_target_outside_scope" in codes:
            target = getattr(active, "previous_anchor_frame", None)
        else:
            return None
        return None if target is None else int(target)

    def _run_outcome_text(self, row, *, cancel_requested: bool) -> str:
        """One sentence on how a finished run ended, for the status line."""
        visited, requested = int(row.visited_count), int(row.requested_count)
        if row.status == "completed":
            text = self.tr("Обработка завершена: {0} из {1} кадров.").format(visited, requested)
            if cancel_requested:
                text = self.tr("Отмена не успела: обработка уже завершилась.") + " " + text
            return text
        if row.status == "cancelled" or (cancel_requested and row.status == "partial"):
            # The temporal owner records a run stopped by cancellation as partial.
            return self.tr("Обработка остановлена по запросу: обработано {0} из {1} кадров; "
                           "показано то, что успело сохраниться.").format(visited, requested)
        if row.status == "partial":
            return self.tr("Обработка завершена частично: {0} из {1} кадров, замечаний: {2}.").format(
                visited, requested, int(row.issue_count))
        if row.status == "failed":
            return self.tr("Обработка завершилась ошибкой после {0} из {1} кадров; "
                           "подробности — в карточке запуска.").format(visited, requested)
        return self.tr("Обработка закончилась со статусом «{0}».").format(row.status)

    def _requested_scope(self) -> SequenceScope | None:
        """The scope to read: the committed interval, or the whole source.

        The whole timeline is an intent, not the frame numbers that existed
        when it was chosen: frames appended later join it. Only its anchor
        (the playhead within the range) is remembered.
        """
        scope = self._scope_override
        if scope is None or not self._scope_follows_source:
            return scope
        return SequenceScope(0, _WHOLE_SOURCE_END, scope.anchor_frame)

    @property
    def scope_follows_source(self) -> bool:
        """Whether the range is the whole timeline rather than a committed interval."""
        return self._scope_follows_source

    def select_method(self, provider_id: str) -> SequenceWorkspaceSnapshot:
        """Bind the same typed authoring port used by the method list."""
        self.command_snapshot()
        self.inline_settings.release()
        self._snapshot = self._view_model.select_profile("sequences.general")
        self._snapshot = self._view_model.select_provider(provider_id)
        method = self._view_model.selected_method
        request = self._authoring_adapter.open_in_cv(
            self._snapshot.context, method, self._snapshot.active_input)
        self.authoring_requested.emit(request)
        self._snapshot = self._view_model.snapshot()
        self._render(self._snapshot)
        return self._snapshot

    @property
    def authoring_host(self):
        return self._authoring_adapter.authoring_host

    def method_catalog(self):
        return self._view_model.method_catalog()

    def prepare_execution(self):
        """Freeze one exact authoring/default recipe for both UI and Agent."""
        snapshot = self.command_snapshot()
        if self._execution_adapter is None:
            raise RuntimeError("sequence_execution_port_unavailable")
        method = self._view_model.selected_method
        if method is None:
            raise RuntimeError("sequence_method_required")
        ready, _issues = self._authoring_adapter.execution_readiness(snapshot.context, method)
        if ready:
            return self._authoring_adapter.prepare_execution_request(
                self._execution_adapter, context=snapshot.context, method=method)
        if self._authoring_adapter.current_authoring_state is not None:
            raise RuntimeError("sequence_authored_recipe_not_ready: " + ", ".join(_issues))
        return self._authoring_adapter.prepare_default_execution_request(
            self._execution_adapter, context=snapshot.context, method=method,
            active_input=snapshot.active_input)

    def start_prepared_execution(self, request):
        """Publish the owner's accepted run ID and use the existing UI poller."""
        run_id = self.submit_execution(request)
        if not run_id:
            raise RuntimeError("sequence_execution_receipt_missing")
        self._active_execution_run_id = str(run_id)
        self._pending_result_reveal_run_id = str(run_id)
        self._execution_poll_timer.start()
        method = self._view_model.selected_method
        self.status_label.setText(
            self.tr("Обработка запущена: {method} · {range}.").format(
                method=method.display_name if method is not None else self.tr("операция"),
                range=self._range_phrase(self._snapshot.context) if self._snapshot is not None else "",
            )
        )
        self.status_label.setToolTip(self.tr("Запуск {0}").format(run_id))
        self._render_execution_controls(self._snapshot)
        return run_id

    def navigate_frame(self, frame_index: int):
        snapshot = self.command_snapshot()
        scope = snapshot.context.scope
        if scope is None or not scope.start_frame <= frame_index <= scope.end_frame:
            raise ValueError("sequence_frame_outside_scope")
        self._scope_override = SequenceScope(scope.start_frame, scope.end_frame, frame_index)
        self.playhead_requested.emit(frame_index)
        self.command_snapshot()
        self._snapshot = self._view_model.select_timeline_frame(frame_index)
        self._render(self._snapshot)
        self._schedule_presentation_load()
        return self._snapshot

    def read_observation_window(self, run_id: str, **bounds):
        return self._view_model.read_observation_window(run_id, **bounds)

    def validate_experiment_command(self, command: str, run_id: str = "") -> None:
        self._view_model.validate_experiment_command(command, run_id)

    @property
    def experiment_save_eligible(self) -> bool:
        return self._view_model.experiment_save_eligible

    def select_run(self, run_id: str) -> SequenceWorkspaceSnapshot:
        self._cancel_experiment_read_jobs()
        self.command_snapshot()
        self._snapshot = self._view_model.select_run(run_id)
        self._render(self._snapshot)
        self._schedule_presentation_load()
        return self._snapshot

    def pin_baseline(self) -> SequenceWorkspaceSnapshot:
        self.command_snapshot()
        return self.set_baseline_run(self._snapshot.selected_run_id)

    def set_baseline_run(self, run_id: str) -> SequenceWorkspaceSnapshot:
        self.command_snapshot()
        self._snapshot = self._view_model.set_baseline_run(run_id)
        self._render(self._snapshot)
        self._schedule_presentation_load()
        return self._snapshot

    def clear_baseline(self) -> SequenceWorkspaceSnapshot:
        self.command_snapshot()
        self._snapshot = self._view_model.clear_baseline()
        self._render(self._snapshot)
        self._schedule_presentation_load()
        return self._snapshot

    def save_experiment(self) -> SequenceWorkspaceSnapshot:
        self.command_snapshot()
        self._snapshot = self._view_model.save_current_comparison_as_experiment()
        self._render(self._snapshot)
        return self._snapshot

    def present_replay_program_action(self, open_program, require_current) -> None:
        """Present a host-owned completed artifact; callbacks receive no paths.

        require_current must return True for this exact published action.
        Neither callback is invoked until an explicit button click.
        """
        if not callable(open_program) or not callable(require_current):
            raise TypeError("Replay presentation requires callable owner ports.")
        if self._closing:
            return
        self._replay_program_action = (open_program, require_current)
        self.open_replay_program_button.setEnabled(True)

    def clear_replay_program_action(self) -> None:
        self._replay_program_action = None
        self.open_replay_program_button.setEnabled(False)

    def _open_replay_program(self) -> None:
        action = self._replay_program_action
        if self._closing or action is None:
            return
        try:
            open_program, require_current = action
            if require_current() is not True or self._replay_program_action is not action or self._closing:
                raise RuntimeError(self.tr("Подготовленная программа больше не относится к текущему контексту."))
            open_program()
        except Exception as exc:
            if self._replay_program_action is action:
                self.clear_replay_program_action()
            sequence_logger.warning("Sequence replay program opening rejected: %s", str(exc).replace("\n", " ")[:512])
            self.status_label.setText(self.tr("Не удалось открыть подготовленную программу: {0}").format(exc))

    def cancel_owned_execution(self, run_id: str) -> bool:
        if str(run_id) != self._active_execution_run_id or self._execution_adapter is None:
            return False
        if not self._execution_adapter.can_cancel_active:
            return False
        self._execution_adapter.cancel()
        self._execution_poll_timer.start()
        return True

    def workbench_action_state(self) -> SequenceWorkspaceActionState:
        """Publish Sequence command readiness independently of shell layout."""

        snapshot = self._snapshot
        method = self._view_model.selected_method
        if snapshot is None:
            can_configure = False
            configure_reason = QCoreApplication.translate(
                "CVMessages",
                "Контекст последовательности ещё не загружен.",
            )
        elif method is None:
            can_configure = False
            configure_reason = QCoreApplication.translate("CVMessages", "Выберите операцию.")
        elif not snapshot.context.source_ready:
            can_configure = False
            configure_reason = QCoreApplication.translate(
                "CVMessages",
                "Источник кадров недоступен.",
            )
        elif not method.available:
            can_configure = False
            configure_reason = (
                _method_unavailable_reason(method) or QCoreApplication.translate(
                    "CVMessages",
                    "Выбранная операция недоступна.",
                )
            )
        elif snapshot.active_input is not None and not snapshot.active_input.complete:
            can_configure = False
            configure_reason = (
                _execution_issue_text(snapshot.active_input.issue_codes)
                or QCoreApplication.translate("CVMessages", "Входная пара или окно неполны.")
            )
        else:
            can_configure = True
            if method.default_execution_supported:
                configure_reason = (
                    QCoreApplication.translate(
                        "CVMessages",
                        "Необязательно: изменить параметры операции вместо значений по "
                        "умолчанию.",
                    )
                )
            elif (
                "sequence_camera_calibration_required"
                in method.default_execution_issue_codes
            ):
                configure_reason = (
                    QCoreApplication.translate(
                        "CVMessages",
                        "Задать обязательную калибровку камеры и параметры одометрии. "
                        "Область обработки для этой операции не требуется.",
                    )
                )
            else:
                configure_reason = (
                    QCoreApplication.translate(
                        "CVMessages",
                        "Открыть параметры выбранной операции для текущей входной пары или "
                        "окна.",
                    )
                )

        adapter = self._execution_adapter
        if adapter is None:
            return SequenceWorkspaceActionState(
                can_configure=can_configure,
                configure_reason=configure_reason,
                can_run=False,
                run_reason=(QCoreApplication.translate(
                    "CVMessages",
                    "Запуск недоступен: контроллер обработки не подключён.",
                )),
                running=False,
                can_cancel=False,
            )
        try:
            running = bool(adapter.is_running)
            can_cancel = bool(adapter.can_cancel_active)
            can_submit = bool(adapter.can_submit)
        except Exception as exc:
            return SequenceWorkspaceActionState(
                can_configure=can_configure,
                configure_reason=configure_reason,
                can_run=False,
                run_reason=(QCoreApplication.translate(
                    "CVMessages",
                    "Не удалось проверить состояние обработки: {exc}",
                ).format(exc=exc)),
                running=False,
                can_cancel=False,
            )

        if snapshot is None or method is None:
            ready = False
            issues = ("sequence_method_required",)
            configuration_source = ""
        else:
            try:
                ready, issues = self._authoring_adapter.execution_readiness(
                    snapshot.context,
                    method,
                )
                configuration_source = "authored" if ready else ""
                if not ready and not method.authoring_revision:
                    ready, issues = self._authoring_adapter.default_execution_readiness(
                        snapshot.context,
                        method,
                        snapshot.active_input,
                    )
                    if ready:
                        configuration_source = "defaults"
            except Exception as exc:
                ready = False
                issues = (str(exc),)
                configuration_source = ""
        can_run = bool(can_submit and ready and not running)
        if running:
            run_reason = QCoreApplication.translate(
                "CVMessages",
                "Обработка последовательности уже выполняется.",
            )
        elif ready:
            run_reason = (
                QCoreApplication.translate(
                    "CVMessages",
                    "Запустить выбранную операцию с параметрами по умолчанию для "
                    "зафиксированного диапазона.",
                )
                if configuration_source == "defaults"
                else (
                    QCoreApplication.translate(
                        "CVMessages",
                        "Запустить выбранную операцию с подтверждёнными настройками для "
                        "зафиксированного диапазона.",
                    )
                )
            )
        else:
            detail = _execution_issue_text(tuple(issues))
            run_reason = (
                QCoreApplication.translate(
                    "CVMessages",
                    "Запуск недоступен: {detail}.",
                ).format(detail=detail)
                if detail
                else QCoreApplication.translate("CVMessages", "Запуск обработки недоступен.")
            )
        return SequenceWorkspaceActionState(
            can_configure=can_configure,
            configure_reason=configure_reason,
            can_run=can_run,
            run_reason=run_reason,
            running=running,
            can_cancel=can_cancel,
            status_message=(
                QCoreApplication.translate(
                    "CVMessages",
                    "Обработка выполняется общим контроллером видеоанализа.",
                )
                if running
                else ""
            ),
            configuration_source=configuration_source,
        )

    def request_authoring(self) -> None:
        self._open_method_inline()

    def run_authored_method(self) -> None:
        self._run_authored_method()

    def cancel_execution(self) -> None:
        self._cancel_execution()

    def set_workbench_embedded(self, embedded: bool) -> None:
        """Suppress duplicated navigation/actions while portaled into shell."""

        embedded = bool(embedded)
        for button in (
            self.run_button,
            self.cancel_run_button,
        ):
            button.setVisible(not embedded)
        self.presentation_tabs.tabBar().setVisible(not embedded)

    def show_workbench_section(self, section: str) -> None:
        """Select a semantic owner section without exposing tab indexes."""

        normalized = str(section or "").strip().lower()
        page = self._workbench_section_pages.get(normalized)
        if page is None:
            raise ValueError(f"Unsupported Sequence Workbench section: {section!r}.")
        self.presentation_tabs.setCurrentWidget(page)

    def set_canvas_presentation_adapter(
        self,
        adapter: SequenceCanvasPresentationAdapter | None,
    ) -> None:
        """Attach the existing Canvas projection seam to this workspace."""

        if adapter is self._canvas_presentation_adapter:
            return
        previous = self._canvas_presentation_adapter
        self._canvas_presentation_adapter = adapter
        if previous is not None:
            previous.clear(
                reason="Sequence Canvas adapter replaced.",
                restore_layout=True,
            )
        self._sync_canvas_dual_view_control(self._snapshot)
        if adapter is not None and self._snapshot is not None:
            if self.canvas_dual_view_check.isChecked():
                adapter.set_dual_view_enabled(True, self._snapshot)
            adapter.apply_snapshot(self._snapshot)

    def set_canvas_presentation_enabled(self, enabled: bool) -> None:
        """Gate the shared temporal overlay by the active workspace preset."""

        self._canvas_presentation_enabled = bool(enabled)
        if self._canvas_presentation_adapter is None:
            return
        if self._canvas_presentation_enabled:
            if self._snapshot is not None:
                self._canvas_presentation_adapter.apply_snapshot(self._snapshot)
        else:
            self._canvas_presentation_adapter.clear(
                reason="Canvas workspace is active.",
                restore_layout=True,
            )

    def _canvas_dual_view_toggled(self, enabled: bool) -> None:
        if self._rendering:
            return
        adapter = self._canvas_presentation_adapter
        accepted = bool(
            adapter is not None
            and adapter.set_dual_view_enabled(enabled, self._snapshot)
        )
        if enabled and not accepted:
            reason = (
                adapter.dual_view_error
                if adapter is not None
                else QCoreApplication.translate("CVMessages", "Canvas не подключён.")
            )
            self.canvas_dual_view_check.blockSignals(True)
            self.canvas_dual_view_check.setChecked(False)
            self.canvas_dual_view_check.blockSignals(False)
            if adapter is not None:
                adapter.set_dual_view_enabled(False, self._snapshot)
            self.status_label.setText(
                self.tr('Не удалось включить два кадра на канвасе: {0}').format(reason)
            )

    def _sync_canvas_dual_view_control(
        self,
        snapshot: SequenceWorkspaceSnapshot | None,
    ) -> None:
        adapter = self._canvas_presentation_adapter
        scope = snapshot.context.scope if snapshot is not None else None
        available = bool(
            adapter is not None
            and adapter.supports_dual_view
            and scope is not None
            and scope.end_frame > scope.start_frame
        )
        self.canvas_dual_view_check.setEnabled(available)
        if not available and self.canvas_dual_view_check.isChecked():
            self.canvas_dual_view_check.blockSignals(True)
            self.canvas_dual_view_check.setChecked(False)
            self.canvas_dual_view_check.blockSignals(False)
            if adapter is not None:
                adapter.set_dual_view_enabled(False, snapshot)

    def set_timeline_adapter(
        self,
        adapter: SequenceTimelineAdapter | None,
        *,
        forward_navigation: bool = True,
    ) -> None:
        """Bind the workspace to the shared Timeline; no second widget is made."""

        if adapter is self._timeline_adapter:
            return
        if self._timeline_adapter is not None:
            previous = self._timeline_adapter
            self._timeline_adapter = None
            try:
                previous.navigation_requested.disconnect(self.playhead_requested.emit)
            except (RuntimeError, TypeError):
                pass
            try:
                previous.diagnostic_changed.disconnect(self._on_timeline_diagnostic)
            except (RuntimeError, TypeError):
                pass
            try:
                previous.viewport_changed.disconnect(self._on_timeline_viewport_changed)
            except (RuntimeError, TypeError):
                pass
            previous.cleanup()
        if adapter is None:
            return
        adapter.set_command_port(self)
        if forward_navigation:
            adapter.navigation_requested.connect(self.playhead_requested.emit)
        adapter.diagnostic_changed.connect(self._on_timeline_diagnostic)
        adapter.viewport_changed.connect(self._on_timeline_viewport_changed)
        try:
            adapter.bind()
            adapter.apply_snapshot(self._snapshot)
        except Exception:
            try:
                adapter.navigation_requested.disconnect(self.playhead_requested.emit)
            except (RuntimeError, TypeError):
                pass
            try:
                adapter.diagnostic_changed.disconnect(self._on_timeline_diagnostic)
            except (RuntimeError, TypeError):
                pass
            try:
                adapter.viewport_changed.disconnect(self._on_timeline_viewport_changed)
            except (RuntimeError, TypeError):
                pass
            adapter.cleanup()
            raise
        self._timeline_adapter = adapter

    def select_timeline_frame(
        self,
        frame_index: int,
    ) -> SequenceWorkspaceSnapshot:
        """Apply a typed selection command from a linked presentation."""

        self._snapshot = self._view_model.select_timeline_frame(int(frame_index))
        self._render(self._snapshot)
        return self._snapshot

    def select_observation(
        self,
        observation_ref: str,
    ) -> SequenceWorkspaceSnapshot:
        self._snapshot = self._view_model.select_observation(str(observation_ref or ""))
        self._render(self._snapshot)
        return self._snapshot

    def select_track(
        self,
        track_id: str,
    ) -> SequenceWorkspaceSnapshot:
        self._snapshot = self._view_model.select_track(str(track_id or ""))
        self._render(self._snapshot)
        return self._snapshot

    def select_entity(
        self,
        entity_ref: str,
        *,
        output_kind: str = "",
    ) -> SequenceWorkspaceSnapshot:
        self._snapshot = self._view_model.select_entity(
            str(entity_ref or ""),
            output_kind=str(output_kind or ""),
        )
        self._render(self._snapshot)
        return self._snapshot

    def select_issue(
        self,
        issue_code: str,
        *,
        timeline_frame_index: int,
        sequence_number: int,
    ) -> SequenceWorkspaceSnapshot:
        self._snapshot = self._view_model.select_issue(
            str(issue_code or ""),
            timeline_frame_index=int(timeline_frame_index),
            sequence_number=int(sequence_number),
        )
        self._render(self._snapshot)
        return self._snapshot

    def accept_authoring_state(
        self,
        state: SequenceAuthoringStateSnapshot,
    ) -> None:
        """Render a validated CV-host publication; no widget state is read."""

        self._snapshot = self._view_model.apply_authoring_state(state)
        self._render(self._snapshot)

    def refresh_program_mode_context(self) -> None:
        """Refresh synchronously so the host transaction can roll back errors."""
        self.refresh_from_host(raise_errors=True)

    def refresh_from_host(self, *, raise_errors: bool = False) -> None:
        try:
            previous_digest = (
                self._snapshot.context.digest if self._snapshot is not None else ""
            )
            open_handoff = self.inline_settings.handoff
            context = self._context_adapter.read_context(self._requested_scope())
            self._scope_override = context.scope
            self._snapshot = self._view_model.refresh(context)
            self._render(self._snapshot)
            self.context_changed.emit(context)
            self._schedule_presentation_load()
            if (
                open_handoff is not None
                and previous_digest
                and previous_digest != context.digest
                and self._view_model.selected_method is not None
            ):
                self._schedule_inline_settings_open(
                    self._view_model.selected_method.provider_id
                )
        except Exception as exc:
            self.status_label.setText(
                self.tr('Не удалось обновить пространство последовательностей: {0}').format(exc)
            )
            if raise_errors:
                raise

    def schedule_refresh_from_host(self) -> None:
        """Coalesce playhead/capture bursts into one metadata refresh."""

        self._refresh_timer.start()

    def invalidate_host_context(self) -> None:
        """Drop pending presentation work before an authoritative host refresh."""

        self.clear_replay_program_action()
        self._presentation_generation += 1
        self._presentation_pending = None
        self._tracking_review_selection = ()
        self._tracking_review_run_id = ""
        self._tracking_review_context_digest = ""
        self._tracking_batch_plan = None
        self._tracking_batch_report = ""
        self._scope_override = None
        self._scope_follows_source = True
        self._pending_result_reveal_run_id = ""
        if self._tracking_review_adapter is not None:
            close_review = getattr(
                self._tracking_review_adapter,
                "close_review",
                None,
            )
            if callable(close_review):
                close_review()
        cancel_issue = ""
        cancel_available = False
        if self._execution_adapter is not None:
            try:
                cancel_available = self._execution_adapter.can_cancel_active
            except Exception as exc:
                cancel_issue = str(exc)
        if cancel_available:
            try:
                self._execution_adapter.cancel()
            except Exception as exc:
                cancel_issue = str(exc)
            else:
                self._execution_poll_timer.start()
        self._authoring_adapter.close_binding()
        self._view_model.invalidate_context()
        self._snapshot = None
        self._render_invalidated_context(cancel_issue=cancel_issue)
        if self._timeline_adapter is not None:
            self._timeline_adapter.apply_snapshot(None)
        if self._canvas_presentation_adapter is not None:
            self._canvas_presentation_adapter.clear(
                reason="Sequence project context invalidated."
            )
        self.schedule_refresh_from_host()

    def follow_playhead(self, frame_index: int) -> None:
        """Move only the scope anchor; preserve the user's selected range."""

        if self._scope_override is not None:
            anchor = min(
                max(self._scope_override.start_frame, int(frame_index)),
                self._scope_override.end_frame,
            )
            self._scope_override = SequenceScope(
                self._scope_override.start_frame,
                self._scope_override.end_frame,
                anchor,
            )
        self.schedule_refresh_from_host()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.content_scroll = QScrollArea(self)
        self.content_scroll.setObjectName("sequence_content_scroll")
        self.content_scroll.setWidgetResizable(True)
        self.content_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.content_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.content_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.content_scroll.setMinimumSize(0, 0)

        content = QWidget(self.content_scroll)
        content.setObjectName("sequence_scroll_content")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(6, 6, 6, 6)
        content_layout.setSpacing(6)

        # ═══════════════════════════════════════════════════════════
        # ② Profile and method
        # ═══════════════════════════════════════════════════════════
        self.method_frame = QFrame(content)
        self.method_frame.setFrameShape(QFrame.Shape.StyledPanel)
        method_layout = QVBoxLayout(self.method_frame)
        method_layout.setContentsMargins(8, 5, 8, 5)
        method_layout.setSpacing(4)

        self.method_title = QLabel(
            self.tr("② Профиль задачи и операция"), self.method_frame
        )
        self.method_title.setObjectName("sequence_method_title")
        font = self.method_title.font()
        font.setBold(True)
        self.method_title.setFont(font)
        method_layout.addWidget(self.method_title)

        self.method_columns = QVBoxLayout()
        # Profile
        profile_col = QVBoxLayout()
        self.profile_title = QLabel(self.tr("Профиль задачи"), self.method_frame)
        profile_col.addWidget(self.profile_title)
        self.profile_box = QComboBox(self.method_frame)
        self.profile_box.setObjectName("sequence_profile_box")
        self.profile_box.setToolTip(
            self.tr("Выбрать профиль задачи и показать совместимые операции.")
        )
        self.profile_box.currentIndexChanged.connect(self._profile_changed)
        profile_col.addWidget(self.profile_box)
        self.method_columns.addLayout(profile_col)
        # Methods
        method_col = QVBoxLayout()
        self.method_list_title = QLabel(self.tr("Операции"), self.method_frame)
        method_col.addWidget(self.method_list_title)
        self.method_list = QListWidget(self.method_frame)
        self.method_list.setObjectName("sequence_method_list")
        self.method_list.setToolTip(self.tr("Выберите операцию. Её параметры появятся ниже."))
        self.method_list.currentItemChanged.connect(self._method_changed)
        self.method_list.itemPressed.connect(self._method_pressed)
        method_col.addWidget(self.method_list)
        self.method_columns.addLayout(method_col, 1)

        input_row = QHBoxLayout()
        self.input_previous_button = QPushButton("◀", self.method_frame)
        set_icon_text(self.input_previous_button, self.input_previous_button.text(), glyph='previous')
        self.input_previous_button.setObjectName("sequence_input_previous")
        self.input_previous_button.setToolTip(self.tr("Предыдущая пара/окно/выборка"))
        self.input_previous_button.setAccessibleName(self.input_previous_button.toolTip())
        self.input_previous_button.clicked.connect(lambda: self._navigate_input(-1))
        input_row.addWidget(self.input_previous_button)
        self.active_input_label = QLabel(self.tr("Входные данные: —"), self.method_frame)
        self.active_input_label.setObjectName("sequence_active_input")
        self.active_input_label.setAccessibleName(
            self.tr("Активная выборка операции в последовательности")
        )
        self.active_input_label.setWordWrap(True)
        input_row.addWidget(self.active_input_label, 2)
        self.input_next_button = QPushButton("▶", self.method_frame)
        set_icon_text(self.input_next_button, self.input_next_button.text(), glyph="next")
        self.input_next_button.setObjectName("sequence_input_next")
        self.input_next_button.setToolTip(self.tr("Следующая пара/окно/выборка"))
        self.input_next_button.setAccessibleName(self.input_next_button.toolTip())
        self.input_next_button.clicked.connect(lambda: self._navigate_input(1))
        input_row.addWidget(self.input_next_button)
        self.method_columns.addLayout(input_row)
        method_layout.addLayout(self.method_columns)

        # ═══════════════════════════════════════════════════════════
        # ③ Step parameters (inline, collapsible)
        # ═══════════════════════════════════════════════════════════
        authoring_host = getattr(self._authoring_adapter, "authoring_host", None)
        if authoring_host is not None:
            self.inline_settings = SequenceInlineSettingsPanel(
                authoring_host=authoring_host,
                parent=content,
            )
        else:
            self.inline_settings = SequenceInlineSettingsPanel(
                authoring_host=self._authoring_adapter,
                parent=content,
            )
        self.inline_settings.setVisible(False)

        # ═══════════════════════════════════════════════════════════
        # ④ Readiness checklist + run buttons
        # ═══════════════════════════════════════════════════════════
        self.action_frame = QFrame(content)
        self.action_frame.setObjectName("sequence_primary_actions")
        self.action_frame.setAccessibleName(
            self.tr("Основные действия обработки последовательности")
        )
        self.action_frame.setFrameShape(QFrame.Shape.StyledPanel)
        action_layout = QVBoxLayout(self.action_frame)
        action_layout.setContentsMargins(8, 5, 8, 5)
        action_layout.setSpacing(4)

        self.readiness_checklist = SequenceReadinessChecklist(self.action_frame)
        self.readiness_checklist.item_clicked.connect(self._on_readiness_item_clicked)
        action_layout.addWidget(self.readiness_checklist)

        # Run commands and the status line stay above the scrolled workspace:
        # in a short dock, revealing a result scrolled them away, so progress
        # and the outcome of a run were not visible.
        self.run_bar = QFrame(self)
        self.run_bar.setObjectName("sequence_run_bar")
        self.run_bar.setFrameShape(QFrame.Shape.NoFrame)
        run_bar_layout = QHBoxLayout(self.run_bar)
        run_bar_layout.setContentsMargins(6, 4, 6, 4)
        run_bar_layout.setSpacing(6)
        action_bar = QHBoxLayout()
        self.status_label = _OneLineStatusLabel(
            self.tr("Откройте источник кадров, затем выберите профиль и операцию."),
            self.run_bar,
        )
        self.status_label.setObjectName("sequence_status_label")
        self.status_label.setAccessibleName(
            self.tr("Статус рабочего пространства последовательностей")
        )
        # One line: the pinned bar keeps its height (see _OneLineStatusLabel).
        self.run_button = QPushButton(
            self.tr("▶  Запустить операцию"),
            self.run_bar,
        )
        set_icon_text(self.run_button, self.run_button.text(), glyph='play')
        self.run_button.setObjectName("sequence_run")
        self.run_button.setToolTip(
            self.tr("Запустить выбранную операцию для зафиксированного диапазона.")
        )
        self.run_button.clicked.connect(self._run_authored_method)
        self.run_button.setEnabled(False)
        run_bar_layout.addWidget(self.run_button)
        self.cancel_run_button = QPushButton(
            self.tr("Отменить"),
            self.run_bar,
        )
        self.cancel_run_button.setObjectName("sequence_cancel_run")
        self.cancel_run_button.setToolTip(
            self.tr("Отменить обработку, запущенную из «Последовательностей».")
        )
        self.cancel_run_button.clicked.connect(self._cancel_execution)
        self.cancel_run_button.setEnabled(False)
        run_bar_layout.addWidget(self.cancel_run_button)
        run_bar_layout.addWidget(self.status_label, 1)
        self.canvas_dual_view_check = QCheckBox(
            self.tr("Два кадра на канвасе"),
            self.action_frame,
        )
        self.canvas_dual_view_check.setObjectName("sequence_canvas_dual_view")
        self.canvas_dual_view_check.setToolTip(
            self.tr(
                "Показывать текущий опорный кадр и соседний или парный кадр "
                "в двух областях центрального Canvas."
            )
        )
        self.canvas_dual_view_check.setEnabled(False)
        self.canvas_dual_view_check.toggled.connect(
            self._canvas_dual_view_toggled
        )
        action_bar.addWidget(self.canvas_dual_view_check)
        action_bar.addStretch(1)
        action_layout.addLayout(action_bar)

        self.configuration_splitter = QSplitter(
            Qt.Orientation.Horizontal,
            content,
        )
        self.configuration_splitter.setObjectName(
            "sequence_configuration_splitter"
        )
        self.configuration_splitter.setChildrenCollapsible(False)
        self.configuration_splitter.setHandleWidth(6)
        self.method_frame.setMinimumWidth(180)
        self.action_frame.setMinimumWidth(280)
        self.configuration_splitter.addWidget(self.method_frame)
        self.configuration_splitter.addWidget(self.action_frame)
        self.configuration_splitter.setStretchFactor(0, 1)
        self.configuration_splitter.setStretchFactor(1, 4)
        self.configuration_splitter.setSizes((320, 1280))

        # ═══════════════════════════════════════════════════════════
        # Timeline host
        # ═══════════════════════════════════════════════════════════
        self.timeline_scroll = QScrollArea(content)
        self.timeline_scroll.setObjectName("sequence_timeline_scroll")
        self.timeline_scroll.setWidgetResizable(True)
        self.timeline_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.timeline_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.timeline_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOn
        )
        self.timeline_scroll.setMinimumHeight(120)

        self.timeline_presentation_host = QFrame(self.timeline_scroll)
        self.timeline_presentation_host.setObjectName(
            "sequence_timeline_presentation_host"
        )
        self.timeline_presentation_host.setAccessibleName(
            self.tr("Общий таймлайн последовательностей")
        )
        self.timeline_presentation_host.setToolTip(
            self.tr("Общий таймлайн захвата: текущий кадр, диапазон обработки и дорожки результатов.")
        )
        self.timeline_presentation_host.setFrameShape(QFrame.Shape.StyledPanel)
        self.timeline_presentation_host.setMinimumHeight(120)
        self.timeline_presentation_host.installEventFilter(self)
        timeline_layout = QVBoxLayout(self.timeline_presentation_host)
        timeline_layout.setContentsMargins(2, 2, 2, 2)
        timeline_layout.setSpacing(2)
        # Header and hint stay together; spare height goes below the content.
        timeline_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        timeline_header = QHBoxLayout()
        self.timeline_title = QLabel(
            self.tr("① Таймлайн и диапазон обработки"),
            self.timeline_presentation_host,
        )
        font_t = self.timeline_title.font()
        font_t.setBold(True)
        self.timeline_title.setFont(font_t)
        timeline_header.addWidget(self.timeline_title)
        self.scope_label = QLabel(self.tr("Диапазон: —"), self.timeline_presentation_host)
        self.scope_label.setObjectName("sequence_scope_label")
        timeline_header.addWidget(self.scope_label, 1)
        self.refresh_button = QPushButton(
            self.tr("Обновить"),
            self.timeline_presentation_host,
        )
        self.refresh_button.setObjectName("sequence_refresh_button")
        self.refresh_button.setToolTip(
            self.tr("Повторно прочитать текущий проект, источник и данные таймлайна.")
        )
        self.refresh_button.clicked.connect(self.refresh_from_host)
        timeline_header.addWidget(self.refresh_button)
        timeline_layout.addLayout(timeline_header)
        self.timeline_hint = QLabel(
            self.tr(
                "Выделите интервал мышью на таймлайне. Он станет диапазоном "
                "обработки; запуск — кнопкой «Запустить операцию» вверху панели."
            ),
            self.timeline_presentation_host,
        )
        self.timeline_hint.setWordWrap(True)
        timeline_layout.addWidget(self.timeline_hint)
        self.timeline_scroll.setWidget(self.timeline_presentation_host)

        # ═══════════════════════════════════════════════════════════
        # ⑤ Results (splitter: runs | presentation | inspector)
        # ═══════════════════════════════════════════════════════════
        self.results_frame = QFrame(content)
        self.results_frame.setObjectName("sequence_results_frame")
        results_layout = QVBoxLayout(self.results_frame)
        results_layout.setContentsMargins(0, 0, 0, 0)
        results_layout.setSpacing(4)

        self.results_title = QLabel(self.tr("⑤ Результаты"), self.results_frame)
        self.results_title.setObjectName("sequence_results_title")
        font_r = self.results_title.font()
        font_r.setBold(True)
        self.results_title.setFont(font_r)
        results_layout.addWidget(self.results_title)

        self.results_splitter = QSplitter(
            Qt.Orientation.Vertical,
            self.results_frame,
        )
        self.results_splitter.setObjectName("sequence_results_splitter")
        self.results_splitter.setChildrenCollapsible(False)
        self.results_splitter.setHandleWidth(8)

        self.run_frame = QFrame(self.results_splitter)
        self.run_frame.setObjectName("sequence_run_inventory_frame")
        self.run_frame.setFrameShape(QFrame.Shape.StyledPanel)
        run_layout = QVBoxLayout(self.run_frame)
        run_layout.setContentsMargins(4, 4, 4, 4)
        run_layout.setSpacing(4)

        # Run table (moved from inventory to here for visibility)
        self.run_header = QLabel(
            self.tr("Запуски текущего таймлайна"), self.run_frame
        )
        run_layout.addWidget(self.run_header)
        self.run_table = QTableWidget(0, 5, self.run_frame)
        self.run_table.setObjectName("sequence_run_inventory")
        self.run_table.setHorizontalHeaderLabels(
            (
                self.tr("Запуск"),
                self.tr("Обработчик"),
                self.tr("Состояние"),
                self.tr("Покрытие"),
                self.tr("Проблемы"),
            )
        )
        self.run_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.run_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.run_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.run_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.run_table.horizontalHeader().setStretchLastSection(True)
        self.run_table.itemSelectionChanged.connect(self._run_changed)
        run_layout.addWidget(self.run_table)

        self.results_content_splitter = QSplitter(
            Qt.Orientation.Horizontal,
            self.results_splitter,
        )
        self.results_content_splitter.setObjectName(
            "sequence_results_content_splitter"
        )
        self.results_content_splitter.setChildrenCollapsible(False)
        self.results_content_splitter.setHandleWidth(6)
        self.results_content_splitter.addWidget(
            self._build_presentation(self.results_content_splitter)
        )
        self.results_content_splitter.addWidget(
            self._build_inspector(self.results_content_splitter)
        )
        self.results_content_splitter.setStretchFactor(0, 3)
        self.results_content_splitter.setStretchFactor(1, 1)
        self.results_content_splitter.setSizes((900, 300))

        self.results_splitter.addWidget(self.run_frame)
        self.results_splitter.addWidget(self.results_content_splitter)
        for panel in (self.run_frame, self.results_content_splitter):
            policy = panel.sizePolicy()
            policy.setVerticalPolicy(QSizePolicy.Policy.Ignored)
            panel.setSizePolicy(policy)
            panel.setMinimumHeight(80)
        self.results_splitter.setStretchFactor(0, 1)
        self.results_splitter.setStretchFactor(1, 4)
        self.results_splitter.setSizes((160, 640))
        results_layout.addWidget(self.results_splitter, 1)

        self.tracking_group = self._build_tracking_projection(self.presentation_tabs)
        self._tracking_tab_index = self.presentation_tabs.addTab(
            self.tracking_group,
            self.tr("Трекинг"),
        )
        self.presentation_tabs.setTabToolTip(
            self._tracking_tab_index,
            self.tr("Кандидаты трекинга, проверка качества и исправление идентичности."),
        )
        self.presentation_tabs.setTabVisible(self._tracking_tab_index, False)

        self.workspace_splitter = QSplitter(
            Qt.Orientation.Vertical,
            content,
        )
        self.workspace_splitter.setObjectName("sequence_workspace_splitter")
        self.workspace_splitter.setChildrenCollapsible(False)
        self.workspace_splitter.setHandleWidth(8)
        self.workspace_splitter.setOpaqueResize(True)
        for panel, minimum_height in (
            (self.timeline_scroll, 120),
            (self.configuration_splitter, 80),
            (self.inline_settings, 80),
            (self.results_frame, 100),
        ):
            policy = panel.sizePolicy()
            policy.setVerticalPolicy(QSizePolicy.Policy.Ignored)
            panel.setSizePolicy(policy)
            panel.setMinimumHeight(minimum_height)
        for panel in (
            self.timeline_scroll,
            self.configuration_splitter,
            self.inline_settings,
            self.results_frame,
        ):
            self.workspace_splitter.addWidget(panel)
        self.workspace_splitter.setStretchFactor(0, 2)
        self.workspace_splitter.setStretchFactor(1, 2)
        self.workspace_splitter.setStretchFactor(2, 2)
        self.workspace_splitter.setStretchFactor(3, 4)
        self.workspace_splitter.setSizes((260, 220, 220, 420))
        content_layout.addWidget(self.workspace_splitter, 1)

        self.content_scroll.setWidget(content)
        install_scroll_area_content_guard(self.content_scroll, content)
        root.addWidget(self.run_bar)
        root.addWidget(self.content_scroll, 1)

        self._install_tooltips()

    def _install_tooltips(self) -> None:
        """Install concise help for the workspace's interactive controls."""

        tooltips = (
            (
                self.refresh_button,
                QCoreApplication.translate(
                    "CVMessages",
                    "Повторно прочитать текущий проект, источник, таймлайн и запуски.",
                ),
            ),
            (
                self.profile_box,
                QCoreApplication.translate(
                    "CVMessages",
                    "Выбрать профиль задачи и показать совместимые операции.",
                ),
            ),
            (
                self.method_list,
                QCoreApplication.translate(
                    "CVMessages",
                    "Выберите операцию последовательности: её настройки откроются сразу. "
                    "Операция сама определяет, нужен кадр, пара или окно.",
                ),
            ),
            (
                self.run_table,
                QCoreApplication.translate(
                    "CVMessages",
                    "Выбрать запуск текущей версии проекта и таймлайна.",
                ),
            ),
            (
                self.open_runtime_button,
                QCoreApplication.translate(
                    "CVMessages",
                    "Открыть сохранённый запуск в окне «Запуск и проверка» без повторного "
                    "запуска Temporal Runner.",
                ),
            ),
            (
                self.typed_output_table,
                QCoreApplication.translate(
                    "CVMessages",
                    "Таблица результата с единицами измерения. Выбор строки перемещает "
                    "указатель к соответствующему кадру.",
                ),
            ),
            (
                self.typed_output_plot,
                QCoreApplication.translate(
                    "CVMessages",
                    "График числового результата. Выбор точки перемещает указатель "
                    "текущего кадра.",
                ),
            ),
            (
                self.typed_output_trajectory,
                QCoreApplication.translate(
                    "CVMessages",
                    "Траектория с проверенными координатами и единицами. Выбор точки "
                    "перемещает указатель текущего кадра.",
                ),
            ),
            (
                self.result_viewport_table,
                QCoreApplication.translate(
                    "CVMessages",
                    "Кадры видимой части выбранного диапазона.",
                ),
            ),
            (
                self.result_observation_table,
                QCoreApplication.translate(
                    "CVMessages",
                    "Наблюдения опорного кадра. Выбор синхронизирует холст и таймлайн.",
                ),
            ),
            (
                self.pin_baseline_button,
                QCoreApplication.translate(
                    "CVMessages",
                    "Закрепить выбранный завершённый запуск как базовый.",
                ),
            ),
            (
                self.clear_baseline_button,
                QCoreApplication.translate(
                    "CVMessages",
                    "Снять текущий базовый запуск и очистить сравнение.",
                ),
            ),
            (
                self.save_experiment_button,
                QCoreApplication.translate(
                    "CVMessages",
                    "Сохранить сравнение и выбранные входные данные в проекте.",
                ),
            ),
            (
                self.experiment_table,
                QCoreApplication.translate(
                    "CVMessages",
                    "Сохранённые эксперименты текущего проекта. Двойной щелчок открывает "
                    "исходные данные A/B только для чтения.",
                ),
            ),
            (
                self.compare_table,
                QCoreApplication.translate(
                    "CVMessages",
                    "Сравнение каналов базового и выбранного запусков.",
                ),
            ),
            (
                self.compare_sample_table,
                QCoreApplication.translate(
                    "CVMessages",
                    "Различия значений базового и выбранного запусков для текущей пары или "
                    "окна.",
                ),
            ),
            (
                self.compare_sample_plot,
                QCoreApplication.translate(
                    "CVMessages",
                    "График различий для выбранных входных данных.",
                ),
            ),
            (
                self.output_inventory_table,
                QCoreApplication.translate("CVMessages", "Сводка каналов результата."),
            ),
            (
                self.entity_inventory_table,
                QCoreApplication.translate(
                    "CVMessages",
                    "Объекты выбранного запуска. Выбор обновляет общий контекст.",
                ),
            ),
            (
                self.issue_inventory_table,
                QCoreApplication.translate(
                    "CVMessages",
                    "Проблемы качества выбранного запуска. Выбор строки с кадром "
                    "перемещает указатель текущего кадра.",
                ),
            ),
            (
                self.issue_severity_filter,
                QCoreApplication.translate(
                    "CVMessages",
                    "Ограничить список проблем выбранным уровнем важности.",
                ),
            ),
            (
                self.track_table,
                QCoreApplication.translate(
                    "CVMessages",
                    "Кандидаты трекинга выбранного запуска. Допускается множественный "
                    "выбор.",
                ),
            ),
            (
                self.run_button,
                QCoreApplication.translate(
                    "CVMessages",
                    "Запустить подтверждённые настройки для выбранного диапазона через "
                    "общий контроллер видеоанализа.",
                ),
            ),
            (
                self.cancel_run_button,
                QCoreApplication.translate(
                    "CVMessages",
                    "Отменить обработку, запущенную из «Последовательностей».",
                ),
            ),
        )
        for widget, tooltip in tooltips:
            widget.setToolTip(tooltip)

        for index, tooltip in enumerate(
            (
                QCoreApplication.translate(
                    "CVMessages",
                    "Источник остаётся на общем холсте и таймлайне захвата.",
                ),
                QCoreApplication.translate(
                    "CVMessages",
                    "Таблица, график или траектория для выбранного диапазона.",
                ),
                QCoreApplication.translate(
                    "CVMessages",
                    "Каналы, объекты и проблемы качества с автоподгрузкой.",
                ),
                QCoreApplication.translate(
                    "CVMessages",
                    "Сравнение запусков и сохранённые эксперименты проекта.",
                ),
            )
        ):
            self.presentation_tabs.setTabToolTip(index, tooltip)

    def _render_invalidated_context(self, *, cancel_issue: str = "") -> None:
        """Clear every project-bound projection before deferred host refresh."""

        self._cancel_experiment_read_jobs()

        focused = QApplication.focusWidget()
        restore_workspace_focus = bool(
            focused is self or (focused is not None and self.isAncestorOf(focused))
        )
        self._rendering = True
        try:
            self.scope_label.setText(self.tr("Диапазон: контекст обновляется…"))
            self.scope_label.setToolTip("")
            self.active_input_label.setText(self.tr("Входные данные: —"))
            self.active_input_label.setToolTip("")
            self.input_previous_button.setEnabled(False)
            self.input_next_button.setEnabled(False)
            self.profile_box.clear()
            self.method_list.clear()
            self.run_table.setRowCount(0)
            self.result_status.setText(
                self.tr("Контекст проекта обновляется. Предыдущий результат скрыт.")
            )
            self.result_viewport_table.setRowCount(0)
            self.result_observation_table.setRowCount(0)
            self._render_output_presentation(None)
            self.evidence_handoff_status.setText(
                self.tr("Экспорт данных ожидает загрузки текущего проекта.")
            )
            self.export_evidence_button.setEnabled(False)
            self.export_evidence_button.setToolTip("")
            self.open_runtime_button.setEnabled(False)
            self.open_runtime_button.setToolTip("")
            self.compare_baseline_label.setText(self.tr("Эталон: —"))
            self.pin_baseline_button.setEnabled(False)
            self.clear_baseline_button.setEnabled(False)
            self.save_experiment_button.setEnabled(False)
            self.compare_status.setText(self.tr("Сравнение очищено при смене проекта."))
            self.experiment_library_status.setText(
                self.tr("Библиотека экспериментов ожидает текущий проект.")
            )
            self.experiment_table.setRowCount(0)
            self._render_experiment_read(None)
            self.compare_table.setRowCount(0)
            self._render_sample_comparison(None)
            for table in (
                self.output_inventory_table,
                self.entity_inventory_table,
                self.issue_inventory_table,
            ):
                table.setRowCount(0)
            for summary in (
                self.output_inventory_summary,
                self.entity_inventory_summary,
                self.issue_inventory_summary,
            ):
                summary.setText("—")
            self.issue_severity_filter.setCurrentIndex(0)
            for label in (
                self.inspector_method,
                self.inspector_pattern,
                self.inspector_input,
                self.inspector_outputs,
                self.inspector_availability,
                self.inspector_authoring,
                self.inspector_run,
                self.inspector_selection,
                self.inspector_sample,
                self.inspector_transform,
                self.inspector_pose,
                self.inspector_recipe,
                self.inspector_execution,
                self.inspector_provenance,
            ):
                label.setText("—")
            self.track_table.setRowCount(0)
            for button in (
                self.tracking_accept_button,
                self.tracking_reject_button,
                self.tracking_defer_button,
                self.tracking_apply_button,
                self.tracking_reassign_button,
                self.tracking_merge_button,
                self.tracking_split_button,
            ):
                button.setEnabled(False)
            self.tracking_summary.setText(
                self.tr("Данные трекинга ожидают загрузки текущего проекта.")
            )
            self.run_button.setEnabled(False)
            self.cancel_run_button.setEnabled(False)
            self.readiness_checklist.set_items(
                (
                    ReadinessItem(
                        ReadinessLevel.PENDING,
                        QCoreApplication.translate("CVMessages", "Контекст проекта обновляется."),
                    ),
                )
            )
            self.inline_settings.release()
            self.status_label.setText(
                self.tr("Контекст проекта обновляется; старые результаты очищены.")
                + (
                    self.tr(' Не удалось подтвердить отмену активного запуска: {0}').format(cancel_issue)
                    if cancel_issue
                    else ""
                )
            )
        finally:
            self._rendering = False
        self.snapshot_changed.emit(None)
        if restore_workspace_focus:
            self.refresh_button.setFocus(Qt.FocusReason.OtherFocusReason)

    def _build_presentation(self, parent: QWidget) -> QWidget:
        tabs = QTabWidget(parent)
        tabs.setObjectName("sequence_presentation_host")
        source = QLabel(
            self.tr("Источник и выбранный диапазон остаются на общем холсте и таймлайне."),
            tabs,
        )
        result = QWidget(tabs)
        result.setObjectName("sequence_result_presentation")
        result_layout = QVBoxLayout(result)
        result_layout.setContentsMargins(6, 6, 6, 6)
        self.result_status = QLabel(
            self.tr("Выберите завершённый запуск, чтобы увидеть результат."),
            result,
        )
        self.result_status.setObjectName("sequence_result_status")
        self.result_status.setAccessibleName(
            self.tr("Состояние проекции результата последовательности")
        )
        self.result_status.setWordWrap(True)
        result_layout.addWidget(self.result_status)
        self.typed_output_status = QLabel(
            self.tr("Типизированное представление недоступно."),
            result,
        )
        self.typed_output_status.setObjectName("sequence_typed_output_status")
        self.typed_output_status.setAccessibleName(
            self.tr("Состояние типизированного результата последовательности")
        )
        self.typed_output_status.setWordWrap(True)
        result_layout.addWidget(self.typed_output_status)
        evidence_controls = QHBoxLayout()
        self.evidence_handoff_status = QLabel(
            self.tr("Экспорт подтверждающих данных недоступен."),
            result,
        )
        self.evidence_handoff_status.setObjectName("sequence_evidence_handoff_status")
        self.evidence_handoff_status.setAccessibleName(
            self.tr("Состояние экспорта подтверждающих данных")
        )
        self.evidence_handoff_status.setWordWrap(True)
        evidence_controls.addWidget(self.evidence_handoff_status, 1)
        self.export_evidence_button = QPushButton(
            self.tr("Экспорт данных"),
            result,
        )
        self.export_evidence_button.setObjectName("sequence_export_evidence")
        self.export_evidence_button.clicked.connect(self._export_selected_evidence)
        self.export_evidence_button.setEnabled(False)
        evidence_controls.addWidget(self.export_evidence_button)
        self.open_runtime_button = QPushButton(
            self.tr("Открыть в окне «Запуск и проверка»"),
            result,
        )
        self.open_runtime_button.setObjectName("sequence_open_automation_runtime")
        self.open_runtime_button.clicked.connect(
            self._open_selected_run_in_runtime
        )
        self.open_runtime_button.setEnabled(False)
        evidence_controls.addWidget(self.open_runtime_button)
        result_layout.addLayout(evidence_controls)
        self.open_replay_program_button = QPushButton(self.tr("Открыть программу в Screph Code"), result)
        self.open_replay_program_button.setObjectName("sequence_open_replay_program")
        self.open_replay_program_button.setAccessibleName(self.open_replay_program_button.text())
        self.open_replay_program_button.setToolTip(
            self.tr("Открыть рабочую копию подготовленной программы и её данных для просмотра."))
        self.open_replay_program_button.setEnabled(False)
        self.open_replay_program_button.clicked.connect(self._open_replay_program)
        result_layout.addWidget(self.open_replay_program_button)
        self.output_diagnostic_button = QPushButton(
            self.tr("Показать технические сведения"),
            result,
        )
        self.output_diagnostic_button.setCheckable(True)
        self.output_diagnostic_button.setVisible(False)
        result_layout.addWidget(self.output_diagnostic_button)
        self.output_diagnostic_details = QLabel("", result)
        self.output_diagnostic_details.setObjectName(
            "sequence_output_diagnostic_details"
        )
        self.output_diagnostic_details.setWordWrap(True)
        self.output_diagnostic_details.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.output_diagnostic_details.setVisible(False)
        self.output_diagnostic_button.toggled.connect(
            self.output_diagnostic_details.setVisible
        )
        result_layout.addWidget(self.output_diagnostic_details)
        self.typed_output_table = QTableWidget(0, 2, result)
        self.typed_output_table.setObjectName("sequence_typed_output_table")
        self.typed_output_table.setAccessibleName(
            self.tr("Типизированная таблица результата последовательности")
        )
        self.typed_output_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.typed_output_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.typed_output_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.typed_output_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.typed_output_table.horizontalHeader().setStretchLastSection(True)
        self.typed_output_table.itemSelectionChanged.connect(
            self._typed_output_row_changed
        )
        result_layout.addWidget(self.typed_output_table, 3)
        self.typed_output_plot = SequencePlotView(result)
        self.typed_output_plot.setObjectName("sequence_typed_output_plot")
        self.typed_output_plot.frame_activated.connect(
            self._activate_typed_output_frame
        )
        result_layout.addWidget(self.typed_output_plot, 3)
        self.typed_output_trajectory = SequenceTrajectoryView(result)
        self.typed_output_trajectory.setObjectName("sequence_typed_output_trajectory")
        self.typed_output_trajectory.frame_activated.connect(
            self._activate_typed_output_frame
        )
        result_layout.addWidget(self.typed_output_trajectory, 3)
        result_layout.addWidget(QLabel(self.tr("Кадры выбранного диапазона"), result))
        self.result_viewport_table = QTableWidget(0, 5, result)
        self.result_viewport_table.setObjectName("sequence_result_viewport")
        self.result_viewport_table.setAccessibleName(
            self.tr("Кадры ограниченного viewport результата")
        )
        self.result_viewport_table.setHorizontalHeaderLabels(
            (
                self.tr("Кадр"),
                self.tr("№"),
                self.tr("Наблюдения"),
                self.tr("Результаты"),
                self.tr("Проблемы"),
            )
        )
        self.result_viewport_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.result_viewport_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.result_viewport_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.result_viewport_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.result_viewport_table.horizontalHeader().setStretchLastSection(True)
        self.result_viewport_table.itemSelectionChanged.connect(
            self._presentation_frame_changed
        )
        result_layout.addWidget(self.result_viewport_table, 2)
        result_layout.addWidget(QLabel(self.tr("Данные опорного кадра"), result))
        self.result_observation_table = QTableWidget(0, 6, result)
        self.result_observation_table.setObjectName("sequence_result_observations")
        self.result_observation_table.setAccessibleName(
            self.tr("Наблюдения активного кадра")
        )
        self.result_observation_table.setHorizontalHeaderLabels(
            (
                self.tr("Результат"),
                self.tr("Объект"),
                self.tr("Состояние"),
                self.tr("Уверенность"),
                self.tr("Пусто"),
                self.tr("Схема данных"),
            )
        )
        self.result_observation_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.result_observation_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.result_observation_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.result_observation_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.result_observation_table.horizontalHeader().setStretchLastSection(True)
        self.result_observation_table.itemSelectionChanged.connect(
            self._presentation_observation_changed
        )
        result_layout.addWidget(self.result_observation_table, 3)
        inventory = self._build_result_inventory_presentation(tabs)
        compare = self._build_compare_presentation(tabs)
        source.setAlignment(Qt.AlignmentFlag.AlignCenter)
        source.setWordWrap(True)
        tabs.addTab(source, self.tr("Источник"))
        tabs.addTab(result, self.tr("Результат"))
        tabs.addTab(inventory, self.tr("Инвентарь"))
        tabs.addTab(compare, self.tr("Сравнение"))
        tabs.setCurrentIndex(1)
        self.presentation_tabs = tabs
        self._workbench_section_pages = {
            "parameters": source,
            "results": result,
            "compare": compare,
            "inspection": result,
            "issues": inventory,
        }
        return tabs

    def _build_experiment_read_panel(self, parent: QWidget) -> QWidget:
        panel = QGroupBox(parent)
        panel.setObjectName("sequence_experiment_read_panel")
        layout = QVBoxLayout(panel)
        self.experiment_read_panel = panel
        self.experiment_read_status = QLabel(panel)
        self.experiment_read_status.setObjectName("sequence_experiment_read_status")
        self.experiment_read_status.setWordWrap(True)
        layout.addWidget(self.experiment_read_status)
        self.experiment_read_selection = QLabel(panel)
        self.experiment_read_selection.setObjectName("sequence_experiment_read_selection")
        self.experiment_read_selection.setWordWrap(True)
        layout.addWidget(self.experiment_read_selection)
        self.experiment_read_parameters = QTableWidget(0, 3, panel)
        self.experiment_read_parameters.setObjectName("sequence_experiment_read_parameters")
        self.experiment_read_parameters.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.experiment_read_parameters.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.experiment_read_parameters.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.experiment_read_parameters.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.experiment_read_parameters)
        self.experiment_read_clear_button = QPushButton(panel)
        self.experiment_read_clear_button.setObjectName("sequence_experiment_read_clear")
        self.experiment_read_clear_button.clicked.connect(self._clear_saved_experiment)
        read_controls = QHBoxLayout()
        self.experiment_read_cancel_button = QPushButton(panel)
        self.experiment_read_cancel_button.setObjectName("sequence_experiment_read_cancel")
        self.experiment_read_cancel_button.clicked.connect(self._cancel_saved_experiment_read)
        read_controls.addWidget(self.experiment_read_cancel_button)
        read_controls.addWidget(self.experiment_read_clear_button)
        layout.addLayout(read_controls)
        self.experiment_read_tabs = QTabWidget(panel)
        self.experiment_read_tabs.setObjectName("sequence_experiment_read_tabs")
        self.experiment_read_plots = {}
        self.experiment_read_tables = {}
        self.experiment_read_run_labels = {}
        for key in ("baseline", "candidate", "comparison"):
            page = QWidget(self.experiment_read_tabs)
            page_layout = QVBoxLayout(page)
            run_label = QLabel(page)
            run_label.setObjectName(f"sequence_experiment_read_{key}_status")
            run_label.setWordWrap(True)
            page_layout.addWidget(run_label)
            self.experiment_read_run_labels[key] = run_label
            plot = SequencePlotView(page)
            plot.setObjectName(f"sequence_experiment_read_{key}_plot")
            plot.frame_activated.connect(self._select_experiment_read_frame)
            page_layout.addWidget(plot)
            self.experiment_read_plots[key] = plot
            table = QTableWidget(page)
            table.setObjectName(f"sequence_experiment_read_{key}_table")
            table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
            table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
            table.horizontalHeader().setStretchLastSection(True)
            table.cellClicked.connect(
                lambda row, _column, table=table: self._experiment_read_row_selected(table, row)
            )
            page_layout.addWidget(table)
            self.experiment_read_tables[key] = table
            self.experiment_read_tabs.addTab(page, "")
        layout.addWidget(self.experiment_read_tabs)
        self._retranslate_experiment_read()
        panel.setVisible(False)
        return panel

    def _retranslate_experiment_read(self) -> None:
        self.experiment_read_panel.setTitle(self.tr("Сохранённый эксперимент — только чтение"))
        self.experiment_read_panel.setAccessibleName(self.experiment_read_panel.title())
        self.experiment_read_clear_button.setText(self.tr("Закрыть просмотр эксперимента"))
        self.experiment_read_clear_button.setAccessibleName(self.experiment_read_clear_button.text())
        self.experiment_read_cancel_button.setText(self.tr("Остановить чтение"))
        self.experiment_read_cancel_button.setAccessibleName(self.experiment_read_cancel_button.text())
        self.experiment_read_parameters.setAccessibleName(self.tr("Сохранённые параметры запусков A/B"))
        self.experiment_read_parameters.setHorizontalHeaderLabels((self.tr("Параметр"), self.tr("A"), self.tr("B")))
        for index, title in enumerate((self.tr("Базовый запуск A"), self.tr("Сравниваемый запуск B"), self.tr("Различия A/B"))):
            self.experiment_read_tabs.setTabText(index, title)
        for plot in self.experiment_read_plots.values():
            plot.retranslate_ui()
        for key, table in self.experiment_read_tables.items():
            table.setAccessibleName(self.tr("Сохранённые данные эксперимента: {role}").format(
                role=self.experiment_read_tabs.tabText(("baseline", "candidate", "comparison").index(key))
            ))

    def _render_experiment_read(self, read: SequenceExperimentReadPresentation | None) -> None:
        self.experiment_read_panel.setVisible(read is not None)
        self.experiment_read_cancel_button.setEnabled(
            read is not None and read.status is SequencePresentationStatus.LOADING
        )
        self.experiment_read_parameters.setRowCount(0)
        self.experiment_read_parameters.setVisible(bool(read is not None and read.parameters))
        for key in self.experiment_read_tables:
            self.experiment_read_tables[key].clear()
            self.experiment_read_tables[key].setRowCount(0)
            self.experiment_read_tables[key].setColumnCount(0)
            self.experiment_read_plots[key].set_series(())
            self.experiment_read_plots[key].setVisible(False)
            self.experiment_read_run_labels[key].clear()
        self.experiment_read_selection.setText(self.tr("Выберите сохранённый маркер или строку для чтения номера кадра."))
        if read is None:
            self.experiment_read_status.clear()
            return
        origin = read.origin_context
        status = self.tr("Эксперимент {experiment_id} · только чтение · {status}").format(
            experiment_id=read.experiment_id,
            status=_PRESENTATION_STATUS_TEXT.get(read.status.value, read.status.value),
        )
        if origin is not None:
            status += self.tr("\nИсходный проект {project} · версия {project_revision} · таймлайн {timeline} · версия {timeline_revision}").format(
                project=origin.project_ref, project_revision=origin.project_revision,
                timeline=origin.timeline_id, timeline_revision=origin.timeline_revision,
            )
        if not read.navigation_available:
            status += self.tr("\nПереход к кадрам текущего источника отключён. Выбор здесь показывает сохранённый номер кадра.")
        if read.message:
            status += f"\n{read.message}"
        self.experiment_read_status.setText(status)
        self.experiment_read_parameters.setRowCount(len(read.parameters))
        for row_index, parameter in enumerate(read.parameters):
            label = {
                "threshold": self.tr("Порог"),
                "minimum_gap": self.tr("Минимальный интервал"),
            }.get(parameter.name, parameter.name)
            for column_index, text in enumerate((
                label,
                self._format_experiment_parameter_value(parameter.baseline_value),
                self._format_experiment_parameter_value(parameter.candidate_value),
            )):
                item = QTableWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, parameter.name)
                item.setToolTip(parameter.name if column_index == 0 else text)
                self.experiment_read_parameters.setItem(row_index, column_index, item)
        visible_rows = min(6, len(read.parameters))
        parameter_height = (self.experiment_read_parameters.horizontalHeader().sizeHint().height()
                            + visible_rows * self.experiment_read_parameters.verticalHeader().defaultSectionSize()
                            + 2 * self.experiment_read_parameters.frameWidth())
        self.experiment_read_parameters.setMaximumHeight(parameter_height)
        for key, result in (("baseline", read.baseline_presentation), ("candidate", read.candidate_presentation)):
            if result is None:
                self.experiment_read_run_labels[key].setText(self.tr("Сохранённые данные запуска недоступны."))
                continue
            self.experiment_read_run_labels[key].setText(self.tr("Запуск {run} · {status}\n{message}").format(
                run=result.run_id,
                status=_PRESENTATION_STATUS_TEXT.get(result.status.value, result.status.value),
                message=result.message,
            ))
            output = result.output_presentation
            if output is None:
                continue
            self.experiment_read_run_labels[key].setText(
                self.experiment_read_run_labels[key].text()
                + self.tr("\nСхема {schema} · {alignment} · вход {kind} {start}–{end}").format(
                    schema=output.schema_version, alignment=output.alignment,
                    kind=output.input_kind, start=output.input_start_frame, end=output.input_end_frame,
                )
                + (f"\n{output.message}" if output.message else "")
                + (self.tr("\nКоды диагностики: {codes}").format(codes=", ".join(output.issue_codes))
                   if output.issue_codes else "")
            )
            self._render_experiment_read_output(key, output)
        comparison = read.comparison
        sample = read.sample_comparison
        comparison_label = self.experiment_read_run_labels["comparison"]
        if comparison is not None:
            comparison_label.setText(self.tr("Исследовательское сравнение A/B · {status}\n{message}").format(
                status=_PRESENTATION_STATUS_TEXT.get(comparison.status.value, comparison.status.value),
                message=comparison.message,
            ))
        if sample is None:
            if comparison is None:
                comparison_label.setText(self.tr("Сохранённое сравнение недоступно."))
            return
        comparison_label.setText(comparison_label.text() + self.tr("\nОпорный кадр {frame} · {status}\n{message}").format(
            frame=sample.anchor_frame,
            status=_PRESENTATION_STATUS_TEXT.get(sample.status.value, sample.status.value),
            message=sample.message,
        ))
        table = self.experiment_read_tables["comparison"]
        table.setColumnCount(6)
        table.setHorizontalHeaderLabels((self.tr("Значение"), self.tr("Единица"), self.tr("A"), self.tr("B"), self.tr("Δ"), self.tr("Изменено")))
        table.setRowCount(len(sample.values))
        for row, value in enumerate(sample.values):
            for column, text in enumerate((value.column.label, value.column.unit or "—",
                                          self._format_experiment_read_value(value.baseline_value),
                                          self._format_experiment_read_value(value.candidate_value),
                                          self._format_experiment_read_value(value.delta),
                                          self.tr("да") if value.changed else self.tr("нет"))):
                item = QTableWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, sample.anchor_frame)
                table.setItem(row, column, item)
        plot = self.experiment_read_plots["comparison"]
        plot.set_series(sample.delta_series)
        plot.setVisible(bool(sample.delta_series))

    def _render_experiment_read_output(self, key: str, output: SequenceOutputPresentation) -> None:
        plot = self.experiment_read_plots[key]
        if output.status.value not in {"failed", "unavailable", "stale"}:
            plot.set_series(output.series, boolean_lanes=output.boolean_lanes)
            plot.setVisible(bool(output.series or output.boolean_lanes))
        table = self.experiment_read_tables[key]
        table.setColumnCount(2 + len(output.columns))
        table.setHorizontalHeaderLabels((self.tr("Кадр"), self.tr("№"), *(
            column.label + (f" [{column.unit}]" if column.unit else "") for column in output.columns
        )))
        table.setRowCount(len(output.rows))
        for row_index, row in enumerate(output.rows):
            for column_index, text in enumerate((str(row.timeline_frame_index), str(row.sequence_number), *(
                self._format_experiment_read_value(value) for value in row.values
            ))):
                item = QTableWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, row.timeline_frame_index)
                table.setItem(row_index, column_index, item)

    def _format_experiment_read_value(self, value: object) -> str:
        if value is None:
            return self.tr("нет данных")
        if isinstance(value, bool):
            return self.tr("да") if value else self.tr("нет")
        return self._format_output_value(value)

    def _format_experiment_parameter_value(self, value: object) -> str:
        """Present stored JSON values without a large technical payload dump."""

        if isinstance(value, Mapping):
            keys = ", ".join(str(key) for key in tuple(value)[:6])
            text = self.tr("Поля объекта: {count} ({keys})").format(count=len(value), keys=keys)
        elif isinstance(value, (tuple, list)):
            text = self.tr("Элементы списка: {count}").format(count=len(value))
        elif value is None or isinstance(value, bool):
            text = self._format_experiment_read_value(value)
        else:
            text = str(value).replace("\n", " ")
        return text if len(text) <= 192 else text[:191] + "…"

    def _experiment_read_row_selected(self, table: QTableWidget, row: int) -> None:
        item = table.item(row, 0)
        if item is not None:
            self._select_experiment_read_frame(int(item.data(Qt.ItemDataRole.UserRole)))

    def _select_experiment_read_frame(self, frame: int) -> None:
        self.experiment_read_selection.setText(self.tr(
            "Сохранённый кадр {frame} · только чтение; текущий источник и выбранный запуск не изменены."
        ).format(frame=frame))

    def _clear_saved_experiment(self) -> None:
        self._cancel_experiment_read_jobs()
        try:
            snapshot = self._view_model.clear_saved_experiment()
            if snapshot is not None:
                self._snapshot = snapshot
                self._render(snapshot)
        except Exception as exc:
            self.status_label.setText(str(exc))

    def _track_experiment_read_events(self) -> None:
        self._experiment_read_cancellation.events = tuple(
            job[1] for job in (self._experiment_read_active, self._experiment_read_pending)
            if job is not None
        )

    def _cancel_experiment_read_jobs(self) -> None:
        self._experiment_read_cancellation.cancel()
        self._experiment_read_pending = None
        self._experiment_read_request_id = ""
        self._track_experiment_read_events()

    def _sync_experiment_read_jobs(self, snapshot: SequenceWorkspaceSnapshot) -> None:
        read = snapshot.experiment_read
        jobs = (self._experiment_read_active, self._experiment_read_pending)
        if (read is None or read.status is not SequencePresentationStatus.LOADING
                or any(job is not None and not job[1].is_set()
                       and job[0].live_context_digest != snapshot.context.digest
                       for job in jobs)):
            self._cancel_experiment_read_jobs()

    def _start_pending_experiment_read(self) -> None:
        if self._closing or self._experiment_read_active is not None:
            return
        job = self._experiment_read_pending
        self._experiment_read_pending = None
        if job is None or job[1].is_set():
            self._track_experiment_read_events()
            return
        self._experiment_read_active = job
        self._track_experiment_read_events()
        QThreadPool.globalInstance().start(
            ExperimentReadWorker(job[0], job[1], self._on_experiment_read_completed)
        )

    @Slot(object)
    def _on_experiment_read_completed(self, values: tuple[ExperimentReadCompletion]) -> None:
        completion, = values
        active = self._experiment_read_active
        if active is None or completion.request_id != active[0].request_id:
            return
        self._experiment_read_active = None
        self._track_experiment_read_events()
        if self._closing:
            return
        if completion.request_id == self._experiment_read_request_id:
            snapshot = self._view_model.complete_saved_experiment_read(
                completion.request_id, result=completion.result, error=completion.error,
                cancelled=completion.cancelled or active[1].is_set(),
            )
            if snapshot is not None:
                self._snapshot = snapshot
                self._render(snapshot)
        self._start_pending_experiment_read()

    def _cancel_saved_experiment_read(self) -> None:
        self._cancel_experiment_read_jobs()
        snapshot = self._view_model.cancel_saved_experiment_read()
        if snapshot is not None:
            self._snapshot = snapshot
            self._render(snapshot)

    def _build_compare_presentation(self, parent: QWidget) -> QWidget:
        panel = QWidget(parent)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(6, 6, 6, 6)
        controls = QHBoxLayout()
        self.compare_baseline_label = QLabel(self.tr("Базовый запуск: —"), panel)
        self.compare_baseline_label.setObjectName("sequence_compare_baseline")
        self.compare_baseline_label.setWordWrap(True)
        controls.addWidget(self.compare_baseline_label, 1)
        self.pin_baseline_button = QPushButton(
            self.tr("Закрепить выбранный запуск"),
            panel,
        )
        self.pin_baseline_button.setObjectName("sequence_pin_baseline")
        self.pin_baseline_button.clicked.connect(self._pin_selected_baseline)
        controls.addWidget(self.pin_baseline_button)
        self.clear_baseline_button = QPushButton(self.tr("Снять базовый"), panel)
        self.clear_baseline_button.setObjectName("sequence_clear_baseline")
        self.clear_baseline_button.clicked.connect(self._clear_baseline)
        controls.addWidget(self.clear_baseline_button)
        self.save_experiment_button = QPushButton(
            self.tr("Сохранить эксперимент"),
            panel,
        )
        self.save_experiment_button.setObjectName("sequence_save_experiment")
        self.save_experiment_button.clicked.connect(self._save_current_experiment)
        controls.addWidget(self.save_experiment_button)
        layout.addLayout(controls)

        self.compare_status = QLabel(
            self.tr("Закрепите завершённый запуск как базовый."),
            panel,
        )
        self.compare_status.setObjectName("sequence_compare_status")
        self.compare_status.setAccessibleName(
            self.tr("Состояние сравнения запусков последовательности")
        )
        self.compare_status.setWordWrap(True)
        layout.addWidget(self.compare_status)

        self.experiment_library_status = QLabel(
            self.tr("Хранилище экспериментов не подключено."),
            panel,
        )
        self.experiment_library_status.setObjectName(
            "sequence_experiment_library_status"
        )
        self.experiment_library_status.setAccessibleName(
            self.tr("Состояние экспериментов проекта")
        )
        self.experiment_library_status.setWordWrap(True)
        layout.addWidget(self.experiment_library_status)
        self.experiment_table = QTableWidget(0, 6, panel)
        self.experiment_table.setObjectName("sequence_experiment_table")
        self.experiment_table.setAccessibleName(
            self.tr("Сохранённые исследовательские эксперименты")
        )
        self.experiment_table.setHorizontalHeaderLabels(
            (
                self.tr("Эксперимент"),
                self.tr("Создан"),
                self.tr("Запуски"),
                self.tr("Вход"),
                self.tr("Результат"),
                self.tr("Оценка"),
            )
        )
        self.experiment_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.experiment_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.experiment_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.experiment_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.experiment_table.horizontalHeader().setStretchLastSection(True)
        self.experiment_table.cellDoubleClicked.connect(self._experiment_activated)
        layout.addWidget(self.experiment_table, 1)
        layout.addWidget(self._build_experiment_read_panel(panel))

        self.compare_table = QTableWidget(0, 11, panel)
        self.compare_table.setObjectName("sequence_compare_table")
        self.compare_table.setAccessibleName(self.tr("Сравнение каналов результата"))
        self.compare_table.setHorizontalHeaderLabels(
            (
                self.tr("Результат"),
                self.tr("Состояние"),
                self.tr("Схема"),
                self.tr("Набл. базового"),
                self.tr("Набл. выбранного"),
                self.tr("Δ набл."),
                self.tr("Пусто в базовом"),
                self.tr("Пусто в выбранном"),
                self.tr("Δ пустых"),
                self.tr("Δ объектов"),
                self.tr("Δ средней уверенности"),
            )
        )
        self.compare_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.compare_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.compare_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.compare_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.compare_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.compare_table, 1)

        self.compare_sample_status = QLabel(
            self.tr("Различия значений появятся для выбранного результата."),
            panel,
        )
        self.compare_sample_status.setObjectName("sequence_compare_sample_status")
        self.compare_sample_status.setAccessibleName(
            self.tr("Состояние сравнения выбранных входных данных")
        )
        self.compare_sample_status.setWordWrap(True)
        layout.addWidget(self.compare_sample_status)
        self.compare_sample_table = QTableWidget(0, 6, panel)
        self.compare_sample_table.setObjectName("sequence_compare_sample_table")
        self.compare_sample_table.setAccessibleName(
            self.tr("Различия значений базового и выбранного запусков")
        )
        self.compare_sample_table.setHorizontalHeaderLabels(
            (
                self.tr("Поле"),
                self.tr("Единица"),
                self.tr("Базовое"),
                self.tr("Выбранное"),
                self.tr("Δ"),
                self.tr("Изменено"),
            )
        )
        self.compare_sample_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.compare_sample_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.compare_sample_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.compare_sample_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.compare_sample_table.horizontalHeader().setStretchLastSection(True)
        self.compare_sample_table.itemSelectionChanged.connect(
            self._compare_sample_row_changed
        )
        layout.addWidget(self.compare_sample_table, 1)
        self.compare_sample_plot = SequencePlotView(panel)
        self.compare_sample_plot.setObjectName("sequence_compare_sample_plot")
        self.compare_sample_plot.setAccessibleName(
            self.tr("График различий базового и выбранного запусков")
        )
        self.compare_sample_plot.frame_activated.connect(
            self._activate_typed_output_frame
        )
        layout.addWidget(self.compare_sample_plot, 1)
        return panel

    def _build_result_inventory_presentation(
        self,
        parent: QWidget,
    ) -> QWidget:
        panel = QWidget(parent)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(6, 6, 6, 6)

        def build_section(
            title: str,
            columns: tuple[str, ...],
            object_name: str,
        ) -> tuple[QTableWidget, QLabel]:
            header = QHBoxLayout()
            header.addWidget(QLabel(title, panel))
            summary = QLabel("—", panel)
            summary.setObjectName(f"{object_name}_summary")
            header.addWidget(summary)
            header.addStretch(1)
            layout.addLayout(header)
            table = QTableWidget(0, len(columns), panel)
            table.setObjectName(object_name)
            table.setAccessibleName(title)
            table.setHorizontalHeaderLabels(columns)
            table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
            table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            table.horizontalHeader().setSectionResizeMode(
                QHeaderView.ResizeMode.ResizeToContents
            )
            table.horizontalHeader().setStretchLastSection(True)
            layout.addWidget(table)
            return table, summary

        (
            self.output_inventory_table,
            self.output_inventory_summary,
        ) = build_section(
            self.tr("Каналы результата"),
            (
                self.tr("Результат"),
                self.tr("Наблюдения"),
                self.tr("Пустые"),
                self.tr("Объекты"),
                self.tr("Уверенность"),
            ),
            "sequence_output_inventory",
        )
        (
            self.entity_inventory_table,
            self.entity_inventory_summary,
        ) = build_section(
            self.tr("Объекты"),
            (
                self.tr("Объект"),
                self.tr("Тип"),
                self.tr("Результат"),
                self.tr("Покрытие"),
                self.tr("Состояние"),
                self.tr("Наблюдения"),
            ),
            "sequence_entity_inventory",
        )
        (
            self.issue_inventory_table,
            self.issue_inventory_summary,
        ) = build_section(
            self.tr("Проблемы и оценка качества"),
            (
                self.tr("Уровень"),
                self.tr("Код"),
                self.tr("Количество"),
                self.tr("Последовательность"),
                self.tr("Без кадра"),
                self.tr("Описание"),
            ),
            "sequence_issue_inventory",
        )
        issue_filter = QHBoxLayout()
        issue_filter.addWidget(QLabel(self.tr("Уровень:"), panel))
        self.issue_severity_filter = QComboBox(panel)
        self.issue_severity_filter.setObjectName("sequence_issue_severity_filter")
        for label, value in (
            (self.tr("Все"), ""),
            (self.tr("Неизвестно"), "unknown"),
            (self.tr("Информация"), "info"),
            (self.tr("Предупреждения"), "warning"),
            (self.tr("Ошибки"), "error"),
            (self.tr("Блокирующие"), "blocker"),
        ):
            self.issue_severity_filter.addItem(label, value)
        self.issue_severity_filter.currentIndexChanged.connect(
            self._inventory_issue_filter_changed
        )
        issue_filter.addWidget(self.issue_severity_filter)
        issue_filter.addStretch(1)
        layout.insertLayout(layout.count() - 1, issue_filter)
        for section, table in (
            ("outputs", self.output_inventory_table),
            ("entities", self.entity_inventory_table),
            ("issues", self.issue_inventory_table),
        ):
            table.verticalScrollBar().valueChanged.connect(
                lambda value, name=section, target=table: (
                    self._on_inventory_scrolled(name, target, value)
                )
            )
        self.entity_inventory_table.itemSelectionChanged.connect(
            self._inventory_entity_changed
        )
        self.issue_inventory_table.itemSelectionChanged.connect(
            self._inventory_issue_changed
        )
        return panel

    def _build_inspector(self, parent: QWidget) -> QWidget:
        panel = QWidget(parent)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel(self.tr("Инспектор"), panel))
        self.inspector_form = QFormLayout()
        self.inspector_method = QLabel("—", panel)
        self.inspector_pattern = QLabel("—", panel)
        self.inspector_input = QLabel("—", panel)
        self.inspector_input.setWordWrap(True)
        self.inspector_outputs = QLabel("—", panel)
        self.inspector_outputs.setWordWrap(True)
        self.inspector_availability = QLabel("—", panel)
        self.inspector_availability.setWordWrap(True)
        self.inspector_authoring = QLabel("—", panel)
        self.inspector_authoring.setWordWrap(True)
        self.inspector_run = QLabel("—", panel)
        self.inspector_selection = QLabel("—", panel)
        self.inspector_selection.setWordWrap(True)
        self.inspector_sample = QLabel("—", panel)
        self.inspector_sample.setWordWrap(True)
        self.inspector_transform = QLabel("—", panel)
        self.inspector_transform.setWordWrap(True)
        self.inspector_transform.setAccessibleName(
            self.tr("Выбранное двумерное преобразование")
        )
        self.inspector_pose = QLabel("—", panel)
        self.inspector_pose.setWordWrap(True)
        self.inspector_pose.setAccessibleName(
            self.tr("Выбранное положение камеры в трёхмерном пространстве")
        )
        self.inspector_recipe = QLabel("—", panel)
        self.inspector_recipe.setWordWrap(True)
        self.inspector_execution = QLabel("—", panel)
        self.inspector_execution.setWordWrap(True)
        self.inspector_provenance = QLabel("—", panel)
        self.inspector_provenance.setWordWrap(True)
        self.inspector_form.addRow(self.tr("Операция:"), self.inspector_method)
        self.inspector_form.addRow(self.tr("Тип входа:"), self.inspector_pattern)
        self.inspector_form.addRow(self.tr("Активный вход:"), self.inspector_input)
        self.inspector_form.addRow(self.tr("Результаты:"), self.inspector_outputs)
        self.inspector_form.addRow(
            self.tr("Доступность:"), self.inspector_availability
        )
        self.inspector_form.addRow(self.tr("Настройки:"), self.inspector_authoring)
        self.inspector_form.addRow(self.tr("Запуск:"), self.inspector_run)
        self.inspector_form.addRow(self.tr("Выбор:"), self.inspector_selection)
        self.inspector_form.addRow(self.tr("Выборка:"), self.inspector_sample)
        self.inspector_form.addRow(
            self.tr("Преобразование:"), self.inspector_transform
        )
        self.inspector_form.addRow(self.tr("Положение:"), self.inspector_pose)
        self.inspector_form.addRow(
            self.tr("Набор параметров:"), self.inspector_recipe
        )
        self.inspector_form.addRow(
            self.tr("Выполнение:"), self.inspector_execution
        )
        self.inspector_form.addRow(
            self.tr("Происхождение:"), self.inspector_provenance
        )
        layout.addLayout(self.inspector_form)
        layout.addStretch(1)
        return panel

    def _build_tracking_projection(self, parent: QWidget) -> QGroupBox:
        group = QGroupBox(self.tr("Трекинг: кандидаты и качество"), parent)
        group.setObjectName("sequence_tracking_contribution")
        layout = QVBoxLayout(group)
        self.tracking_summary = QLabel(
            self.tr(
                "Выберите запуск трекинга. Кандидаты загружаются из индекса "
                "результатов без полного сканирования запуска."
            ),
            group,
        )
        self.tracking_summary.setWordWrap(True)
        layout.addWidget(self.tracking_summary)
        self.track_table = QTableWidget(
            0,
            len(TRACKING_WORKSPACE_CONTRIBUTION.inventory_columns),
            group,
        )
        self.track_table.setObjectName("sequence_track_inventory")
        self.track_table.setAccessibleName(
            self.tr("Индексированные треки выбранного запуска")
        )
        self.track_table.setHorizontalHeaderLabels(
            (
                self.tr("Трек"),
                self.tr("Состояние"),
                self.tr("Покрытие"),
                self.tr("Разрывы"),
                self.tr("Проверка"),
            )
        )
        self.track_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.track_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.track_table.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.track_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )
        self.track_table.itemSelectionChanged.connect(self._track_changed)
        layout.addWidget(self.track_table)
        self.tracking_mask_preview_summary = QLabel("", group)
        self.tracking_mask_preview_summary.setWordWrap(True)
        self.tracking_mask_preview_summary.hide()
        layout.addWidget(self.tracking_mask_preview_summary)
        self.tracking_mask_preview_image = QLabel(group)
        self.tracking_mask_preview_image.setMaximumSize(256, 256)
        self.tracking_mask_preview_image.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )
        self.tracking_mask_preview_image.hide()
        layout.addWidget(self.tracking_mask_preview_image)
        commands = QHBoxLayout()
        self.tracking_accept_button = QPushButton(self.tr("Принять"), group)
        self.tracking_accept_button.clicked.connect(self._accept_tracking_selection)
        commands.addWidget(self.tracking_accept_button)
        self.tracking_reject_button = QPushButton(self.tr("Отклонить"), group)
        self.tracking_reject_button.clicked.connect(self._reject_tracking_selection)
        commands.addWidget(self.tracking_reject_button)
        self.tracking_defer_button = QPushButton(self.tr("Отложить"), group)
        self.tracking_defer_button.clicked.connect(self._defer_tracking_selection)
        commands.addWidget(self.tracking_defer_button)
        commands.addStretch(1)
        self.tracking_apply_button = QPushButton(
            self.tr("Проверить и применить…"),
            group,
        )
        self.tracking_apply_button.clicked.connect(
            self._preview_and_apply_tracking_batch
        )
        commands.addWidget(self.tracking_apply_button)
        layout.addLayout(commands)
        identity_commands = QHBoxLayout()
        self.tracking_reassign_button = QPushButton(
            self.tr("Переименовать объект…"),
            group,
        )
        self.tracking_reassign_button.clicked.connect(
            self._preview_and_apply_tracking_reassign
        )
        identity_commands.addWidget(self.tracking_reassign_button)
        self.tracking_merge_button = QPushButton(
            self.tr("Объединить объекты…"),
            group,
        )
        self.tracking_merge_button.clicked.connect(
            self._preview_and_apply_tracking_merge
        )
        identity_commands.addWidget(self.tracking_merge_button)
        self.tracking_split_button = QPushButton(
            self.tr("Разделить объект…"),
            group,
        )
        self.tracking_split_button.clicked.connect(
            self._preview_and_apply_tracking_split
        )
        identity_commands.addWidget(self.tracking_split_button)
        identity_commands.addStretch(1)
        layout.addLayout(identity_commands)
        for button in (
            self.tracking_accept_button,
            self.tracking_reject_button,
            self.tracking_defer_button,
            self.tracking_apply_button,
            self.tracking_reassign_button,
            self.tracking_merge_button,
            self.tracking_split_button,
        ):
            button.setEnabled(False)
        return group

    def _render(self, snapshot: SequenceWorkspaceSnapshot) -> None:
        self._sync_experiment_read_jobs(snapshot)
        self._rendering = True
        try:
            context = snapshot.context
            self._render_scope(context)
            self._sync_canvas_dual_view_control(snapshot)
            self._render_active_input(snapshot)
            self._render_profiles(snapshot)
            self._render_methods(snapshot)
            self._render_runs(snapshot)
            self._render_presentation(snapshot)
            self._render_evidence_handoff(snapshot)
            self._render_result_inventory(snapshot)
            self._render_comparison(snapshot)
            self._render_experiment_read(snapshot.experiment_read)
            self._render_inspector(snapshot)
            tracking_active = (
                snapshot.selected_profile_id
                == TRACKING_WORKSPACE_CONTRIBUTION.profile_id
            )
            self.presentation_tabs.setTabVisible(
                self._tracking_tab_index,
                tracking_active,
            )
            self._render_tracks(snapshot)
            if self._timeline_adapter is not None:
                self._timeline_adapter.apply_snapshot(snapshot)
            canvas_result = None
            if (
                self._canvas_presentation_adapter is not None
                and self._canvas_presentation_enabled
            ):
                canvas_result = self._canvas_presentation_adapter.apply_snapshot(
                    snapshot
                )
            self._render_execution_controls(snapshot)
            messages = list(snapshot.messages)
            method = self._view_model.selected_method
            if method is not None and not method.available:
                messages.append(_method_unavailable_reason(method))
            elif method is not None and method.capability_ready is False:
                messages.append(
                    QCoreApplication.translate("CVMessages", "Настройка CV пока не готова: ")
                    + (
                        ", ".join(method.capability_issue_codes)
                        or "sequence_capability_unavailable"
                    )
                    + "."
                )
            if snapshot.active_input is not None and not snapshot.active_input.complete:
                messages.append(
                    self.tr("Входные данные неполны: {0}.").format(
                        _execution_issue_text(snapshot.active_input.issue_codes)
                        or self.tr("причина не указана")
                    )
                )
            if (
                canvas_result is not None
                and canvas_result.status
                in {"error", "unavailable", "no_geometry"}
                and canvas_result.reason
            ):
                messages.append(
                    QCoreApplication.translate("CVMessages", "Отображение на холсте: ")
                    + (
                        QCoreApplication.translate(
                            "CVMessages",
                            "у результата нет пространственной геометрии; используйте "
                            "вкладку «Результат».",
                        )
                        if canvas_result.status == "no_geometry"
                        else canvas_result.reason
                    )
                )
            if (
                self._canvas_presentation_adapter is not None
                and self._canvas_presentation_adapter.dual_view_enabled
                and self._canvas_presentation_adapter.dual_view_error
            ):
                messages.append(
                    QCoreApplication.translate("CVMessages", "Двойной экран Canvas: ")
                    + self._canvas_presentation_adapter.dual_view_error
                )
            self.status_label.setText(
                " ".join(item for item in messages if item)
                or self.tr("Контекст готов. Выберите запуск или настройте операцию.")
            )
        finally:
            self._rendering = False
        self.snapshot_changed.emit(snapshot)

    def _render_execution_controls(
        self,
        snapshot: SequenceWorkspaceSnapshot,
    ) -> None:
        state = self.workbench_action_state()
        method = self._view_model.selected_method
        self.run_button.setEnabled(state.can_run)
        self.cancel_run_button.setEnabled(state.can_cancel)
        self.run_button.setToolTip(state.run_reason)
        self.cancel_run_button.setToolTip(
            (
                self.tr("Запросить отмену обработки.")
                if state.can_cancel
                else self.tr("Нет активной обработки.")
            )
        )
        # --- Readiness checklist ---
        items: list[ReadinessItem] = []
        if state.running:
            progress = self._run_progress()
            items.append(
                ReadinessItem(
                    ReadinessLevel.PENDING,
                    self.tr("Выполняется обработка: обработано кадров {0} из {1}.").format(*progress)
                    if progress is not None
                    else self.tr("Выполняется обработка последовательности."),
                )
            )
        elif state.can_run:
            items.append(
                ReadinessItem(
                    ReadinessLevel.OK,
                    self.tr("Готово к запуску: {method} · {range} · {configuration}.").format(
                        method=method.display_name if method is not None else self.tr("операция"),
                        range=self._range_phrase(snapshot.context) or self.tr("диапазон не задан"),
                        configuration=(
                            self.tr("параметры по умолчанию")
                            if state.configuration_source == "defaults"
                            else self.tr("подтверждённые настройки")
                        ),
                    ),
                )
            )
        else:
            # Decompose issues into individual checklist items
            run_reason = state.run_reason or ""
            if method is None:
                items.append(
                    ReadinessItem(
                        ReadinessLevel.ERROR,
                        QCoreApplication.translate(
                            "CVMessages",
                            "Операция не выбрана — выберите профиль и операцию выше.",
                        ),
                        action_hint="select_method",
                    )
                )
            else:
                items.append(
                    ReadinessItem(
                        ReadinessLevel.OK,
                        QCoreApplication.translate(
                            "CVMessages",
                            "Операция: {display_name}",
                        ).format(display_name=method.display_name),
                    )
                )
                if not method.available:
                    items.append(
                        ReadinessItem(
                            ReadinessLevel.ERROR,
                            QCoreApplication.translate(
                                "CVMessages",
                                "Операция недоступна: {method_unavailable_reason}",
                            ).format(
                                method_unavailable_reason=_method_unavailable_reason(method) or QCoreApplication.translate(
                                "CVMessages",
                                "неизвестная причина",
                            ),
                            ),
                        )
                    )
                if method.available and method.requires_seed_bbox and method.capability_ready is not True:
                    items.append(
                        ReadinessItem(
                            ReadinessLevel.ERROR,
                            QCoreApplication.translate(
                                "CVMessages",
                                "Нужна исходная рамка на опорном кадре. Нарисуйте рамку и "
                                "подтвердите её в параметрах операции.",
                            ),
                            action_hint="configure_method",
                        )
                    )
                if method.available and method.authoring_revision:
                    if method.capability_ready is False:
                        cap_issues = (
                            _execution_issue_text(method.capability_issue_codes)
                            or QCoreApplication.translate("CVMessages", "причина не указана")
                        )
                        items.append(
                            ReadinessItem(
                                ReadinessLevel.ERROR,
                                QCoreApplication.translate(
                                    "CVMessages",
                                    "Настройки операции не готовы: {cap_issues}.",
                                ).format(cap_issues=cap_issues),
                                action_hint="configure_method",
                            )
                        )
                    else:
                        items.append(
                            ReadinessItem(
                                ReadinessLevel.OK,
                                QCoreApplication.translate(
                                    "CVMessages",
                                    "Настройки операции подтверждены.",
                                ),
                            )
                        )
                elif method.available and method.default_execution_supported:
                    items.append(
                        ReadinessItem(
                            ReadinessLevel.OK,
                            QCoreApplication.translate(
                                "CVMessages",
                                "Операция может работать с параметрами по умолчанию.",
                            ),
                        )
                    )
                elif method.available and method.default_execution_issue_codes:
                    issue_text = _execution_issue_text(
                        method.default_execution_issue_codes
                    )
                    items.append(
                        ReadinessItem(
                            ReadinessLevel.WARNING,
                            QCoreApplication.translate(
                                "CVMessages",
                                "Требуется настройка: {issue_text}",
                            ).format(issue_text=issue_text),
                            action_hint="configure_method",
                        )
                    )
            # Scope
            scope = snapshot.context.scope
            if scope is not None:
                items.append(
                    ReadinessItem(
                        ReadinessLevel.OK,
                        self.tr("Диапазон: {0}.").format(self._range_phrase(snapshot.context)),
                    )
                )
            else:
                items.append(
                    ReadinessItem(
                        ReadinessLevel.ERROR,
                        QCoreApplication.translate(
                            "CVMessages",
                            "Диапазон не задан — откройте источник кадров.",
                        ),
                        action_hint="select_range",
                    )
                )
            # Active input
            active = snapshot.active_input
            if active is not None and active.complete:
                items.append(
                    ReadinessItem(
                        ReadinessLevel.OK,
                        QCoreApplication.translate(
                            "CVMessages",
                            "Входные данные: {summary}",
                        ).format(summary=active.summary),
                    )
                )
            elif active is not None:
                issues = (
                    _execution_issue_text(active.issue_codes)
                    or ", ".join(active.issue_codes)
                    or QCoreApplication.translate("CVMessages", "причина не указана")
                )
                movable = self._pair_anchor_fix(active)
                items.append(
                    ReadinessItem(
                        ReadinessLevel.WARNING,
                        self.tr("Входные данные неполны: {0}.").format(issues)
                        + (
                            " " + self.tr("Нажмите, чтобы перейти к кадру {0}.").format(movable + 1)
                            if movable is not None
                            else ""
                        ),
                        action_hint="next_input" if movable is not None else "select_range",
                    )
                )
            else:
                items.append(
                    ReadinessItem(
                        ReadinessLevel.ERROR,
                        QCoreApplication.translate("CVMessages", "Входные данные недоступны."),
                        action_hint="select_range",
                    )
                )
            # Preserve strict adapter diagnostics that cannot be inferred from
            # the projected method card (stale binding, changed range, etc.).
            if (run_reason and run_reason not in {item.text for item in items}
                    and (method is None or method.available
                         or _method_unavailable_reason(method) not in run_reason)):
                items.append(
                    ReadinessItem(
                        ReadinessLevel.ERROR,
                        run_reason,
                        action_hint=("configure_method" if method is not None and method.available else ""),
                    )
                )
        self.readiness_checklist.set_items(tuple(items))
        self.action_state_changed.emit()

    def _render_scope(self, context: SequenceContext) -> None:
        if context.scope is None:
            self.scope_label.setText(self.tr("Диапазон: нет кадров"))
            self.scope_label.setToolTip(
                self.tr('Проект: {0}\nИсточник: нет кадров').format(context.project_ref)
            )
            return
        self.scope_label.setText(
            self.tr("Диапазон: {range} из {total} · опорный кадр {anchor}").format(
                range=self._range_phrase(context),
                total=context.source_frame_count,
                anchor=context.scope.anchor_frame + 1,
            )
        )
        self.scope_label.setToolTip(
            self.tr('Проект: {0}\nИсточник: {1} кадров · {2} · версия {3}').format(context.project_ref, context.source_frame_count, context.timeline_id, context.timeline_revision)
            + "\n"
            + (
                self.tr("Без выделения на таймлайне обрабатывается весь таймлайн, "
                        "включая кадры, добавленные позже.")
                if self._scope_follows_source
                else self.tr("Обрабатывается выделенный интервал таймлайна. "
                             "Снимите выделение, чтобы вернуть весь таймлайн.")
            )
        )

    def _render_active_input(
        self,
        snapshot: SequenceWorkspaceSnapshot,
    ) -> None:
        active = snapshot.active_input
        if active is None:
            self.active_input_label.setText(self.tr("Входные данные: —"))
            self.active_input_label.setToolTip("")
            self.input_previous_button.setEnabled(False)
            self.input_next_button.setEnabled(False)
            return
        state = QCoreApplication.translate("CVMessages", "готово") if active.complete else QCoreApplication.translate("CVMessages", "неполно")
        self.active_input_label.setText(
            self.tr('Входные данные: {0} · {1}').format(_localized_input_summary(active.summary), state)
        )
        self.active_input_label.setToolTip(
            "\n".join(active.issue_codes)
            or (
                self.tr('Граница: {0}; Минимум выборок: {1}').format(active.policy.boundary_policy.value, active.policy.minimum_samples)
            )
        )
        self.input_previous_button.setEnabled(active.previous_anchor_frame is not None)
        self.input_next_button.setEnabled(active.next_anchor_frame is not None)

    def _render_profiles(self, snapshot: SequenceWorkspaceSnapshot) -> None:
        self.profile_box.blockSignals(True)
        try:
            self.profile_box.clear()
            selected_index = -1
            for index, profile in enumerate(snapshot.profiles):
                self.profile_box.addItem(profile.display_name, profile.profile_id)
                unavailable = tuple(
                    item for item in profile.input_capabilities if not item.available
                )
                self.profile_box.setItemData(
                    index,
                    (
                        "\n".join(
                            (
                                QCoreApplication.translate(
                                    "CVMessages",
                                    "{value}: недоступно ({issue_code}; источник={owner}) "
                                    "— {reason}",
                                ).format(
                                    value=item.input_pattern.value,
                                    issue_code=item.issue_code,
                                    owner=item.owner,
                                    reason=item.reason,
                                )
                            )
                            for item in unavailable
                        )
                        or QCoreApplication.translate(
                            "CVMessages",
                            "Все входные данные профиля доступны.",
                        )
                    ),
                    Qt.ItemDataRole.ToolTipRole,
                )
                if profile.profile_id == snapshot.selected_profile_id:
                    selected_index = index
            self.profile_box.setCurrentIndex(selected_index)
        finally:
            self.profile_box.blockSignals(False)

    def _render_methods(self, snapshot: SequenceWorkspaceSnapshot) -> None:
        self.method_list.blockSignals(True)
        try:
            existing_ids = tuple(
                self.method_list.item(row).data(Qt.ItemDataRole.UserRole)
                for row in range(self.method_list.count())
            )
            inventory_changed = existing_ids != tuple(method.provider_id for method in snapshot.methods)
            if inventory_changed:
                self.method_list.clear()
            # A selection render runs inside Qt's mouse-press dispatch. Keep
            # existing items alive so the release selects the same model index.
            selected_row = -1
            for row, method in enumerate(snapshot.methods):
                if not method.available:
                    marker = QCoreApplication.translate("CVMessages", "Недоступно · ")
                elif "sequence_camera_calibration_required" in (
                    method.capability_issue_codes
                    or method.default_execution_issue_codes
                ):
                    marker = QCoreApplication.translate("CVMessages", "Нужна калибровка · ")
                elif method.capability_ready is False:
                    marker = QCoreApplication.translate("CVMessages", "Требует настройки · ")
                elif method.requires_seed_bbox and method.capability_ready is not True:
                    marker = QCoreApplication.translate("CVMessages", "Нужна исходная рамка · ")
                elif (
                    method.capability_ready is True
                    or method.default_execution_supported
                ):
                    marker = QCoreApplication.translate("CVMessages", "Готов · ")
                else:
                    marker = QCoreApplication.translate("CVMessages", "Требует настройки · ")
                authored = (
                    QCoreApplication.translate(
                        "CVMessages",
                        " · настройки {authoring_revision}",
                    ).format(authoring_revision=method.authoring_revision)
                    if method.authoring_revision
                    else ""
                )
                label = f"{marker}{method.display_name}{authored}"
                item = QListWidgetItem(label) if inventory_changed else self.method_list.item(row)
                item.setText(label)
                item.setData(Qt.ItemDataRole.UserRole, method.provider_id)
                item.setData(Qt.ItemDataRole.ForegroundRole, None)
                item.setToolTip("")
                if not method.available or method.capability_ready is False:
                    item.setForeground(QColor("#8a5a44"))
                    item.setToolTip(
                        _method_unavailable_reason(method)
                        or _execution_issue_text(method.capability_issue_codes)
                    )
                elif method.requires_seed_bbox and method.capability_ready is not True:
                    item.setForeground(QColor("#8a5a44"))
                    item.setToolTip(
                        self.tr("Для запуска нужна исходная рамка на опорном кадре. "
                        "Выбор операции открывает её настройки.")
                    )
                elif method.recipe_digest:
                    item.setToolTip(
                        self.tr('Настройки подтверждены. набор параметров {0}; версия параметров {1}.').format(method.recipe_digest, method.parameter_revision)
                    )
                elif method.default_execution_supported:
                    item.setToolTip(
                        self.tr("Операцию можно запустить с объявленными параметрами "
                        "по умолчанию; выбор также открывает настройки.")
                    )
                elif method.default_execution_issue_codes:
                    item.setForeground(QColor("#8a5a44"))
                    item.setToolTip(
                        _execution_issue_text(method.default_execution_issue_codes)
                    )
                else:
                    item.setForeground(QColor("#8a5a44"))
                    item.setToolTip(
                        self.tr("Перед запуском подтвердите параметры во встроенной "
                        "панели под списком операций.")
                    )
                if inventory_changed:
                    self.method_list.addItem(item)
                if method.provider_id == snapshot.selected_provider_id:
                    selected_row = row
            self.method_list.setCurrentRow(selected_row)
        finally:
            self.method_list.blockSignals(False)

    def _render_runs(self, snapshot: SequenceWorkspaceSnapshot) -> None:
        self.run_table.blockSignals(True)
        try:
            self.run_table.setRowCount(len(snapshot.runs))
            selected_row = -1
            for row, run in enumerate(snapshot.runs):
                baseline = bool(
                    snapshot.baseline_ref is not None
                    and snapshot.baseline_ref.run_id == run.run_id
                )
                status_text = {
                    "pending": QCoreApplication.translate("CVMessages", "ожидает"),
                    "running": QCoreApplication.translate("CVMessages", "выполняется"),
                    "completed": QCoreApplication.translate("CVMessages", "завершён"),
                    "failed": QCoreApplication.translate("CVMessages", "ошибка"),
                    "cancelled": QCoreApplication.translate("CVMessages", "отменён"),
                }.get(run.status, run.status)
                values = (
                    f"★ {run.run_id}" if baseline else run.run_id,
                    run.processor_id,
                    status_text + (QCoreApplication.translate("CVMessages", " · устарел") if run.stale else ""),
                    run.coverage_text,
                    str(run.issue_count),
                )
                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    if column == 0:
                        item.setData(Qt.ItemDataRole.UserRole, run.run_id)
                    self.run_table.setItem(row, column, item)
                if run.run_id == snapshot.selected_run_id:
                    selected_row = row
            if selected_row >= 0:
                self.run_table.selectRow(selected_row)
        finally:
            self.run_table.blockSignals(False)
        detail = snapshot.selected_run_detail
        terminal = bool(
            detail is not None
            and detail.status in {"completed", "partial", "cancelled", "failed"}
        )
        self.open_runtime_button.setEnabled(terminal)
        self.open_runtime_button.setToolTip(
            (
                self.tr(
                    "Открыть сохранённый запуск в окне «Запуск и проверка» для просмотра."
                )
                if terminal
                else self.tr("Выберите завершённый committed run.")
            )
        )

    def _render_comparison(
        self,
        snapshot: SequenceWorkspaceSnapshot,
    ) -> None:
        baseline_ref = snapshot.baseline_ref
        comparison = snapshot.comparison
        self._render_experiment_library(snapshot)
        self.pin_baseline_button.setEnabled(
            bool(
                snapshot.selected_run_detail is not None
                and snapshot.selected_run_detail.status == "completed"
                and not snapshot.selected_run_detail.stale
            )
        )
        self.clear_baseline_button.setEnabled(baseline_ref is not None)
        self.compare_baseline_label.setText(
            (
                self.tr('Базовый запуск: {0} · вход {1}…').format(baseline_ref.run_id, baseline_ref.input_snapshot_hash[:12])
                if baseline_ref is not None
                else self.tr("Базовый запуск: —")
            )
        )
        self.compare_table.setRowCount(0)
        self._render_sample_comparison(snapshot.sample_comparison)
        if comparison is None:
            self.compare_status.setText(
                self.tr("Закрепите завершённый запуск как базовый и выберите "
                "запуск для сравнения.")
            )
            return
        issues = ", ".join(comparison.issue_codes)
        recipe_relation = (
            self.tr("одинаковые параметры")
            if (
                comparison.baseline_recipe_hash
                and comparison.baseline_recipe_hash == comparison.candidate_recipe_hash
            )
            else self.tr("разные параметры")
        )
        implementation_relation = (
            self.tr("одинаковая реализация")
            if (
                comparison.baseline_implementation_id
                and comparison.baseline_implementation_id
                == comparison.candidate_implementation_id
            )
            else self.tr("разные реализации")
        )
        self.compare_status.setText(
            self.tr('{0} · исследовательское сравнение · базовый {1} ({2}) → выбранный {3} ({4}) · {5} · {6} · {7}').format(_PRESENTATION_STATUS_TEXT.get(comparison.status.value, comparison.status.value), comparison.baseline_ref.run_id, comparison.baseline_status or '—', comparison.candidate_run_id, comparison.candidate_status or '—', self.tr('одинаковый вход') if comparison.input_compatible else self.tr('входы не совпадают'), recipe_relation, implementation_relation)
            + (f"\n{comparison.message}" if comparison.message else "")
            + (self.tr('\nПроблемы: {0}').format(issues) if issues else "")
        )
        self.compare_table.setRowCount(len(comparison.output_rows))
        for row_index, row in enumerate(comparison.output_rows):
            baseline = row.baseline
            candidate = row.candidate
            row_issues = ", ".join(row.issue_codes)
            schema_text = (
                row.baseline_schema_version
                if (
                    row.schema_compatible
                    and row.baseline_schema_version == row.candidate_schema_version
                )
                else (
                    f"{row.baseline_schema_version or '—'} → "
                    f"{row.candidate_schema_version or '—'}"
                )
            )
            values = (
                row.output_kind,
                (
                    f"{_PRESENTATION_STATUS_TEXT.get(row.status.value, row.status.value)} · {row_issues}"
                    if row_issues
                    else _PRESENTATION_STATUS_TEXT.get(
                        row.status.value,
                        row.status.value,
                    )
                ),
                schema_text,
                baseline.observation_count if baseline is not None else None,
                candidate.observation_count if candidate is not None else None,
                row.observation_delta,
                baseline.empty_count if baseline is not None else None,
                candidate.empty_count if candidate is not None else None,
                row.empty_delta,
                row.entity_delta,
                row.mean_confidence_delta,
            )
            for column_index, value in enumerate(values):
                item = QTableWidgetItem(self._format_output_value(value))
                if column_index == 0:
                    item.setData(
                        Qt.ItemDataRole.UserRole,
                        row.output_kind,
                    )
                self.compare_table.setItem(
                    row_index,
                    column_index,
                    item,
                )

    def _render_experiment_library(
        self,
        snapshot: SequenceWorkspaceSnapshot,
    ) -> None:
        library = snapshot.experiment_library
        self.save_experiment_button.setEnabled(
            self._view_model.experiment_save_eligible
        )
        self.experiment_table.blockSignals(True)
        try:
            self.experiment_table.setRowCount(0)
            if library is None:
                self.experiment_library_status.setText(
                    self.tr("Хранилище экспериментов не подключено.")
                )
                return
            issues = ", ".join(library.issue_codes)
            self.experiment_library_status.setText(
                f"{library.status.value} · {library.message}"
                + (self.tr("\nпроблемы: {issues}").format(issues=issues) if issues else "")
            )
            experiments = tuple(reversed(library.experiments))
            qualification_by_experiment = {
                item.experiment_id: item for item in snapshot.qualification_records
            }
            self.experiment_table.setRowCount(len(experiments))
            for row_index, manifest in enumerate(experiments):
                selected = manifest.selected_input
                output = next(
                    item
                    for item in manifest.output_contracts
                    if item.output_kind == selected.output_kind
                )
                qualification = qualification_by_experiment.get(manifest.experiment_id)
                if qualification is None:
                    qualification_value = manifest.qualification_status + (
                        f" · {manifest.evaluation_protocol_ref}"
                        if manifest.evaluation_protocol_ref
                        else ""
                    )
                else:
                    qualification_value = " · ".join(
                        item
                        for item in (
                            qualification.status.value,
                            qualification.evaluation_state or "—",
                            qualification.decision or "—",
                            qualification.validity_state or "—",
                        )
                        if item
                    )
                    scope_refs = tuple(
                        item
                        for item in (
                            qualification.environment_profile_ref,
                            qualification.environment_qualification_ref,
                            qualification.threshold_profile_ref,
                        )
                        if item
                    )
                    if scope_refs:
                        qualification_value += " · scope: " + " / ".join(scope_refs)
                    metric_summary = self._format_qualification_metrics(
                        qualification.metric_observations
                    )
                    if metric_summary:
                        qualification_value += " · metrics: " + metric_summary
                    if qualification.issue_codes:
                        qualification_value += " · issues: " + ", ".join(
                            qualification.issue_codes
                        )
                values = (
                    manifest.experiment_id[:20] + "…",
                    manifest.created_at,
                    (f"{manifest.baseline.run_id} → " f"{manifest.candidate.run_id}"),
                    (
                        f"{_SELECTION_KIND_TEXT.get(selected.input_kind, selected.input_kind)} "
                        f"{selected.start_frame}–{selected.end_frame} "
                        f"@ {selected.anchor_frame}"
                    ),
                    (
                        f"{selected.output_kind} · {selected.view_kind} · "
                        f"{output.schema_version}"
                    ),
                    qualification_value,
                )
                for column_index, value in enumerate(values):
                    item = QTableWidgetItem(str(value))
                    if column_index == 0:
                        item.setData(
                            Qt.ItemDataRole.UserRole,
                            manifest.experiment_id,
                        )
                        item.setToolTip(manifest.experiment_id)
                    elif column_index == 5 and qualification is not None:
                        item.setToolTip(
                            "\n".join(
                                detail
                                for detail in (
                                    qualification.message,
                                    qualification.record_ref,
                                    qualification.environment_profile_ref,
                                    (qualification.environment_qualification_ref),
                                    qualification.threshold_profile_ref,
                                    (
                                        (
                                            "metrics: "
                                            + self._format_qualification_metrics(
                                                qualification.metric_observations
                                            )
                                        )
                                        if qualification.metric_observations
                                        else ""
                                    ),
                                )
                                if detail
                            )
                        )
                    self.experiment_table.setItem(
                        row_index,
                        column_index,
                        item,
                    )
        finally:
            self.experiment_table.blockSignals(False)

    def _render_sample_comparison(
        self,
        comparison: SequenceSampleComparison | None,
    ) -> None:
        table = self.compare_sample_table
        table.blockSignals(True)
        try:
            table.setRowCount(0)
            self.compare_sample_plot.set_series(())
            if comparison is None:
                self.compare_sample_status.setText(
                    self.tr("Различия по отдельным значениям появятся после выбора "
                    "базового и сравниваемого запусков.")
                )
                table.setVisible(False)
                self.compare_sample_plot.setVisible(False)
                return
            issues = ", ".join(comparison.issue_codes)
            status_value = comparison.status.value
            view_value = comparison.view_kind.value
            self.compare_sample_status.setText(
                self.tr('{0} · исследовательское сравнение · {1} · {2} · вход {3} {4}–{5} · опорный кадр {6}').format(_PRESENTATION_STATUS_TEXT.get(status_value, status_value), _OUTPUT_VIEW_TEXT.get(view_value, view_value), comparison.output_kind, comparison.input_kind, comparison.input_start_frame, comparison.input_end_frame, comparison.anchor_frame)
                + (f"\n{comparison.message}" if comparison.message else "")
                + (self.tr('\nКоды диагностики: {0}').format(issues) if issues else "")
            )
            if status_value in {"failed", "unavailable", "stale", "empty"}:
                self.compare_sample_status.setText(
                    self.compare_sample_status.text()
                    + self.tr("\nДанные сравнения получены, но их нельзя отобразить "
                    "в текущей схеме.")
                )
                table.setVisible(False)
                self.compare_sample_plot.setVisible(False)
                return
            if comparison.view_kind in {
                SequenceOutputViewKind.TABLE, SequenceOutputViewKind.PLOT,
            }:
                table.setVisible(True)
                table.setRowCount(len(comparison.values))
                for row_index, value in enumerate(comparison.values):
                    formatted_values = tuple(
                        self.tr("да") if scalar is True else self.tr("нет") if scalar is False
                        else self._format_output_value(scalar)
                        for scalar in (value.baseline_value, value.candidate_value, value.delta)
                    )
                    values = (
                        value.column.label,
                        value.column.unit or "—",
                        *formatted_values,
                        self.tr("да") if value.changed else self.tr("нет"),
                    )
                    for column_index, text in enumerate(values):
                        item = QTableWidgetItem(text)
                        if column_index == 0:
                            item.setData(
                                Qt.ItemDataRole.UserRole,
                                comparison.anchor_frame,
                            )
                        table.setItem(
                            row_index,
                            column_index,
                            item,
                        )
                show_plot = comparison.view_kind is SequenceOutputViewKind.PLOT
                self.compare_sample_plot.setVisible(show_plot)
                if show_plot:
                    self.compare_sample_plot.set_series(comparison.delta_series)
                return
            table.setVisible(False)
            self.compare_sample_plot.setVisible(False)
        finally:
            table.blockSignals(False)

    def _render_inspector(self, snapshot: SequenceWorkspaceSnapshot) -> None:
        method = self._view_model.selected_method
        active_input = snapshot.active_input
        self.inspector_input.setText(
            (
                _localized_input_summary(active_input.summary)
                + (
                    "\n" + ", ".join(active_input.issue_codes)
                    if active_input.issue_codes
                    else ""
                )
            )
            if active_input is not None
            else "—"
        )
        if method is None:
            self.inspector_method.setText("—")
            self.inspector_pattern.setText("—")
            self.inspector_outputs.setText("—")
            self.inspector_availability.setText(self.tr("В профиле нет операции"))
            self.inspector_authoring.setText("—")
        else:
            self.inspector_method.setText(
                f"{method.display_name}\n{method.provider_id}"
            )
            self.inspector_pattern.setText(method.input_pattern.value)
            self.inspector_outputs.setText(", ".join(method.output_kinds) or "—")
            self.inspector_availability.setText(
                self.tr("Доступен")
                if method.available
                else _method_unavailable_reason(method) or self.tr("Недоступен")
            )
            if not method.authoring_revision:
                if method.default_execution_supported:
                    self.inspector_authoring.setText(
                        self.tr("Не требуется: доступны параметры по умолчанию")
                    )
                elif method.default_execution_issue_codes:
                    self.inspector_authoring.setText(
                        self.tr("Требуется настройка: ")
                        + _execution_issue_text(method.default_execution_issue_codes)
                    )
                else:
                    self.inspector_authoring.setText(self.tr("Настройки ещё не созданы"))
            else:
                readiness = (
                    QCoreApplication.translate("CVMessages", "готово")
                    if method.capability_ready is not False
                    else (
                        _execution_issue_text(method.capability_issue_codes)
                        or QCoreApplication.translate("CVMessages", "недоступно")
                    )
                )
                self.inspector_authoring.setText(
                    self.tr('настройки {0} · параметры {1} · {2}\n{3}').format(method.authoring_revision, method.parameter_revision, readiness, method.recipe_digest)
                )
        self.inspector_run.setText(snapshot.selected_run_id or "—")
        selection = snapshot.selection
        if selection is None:
            self.inspector_selection.setText("—")
        else:
            parts = [
                _SELECTION_KIND_TEXT.get(
                    selection.focused_kind,
                    selection.focused_kind,
                )
            ]
            if selection.timeline_frame_index >= 0:
                parts.append(QCoreApplication.translate(
                    "CVMessages",
                    "кадр {timeline_frame_index}",
                ).format(timeline_frame_index=selection.timeline_frame_index))
            if selection.sequence_number >= 0:
                parts.append(f"№ {selection.sequence_number}")
            if selection.output_kind:
                parts.append(selection.output_kind)
            if selection.entity_ref:
                parts.append(selection.entity_ref)
            if selection.issue_code:
                parts.append(selection.issue_code)
            self.inspector_selection.setText(
                " · ".join(parts) + self.tr('\nверсия {0}').format(selection.revision)
            )
        presentation = snapshot.presentation
        if presentation is None:
            self.inspector_sample.setText("—")
            self.inspector_transform.setText("—")
            self.inspector_pose.setText("—")
        else:
            observation_count = len(presentation.active_observations)
            self.inspector_sample.setText(
                self.tr('{0} · кадр {1} · наблюдений: {2}').format(_PRESENTATION_STATUS_TEXT.get(presentation.status.value, presentation.status.value), presentation.anchor_frame, observation_count)
                + (f"\n{presentation.message}" if presentation.message else "")
            )
            output = presentation.output_presentation
            transform = output.transform_2d if output is not None else None
            if transform is not None:
                self.inspector_transform.setText(self._format_transform_2d(transform))
            elif output is not None and output.transform_2d_expected:
                issues = ", ".join(output.issue_codes)
                self.inspector_transform.setText(
                    f"{output.status.value}" + (f" · {issues}" if issues else "")
                )
            else:
                self.inspector_transform.setText("—")
            pose = output.pose_3d if output is not None else None
            if pose is not None:
                self.inspector_pose.setText(self._format_pose_3d(pose))
            elif output is not None and output.pose_3d_expected:
                issues = ", ".join(output.issue_codes)
                self.inspector_pose.setText(
                    f"{output.status.value}" + (f" · {issues}" if issues else "")
                )
            else:
                self.inspector_pose.setText("—")
        detail = snapshot.selected_run_detail
        if detail is None:
            self.inspector_recipe.setText("—")
            self.inspector_execution.setText("—")
            self.inspector_provenance.setText("—")
        else:
            self.inspector_recipe.setText(
                (detail.recipe_hash or self.tr("идентификатор набора параметров отсутствует"))
                + (
                    self.tr('\nподтверждённые настройки: {0}').format(detail.authored_recipe_digest)
                    if detail.authored_recipe_digest
                    else ""
                )
            )
            self.inspector_execution.setText(
                self.tr('{0} · версия параметров {1}').format(detail.execution_scope or '—', detail.parameter_revision)
                + (
                    self.tr(' · возможности {0}').format(self.tr('готовы') if detail.capability_ready else self.tr('заблокированы'))
                    if detail.capability_ready is not None
                    else ""
                )
            )
            provenance = " · ".join(
                item for item in (detail.implementation_id, detail.runtime_id) if item
            )
            self.inspector_provenance.setText(provenance or "—")

    @staticmethod
    def _format_transform_2d(
        transform: SequenceTransform2DSample,
    ) -> str:
        matrix = " ".join(
            "[" + ", ".join(f"{value:.6g}" for value in row) + "]"
            for row in transform.matrix
        )
        source_frame = (
            str(transform.source_frame_ordinal)
            if transform.source_frame_ordinal is not None
            else "—"
        )
        target_frame = (
            str(transform.target_frame_ordinal)
            if transform.target_frame_ordinal is not None
            else "—"
        )
        quality = (
            QCoreApplication.translate(
                "CVMessages",
                "соответствий {inlier_count}/{sample_count}",
            ).format(inlier_count=transform.inlier_count, sample_count=transform.sample_count)
            + (
                QCoreApplication.translate(
                    "CVMessages",
                    " · ошибка {residual:.6g}",
                ).format(residual=transform.residual)
                if transform.residual is not None
                else ""
            )
            + (
                QCoreApplication.translate(
                    "CVMessages",
                    " · перекрытие {overlap_ratio:.6g}",
                ).format(overlap_ratio=transform.overlap_ratio)
                if transform.overlap_ratio is not None
                else ""
            )
        )
        return (
            QCoreApplication.translate(
                "CVMessages",
                "{transform_kind} · {model} · {value}\n"
                "{direction} · {source_space} → {target_space} · {frame_convention}\n"
                "кадры {source_frame} → {target_frame} · смещение {translation_unit} · "
                "вращение {rotation_unit}\n"
                "t=({translation_x:.6g}, {translation_y:.6g}) · θ={rotation_radians:.6g} · "
                "масштаб={scale:.6g}\n"
                "{matrix}\n"
                "{quality}",
            ).format(
                transform_kind=transform.transform_kind,
                model=transform.model,
                value=QCoreApplication.translate("CVMessages", "корректно") if transform.valid else QCoreApplication.translate(
                "CVMessages",
                "некорректно",
            ),
                direction=transform.direction,
                source_space=transform.source_space,
                target_space=transform.target_space,
                frame_convention=transform.frame_convention,
                source_frame=source_frame,
                target_frame=target_frame,
                translation_unit=transform.translation_unit,
                rotation_unit=transform.rotation_unit,
                translation_x=transform.translation_x,
                translation_y=transform.translation_y,
                rotation_radians=transform.rotation_radians,
                scale=transform.scale,
                matrix=matrix,
                quality=quality,
            )
        )

    @staticmethod
    def _format_pose_3d(pose: SequencePose3DSample) -> str:
        matrix = " ".join(
            "[" + ", ".join(f"{value:.6g}" for value in row) + "]"
            for row in pose.matrix
        )
        source_frame = (
            str(pose.source_frame_ordinal)
            if pose.source_frame_ordinal is not None
            else "—"
        )
        target_frame = (
            str(pose.target_frame_ordinal)
            if pose.target_frame_ordinal is not None
            else "—"
        )
        residual = QCoreApplication.translate(
            "CVMessages",
            " · ошибка {residual:.6g}",
        ).format(residual=pose.residual) if pose.residual is not None else ""
        return (
            QCoreApplication.translate(
                "CVMessages",
                "{pose_kind} · {value}\n"
                "{direction} · {source_space} → {target_space}\n"
                "{frame_convention} · кадры {source_frame} → {target_frame}\n"
                "t=({translation_x:.6g}, {translation_y:.6g}, {translation_z:.6g}) "
                "{translation_unit} · вращение {rotation_unit}\n"
                "масштаб {scale_status}\n"
                "калибровка {calibration_ref}\n"
                "{matrix}\n"
                "соответствий {inlier_count}/{sample_count}{residual}",
            ).format(
                pose_kind=pose.pose_kind,
                value=QCoreApplication.translate("CVMessages", "корректно") if pose.valid else QCoreApplication.translate(
                "CVMessages",
                "некорректно",
            ),
                direction=pose.direction,
                source_space=pose.source_space,
                target_space=pose.target_space,
                frame_convention=pose.frame_convention,
                source_frame=source_frame,
                target_frame=target_frame,
                translation_x=pose.translation_x,
                translation_y=pose.translation_y,
                translation_z=pose.translation_z,
                translation_unit=pose.translation_unit,
                rotation_unit=pose.rotation_unit,
                scale_status=pose.scale_status,
                calibration_ref=pose.calibration_ref,
                matrix=matrix,
                inlier_count=pose.inlier_count,
                sample_count=pose.sample_count,
                residual=residual,
            )
        )

    @staticmethod
    def _format_qualification_metrics(
        observations: tuple[SequenceQualificationMetricObservation, ...],
    ) -> str:
        normalized = tuple(observations)
        if not normalized:
            return ""
        rendered = "; ".join(
            (
                f"{item.metric_ref}={item.value:.6g} {item.unit} "
                f"({item.decision}, n={item.sample_count})"
            )
            for item in normalized[:8]
        )
        remaining = len(normalized) - min(len(normalized), 8)
        return rendered + (QCoreApplication.translate(
            "CVMessages",
            "; ещё {remaining}",
        ).format(remaining=remaining) if remaining else "")

    def _render_presentation(
        self,
        snapshot: SequenceWorkspaceSnapshot,
    ) -> None:
        presentation = snapshot.presentation
        self.result_viewport_table.blockSignals(True)
        self.result_observation_table.blockSignals(True)
        try:
            if presentation is None:
                self.result_status.setText(
                    self.tr("Выберите завершённый запуск, чтобы увидеть результат.")
                )
                self.result_viewport_table.setRowCount(0)
                self.result_observation_table.setRowCount(0)
                self._render_output_presentation(None)
                return
            status_text = QCoreApplication.translate(
                "CVMessages",
                "{get} · запуск {run_id}",
            ).format(
                get=_PRESENTATION_STATUS_TEXT.get(presentation.status.value, presentation.status.value),
                run_id=presentation.run_id,
            ) + (
                QCoreApplication.translate(
                    "CVMessages",
                    " · состояние {run_status}",
                ).format(run_status=presentation.run_status)
                if presentation.run_status
                else ""
            ) + (
                QCoreApplication.translate("CVMessages", " · данные прорежены") if presentation.downsampled else ""
            ) + (
                QCoreApplication.translate("CVMessages", " · показана часть диапазона") if presentation.viewport_clipped else ""
            )
            self.result_status.setText(
                status_text
                + (f"\n{presentation.message}" if presentation.message else "")
            )
            self._render_output_presentation(presentation.output_presentation)
            self.result_viewport_table.setRowCount(len(presentation.timeline_points))
            selected_frame = (
                snapshot.selection.timeline_frame_index
                if snapshot.selection is not None
                else presentation.anchor_frame
            )
            selected_viewport_row = -1
            for row, point in enumerate(presentation.timeline_points):
                values = (
                    str(point.timeline_frame_index),
                    str(point.sequence_number),
                    str(point.observation_count),
                    ", ".join(point.output_kinds) or "—",
                    ", ".join(point.issue_codes) or "—",
                )
                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    if column == 0:
                        item.setData(
                            Qt.ItemDataRole.UserRole,
                            point.timeline_frame_index,
                        )
                    self.result_viewport_table.setItem(row, column, item)
                if point.timeline_frame_index == selected_frame:
                    selected_viewport_row = row
            if selected_viewport_row >= 0:
                self.result_viewport_table.selectRow(selected_viewport_row)

            observations = presentation.active_observations
            self.result_observation_table.setRowCount(len(observations))
            selected_observation_ref = (
                snapshot.selection.observation_ref
                if snapshot.selection is not None
                else ""
            )
            selected_observation_row = -1
            output_presentation = presentation.output_presentation
            for row, observation in enumerate(observations):
                schema_label = (
                    output_presentation.schema_version
                    if (
                        output_presentation is not None
                        and output_presentation.output_kind == observation.output_kind
                    )
                    else QCoreApplication.translate("CVMessages", "недоступно")
                )
                values = (
                    observation.output_kind,
                    observation.entity_ref or "—",
                    observation.state or "—",
                    (
                        f"{observation.confidence:.4g}"
                        if observation.confidence is not None
                        else "—"
                    ),
                    QCoreApplication.translate("CVMessages", "да") if observation.empty else QCoreApplication.translate("CVMessages", "нет"),
                    schema_label,
                )
                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    if column == 0:
                        item.setData(
                            Qt.ItemDataRole.UserRole,
                            observation.observation_ref,
                        )
                    self.result_observation_table.setItem(row, column, item)
                if observation.observation_ref == selected_observation_ref:
                    selected_observation_row = row
            if selected_observation_row >= 0:
                self.result_observation_table.selectRow(selected_observation_row)
        finally:
            self.result_viewport_table.blockSignals(False)
            self.result_observation_table.blockSignals(False)

    def _render_evidence_handoff(
        self,
        snapshot: SequenceWorkspaceSnapshot,
    ) -> None:
        state = snapshot.evidence_handoff
        if state is None:
            self.export_evidence_button.setEnabled(False)
            self.evidence_handoff_status.setText(
                self.tr("Экспорт подтверждающих данных недоступен.")
            )
            self.export_evidence_button.setToolTip("")
            return
        issues = ", ".join(state.issue_codes)
        details = f"\n{state.artifact_path}" if state.artifact_path else ""
        if state.content_hash:
            details += QCoreApplication.translate(
                "CVMessages",
                "\n"
                "sha256 {content_hash} · {byte_size} байт",
            ).format(content_hash=state.content_hash, byte_size=state.byte_size)
        self.evidence_handoff_status.setText(
            f"{_PRESENTATION_STATUS_TEXT.get(state.status.value, state.status.value)} · "
            f"{state.message}" + details + (self.tr('\nПроблемы: {0}').format(issues) if issues else "")
        )
        self.export_evidence_button.setEnabled(state.eligible)
        self.export_evidence_button.setToolTip(issues or state.message)

    def _render_output_presentation(
        self,
        presentation: SequenceOutputPresentation | None,
    ) -> None:
        table = self.typed_output_table
        table.blockSignals(True)
        try:
            table.clear()
            table.setRowCount(0)
            self.typed_output_plot.set_series(())
            self.typed_output_trajectory.set_trajectory(())
            self.output_diagnostic_button.setChecked(False)
            self.output_diagnostic_button.setVisible(False)
            self.output_diagnostic_details.clear()
            if presentation is None:
                self.typed_output_status.setText(
                    self.tr("Представление результата пока недоступно. Выберите "
                    "завершённый запуск. Если обработка уже завершена, её "
                    "формат данных не содержит поддерживаемой схемы.")
                )
                table.setVisible(False)
                self.typed_output_plot.setVisible(False)
                self.typed_output_trajectory.setVisible(False)
                return

            issues = ", ".join(presentation.issue_codes)
            status_value = presentation.status.value
            view_value = presentation.view_kind.value
            self.typed_output_status.setText(
                self.tr('{0} · {1} · {2} · вход {3} {4}–{5}\nсхема {6} · {7} · {8}').format(_PRESENTATION_STATUS_TEXT.get(status_value, status_value), _OUTPUT_VIEW_TEXT.get(view_value, view_value), presentation.output_kind, presentation.input_kind, presentation.input_start_frame, presentation.input_end_frame, presentation.schema_version, presentation.coordinate_space, presentation.clock_domain)
                + (
                    f" · {presentation.trajectory_kind}"
                    if presentation.trajectory_kind
                    else ""
                )
                + (
                    self.tr(" · калибровка {calibration_ref}").format(
                        calibration_ref=presentation.calibration_ref
                    )
                    if presentation.calibration_ref
                    else (
                        self.tr(" · требуется калибровка")
                        if presentation.calibration_required
                        else ""
                    )
                )
                + (f"\n{presentation.message}" if presentation.message else "")
                + (self.tr('\nПроблемы: {0}').format(issues) if issues else "")
            )
            if status_value not in {"ready", "partial"} or issues:
                self.output_diagnostic_button.setVisible(True)
                self.output_diagnostic_details.setText(
                    self.tr('Данные обработаны, но результат нельзя полностью показать в выбранном представлении.\nСостояние: {0}\nСхема: {1}\nСистема координат: {2}\nДомен времени: {3}').format(status_value, presentation.schema_version, presentation.coordinate_space, presentation.clock_domain)
                    + (self.tr('\nКоды диагностики: {0}').format(issues) if issues else "")
                    + (
                        self.tr('\nСообщение обработчика: {0}').format(presentation.message)
                        if presentation.message
                        else ""
                    )
                )
            if status_value in {"failed", "unavailable", "stale"} or (
                status_value == "empty" and not presentation.boolean_lanes
            ):
                table.setVisible(False)
                self.typed_output_plot.setVisible(False)
                self.typed_output_trajectory.setVisible(False)
                return
            if presentation.view_kind is SequenceOutputViewKind.TABLE:
                table.setVisible(True)
                self.typed_output_plot.setVisible(False)
                self.typed_output_trajectory.setVisible(False)
                table.setColumnCount(2 + len(presentation.columns))
                table.setHorizontalHeaderLabels(
                    (
                        self.tr("Кадр"),
                        self.tr("№"),
                        *(
                            column.label + (f" [{column.unit}]" if column.unit else "")
                            for column in presentation.columns
                        ),
                    )
                )
                table.setRowCount(len(presentation.rows))
                selected_row = -1
                for row_index, row in enumerate(presentation.rows):
                    values = (
                        str(row.timeline_frame_index),
                        str(row.sequence_number),
                        *(self._format_output_value(value) for value in row.values),
                    )
                    for column_index, value in enumerate(values):
                        item = QTableWidgetItem(value)
                        if column_index == 0:
                            item.setData(
                                Qt.ItemDataRole.UserRole,
                                row.timeline_frame_index,
                            )
                        table.setItem(row_index, column_index, item)
                    if row.selected:
                        selected_row = row_index
                if selected_row >= 0:
                    table.selectRow(selected_row)
                return

            table.setVisible(False)
            if presentation.view_kind is SequenceOutputViewKind.PLOT:
                self.typed_output_plot.setVisible(True)
                self.typed_output_trajectory.setVisible(False)
                self.typed_output_plot.set_series(
                    presentation.series,
                    boolean_lanes=presentation.boolean_lanes,
                )
                return

            self.typed_output_plot.setVisible(False)
            self.typed_output_trajectory.setVisible(True)
            self.typed_output_trajectory.set_trajectory(
                presentation.trajectory_points,
                gap_frames=presentation.trajectory_gap_frames,
            )
        finally:
            table.blockSignals(False)

    @staticmethod
    def _format_output_value(value: object) -> str:
        if value is None:
            return "—"
        if isinstance(value, bool):
            return QCoreApplication.translate("CVMessages", "да") if value else QCoreApplication.translate("CVMessages", "нет")
        if isinstance(value, float):
            return f"{value:.6g}"
        return str(value)

    def _render_result_inventory(
        self,
        snapshot: SequenceWorkspaceSnapshot,
    ) -> None:
        inventory = snapshot.result_inventory
        tables = (
            self.output_inventory_table,
            self.entity_inventory_table,
            self.issue_inventory_table,
        )
        for table in tables:
            table.blockSignals(True)
        self.issue_severity_filter.blockSignals(True)
        try:
            if inventory is None:
                for table in tables:
                    table.setRowCount(0)
                self.output_inventory_summary.setText("—")
                self.entity_inventory_summary.setText("—")
                self.issue_inventory_summary.setText("—")
                self.issue_severity_filter.setCurrentIndex(0)
                return

            self.output_inventory_table.setRowCount(len(inventory.output_channels))
            for row, output in enumerate(inventory.output_channels):
                confidence = (
                    f"{output.mean_confidence:.3f}"
                    if output.mean_confidence is not None
                    else "—"
                )
                values = (
                    output.output_kind,
                    str(output.observation_count),
                    str(output.empty_count),
                    str(output.entity_count),
                    confidence,
                )
                for column, value in enumerate(values):
                    self.output_inventory_table.setItem(
                        row,
                        column,
                        QTableWidgetItem(value),
                    )
            self.output_inventory_summary.setText(
                f"{len(inventory.output_channels)}/" f"{inventory.output_total_count}"
            )

            self.entity_inventory_table.setRowCount(len(inventory.entities))
            selected_entity = (
                snapshot.selection.entity_ref if snapshot.selection is not None else ""
            )
            selected_entity_row = -1
            for row, entity in enumerate(inventory.entities):
                values = (
                    entity.entity_id,
                    entity.entity_type or "—",
                    entity.output_kind,
                    (
                        f"{entity.start_frame}–{entity.end_frame}"
                        if entity.start_frame is not None
                        else (f"seq {entity.first_sequence}–" f"{entity.last_sequence}")
                    ),
                    entity.last_state or "—",
                    str(entity.observation_count),
                )
                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    if column == 0:
                        item.setData(Qt.ItemDataRole.UserRole, entity.entity_id)
                    self.entity_inventory_table.setItem(row, column, item)
                if entity.entity_id == selected_entity:
                    selected_entity_row = row
            self.entity_inventory_summary.setText(
                f"{len(inventory.entities)}/{inventory.entity_total_count}"
            )
            if selected_entity_row >= 0:
                self.entity_inventory_table.selectRow(selected_entity_row)

            self.issue_inventory_table.setRowCount(len(inventory.issues))
            for row, issue in enumerate(inventory.issues):
                message = issue.message_preview + (
                    QCoreApplication.translate("CVMessages", " [сокращено]") if issue.message_truncated else ""
                )
                values = (
                    issue.severity,
                    issue.code,
                    str(issue.occurrence_count),
                    issue.sequence_text,
                    str(issue.unscoped_count),
                    message,
                )
                for column, value in enumerate(values):
                    self.issue_inventory_table.setItem(
                        row,
                        column,
                        QTableWidgetItem(value),
                    )
            self.issue_inventory_summary.setText(
                f"{len(inventory.issues)}/{inventory.issue_total_count}"
            )
            severity = inventory.issue_severity
            severity_index = self.issue_severity_filter.findData(severity)
            self.issue_severity_filter.setCurrentIndex(max(0, severity_index))
        finally:
            for table in tables:
                table.blockSignals(False)
            self.issue_severity_filter.blockSignals(False)

    def _on_inventory_scrolled(
        self,
        section: str,
        table: QTableWidget,
        value: int,
    ) -> None:
        """Load the next bounded page when a result table reaches its end."""

        if self._rendering or section in self._inventory_loading_sections:
            return
        scrollbar = table.verticalScrollBar()
        if scrollbar.maximum() <= 0 or value < scrollbar.maximum():
            return
        inventory = (
            self._snapshot.result_inventory if self._snapshot is not None else None
        )
        if inventory is None:
            return
        next_cursor = {
            "outputs": inventory.output_next_cursor,
            "entities": inventory.entity_next_cursor,
            "issues": inventory.issue_next_cursor,
        }.get(section)
        if next_cursor:
            self._load_more_inventory(section)

    def _load_more_inventory(self, section: str) -> None:
        if section in self._inventory_loading_sections:
            return
        self._inventory_loading_sections.add(section)
        try:
            self._snapshot = self._view_model.load_more_result_inventory(
                section,
                limit=100,
            )
            self._render(self._snapshot)
        except Exception as exc:
            self.status_label.setText(
                self.tr('Не удалось загрузить следующую часть списка: {0}').format(exc)
            )
        finally:
            self._inventory_loading_sections.discard(section)

    def _inventory_issue_filter_changed(self) -> None:
        if self._rendering:
            return
        severity = str(self.issue_severity_filter.currentData() or "").strip().lower()
        try:
            self._snapshot = self._view_model.reload_result_inventory(
                issue_severity=severity,
                limit=100,
            )
            self._render(self._snapshot)
        except Exception as exc:
            self.status_label.setText(self.tr('Не удалось применить фильтр проблем: {0}').format(exc))

    def _inventory_entity_changed(self) -> None:
        if self._rendering:
            return
        selected = self.entity_inventory_table.selectedItems()
        if not selected:
            return
        entity_ref = str(selected[0].data(Qt.ItemDataRole.UserRole) or "").strip()
        if not entity_ref:
            return
        try:
            previous_frame = (
                self._snapshot.selection.timeline_frame_index
                if self._snapshot.selection is not None
                else -1
            )
            self._snapshot = self._view_model.select_entity(entity_ref)
            self._render(self._snapshot)
            selected_frame = (
                self._snapshot.selection.timeline_frame_index
                if self._snapshot.selection is not None
                else -1
            )
            if selected_frame >= 0 and selected_frame != previous_frame:
                self.playhead_requested.emit(selected_frame)
                self._schedule_presentation_load()
        except Exception as exc:
            self.status_label.setText(str(exc))

    def _inventory_issue_changed(self) -> None:
        if self._rendering:
            return
        selected = self.issue_inventory_table.selectedItems()
        inventory = self._snapshot.result_inventory
        presentation = self._snapshot.presentation
        if not selected or inventory is None or presentation is None:
            return
        row_index = selected[0].row()
        if row_index < 0 or row_index >= len(inventory.issues):
            return
        issue = inventory.issues[row_index]
        if issue.first_sequence is None:
            self.status_label.setText(
                self.tr("У этой проблемы нет привязанного кадра; переход недоступен.")
            )
            return
        point = next(
            (
                item
                for item in presentation.timeline_points
                if item.sequence_number == issue.first_sequence
                and issue.code in item.issue_codes
            ),
            None,
        )
        if point is None:
            self.status_label.setText(
                self.tr("Кадр проблемы находится вне выбранного диапазона.")
            )
            return
        previous_frame = (
            self._snapshot.selection.timeline_frame_index
            if self._snapshot.selection is not None
            else -1
        )
        try:
            self._snapshot = self._view_model.select_issue(
                issue.code,
                timeline_frame_index=point.timeline_frame_index,
                sequence_number=point.sequence_number,
            )
            self._render(self._snapshot)
            selected_frame = (
                self._snapshot.selection.timeline_frame_index
                if self._snapshot.selection is not None
                else -1
            )
            if selected_frame >= 0 and selected_frame != previous_frame:
                self.playhead_requested.emit(selected_frame)
                self._schedule_presentation_load()
        except Exception as exc:
            self.status_label.setText(str(exc))

    def _render_tracks(self, snapshot: SequenceWorkspaceSnapshot) -> None:
        if self._tracking_review_adapter is not None:
            tracking_active = (
                snapshot.selected_profile_id
                == TRACKING_WORKSPACE_CONTRIBUTION.profile_id
            )
            command_name = "open_review" if tracking_active else "close_review"
            command = getattr(
                self._tracking_review_adapter,
                command_name,
                None,
            )
            if callable(command) and (
                tracking_active and snapshot.selected_run_id
            ):
                try:
                    command(snapshot.selected_run_id)
                except Exception as exc:
                    self._tracking_batch_report = (
                        "Tracking review retention unavailable: "
                        f"{str(exc)[:512]}"
                    )
            elif callable(command) and not tracking_active:
                command()
        if (
            self._tracking_review_run_id != snapshot.selected_run_id
            or self._tracking_review_context_digest != snapshot.context.digest
        ):
            self._tracking_review_selection = ()
            self._tracking_review_run_id = snapshot.selected_run_id
            self._tracking_review_context_digest = snapshot.context.digest
            self._tracking_batch_plan = None
            self._tracking_batch_report = ""
        candidate_projection = snapshot.tracking_candidates
        candidate_by_key = {
            (item.track.track_id, item.track.output_kind): item
            for item in (
                tuple(getattr(candidate_projection, "rows", ()) or ())
                if candidate_projection is not None
                else ()
            )
        }
        quality_projection = snapshot.tracking_quality
        quality_by_key: dict[tuple[str, str], list[object]] = {}
        for issue in (
            tuple(getattr(quality_projection, "issues", ()) or ())
            if quality_projection is not None
            else ()
        ):
            for track_id in tuple(getattr(issue, "track_ids", ()) or ()):
                quality_by_key.setdefault(
                    (str(track_id), str(issue.output_kind)),
                    [],
                ).append(issue)
        self.track_table.blockSignals(True)
        try:
            self.track_table.clearSelection()
            self.track_table.setRowCount(len(snapshot.tracks))
            selected_entity = (
                snapshot.selection.entity_ref if snapshot.selection is not None else ""
            )
            selected_ids = set(self._tracking_review_selection)
            track_ids = {item.track_id for item in snapshot.tracks}
            selected_ids.intersection_update(track_ids)
            if not selected_ids and selected_entity and selected_entity in track_ids:
                selected_ids.add(selected_entity)
            self._tracking_review_selection = tuple(
                item.track_id
                for item in snapshot.tracks
                if item.track_id in selected_ids
            )
            for row, track in enumerate(snapshot.tracks):
                candidate = candidate_by_key.get((track.track_id, track.output_kind))
                values = (
                    track.track_id,
                    track.last_state or "—",
                    track.coverage_text,
                    str(track.lost_count),
                    (
                        _REVIEW_STATUS_TEXT.get(
                            candidate.review_status,
                            candidate.review_status,
                        )
                        if candidate is not None
                        else QCoreApplication.translate("CVMessages", "недоступно")
                    ),
                )
                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    if column == 0:
                        item.setData(
                            Qt.ItemDataRole.UserRole,
                            track.track_id,
                        )
                    details = [
                        QCoreApplication.translate(
                            "CVMessages",
                            "результат: {output_kind}",
                        ).format(output_kind=track.output_kind),
                        QCoreApplication.translate(
                            "CVMessages",
                            "отслежено: {tracked_count}",
                        ).format(tracked_count=track.tracked_count),
                        QCoreApplication.translate(
                            "CVMessages",
                            "потеряно: {lost_count}",
                        ).format(lost_count=track.lost_count),
                        QCoreApplication.translate(
                            "CVMessages",
                            "пустых: {empty_count}",
                        ).format(empty_count=track.empty_count),
                        QCoreApplication.translate(
                            "CVMessages",
                            "ключевых кадров: {keyframe_count}",
                        ).format(keyframe_count=track.keyframe_count),
                        (
                            QCoreApplication.translate("CVMessages", "состояния: ")
                            + (
                                ", ".join(
                                    f"{span.state} "
                                    f"[{span.start_frame}–{span.end_frame}]"
                                    for span in track.state_spans[:12]
                                )
                                if track.state_spans
                                else QCoreApplication.translate("CVMessages", "недоступно")
                            )
                            + (QCoreApplication.translate("CVMessages", " (сокращено)") if track.lifecycle_truncated else "")
                        ),
                    ]
                    if track.mean_confidence is not None:
                        confidence_range = ""
                        if (
                            track.minimum_confidence is not None
                            and track.maximum_confidence is not None
                        ):
                            confidence_range = (
                                f" ({track.minimum_confidence:.3f}–"
                                f"{track.maximum_confidence:.3f})"
                            )
                        details.append(
                            QCoreApplication.translate(
                                "CVMessages",
                                "уверенность: {mean_confidence:.3f}{confidence_range}, "
                                "n={confidence_count}",
                            ).format(
                                mean_confidence=track.mean_confidence,
                                confidence_range=confidence_range,
                                confidence_count=track.confidence_count,
                            )
                        )
                    if candidate is not None:
                        details.extend(
                            (
                                QCoreApplication.translate(
                                    "CVMessages",
                                    "кандидат: исследовательский, только чтение",
                                ),
                                (
                                    QCoreApplication.translate("CVMessages", "тип: ")
                                    + (
                                        candidate.entity_type
                                        if candidate.semantic_type_available
                                        else QCoreApplication.translate("CVMessages", "недоступно")
                                    )
                                ),
                                QCoreApplication.translate("CVMessages", "проверка: ")
                                + _REVIEW_STATUS_TEXT.get(
                                    candidate.review_status,
                                    candidate.review_status,
                                ),
                                QCoreApplication.translate(
                                    "CVMessages",
                                    "основное состояние: {canonical_status}",
                                ).format(canonical_status=candidate.canonical_status),
                            )
                        )
                        if candidate.issue_codes:
                            details.append(
                                QCoreApplication.translate("CVMessages", "проблемы кандидата: ")
                                + ", ".join(candidate.issue_codes)
                            )
                        if candidate.review_blocker:
                            details.append(
                                "review/apply: "
                                + candidate.review_blocker
                            )
                    quality_issues = quality_by_key.get(
                        (track.track_id, track.output_kind),
                        (),
                    )
                    if quality_issues:
                        details.append(
                            QCoreApplication.translate("CVMessages", "проблемы качества: ")
                            + ", ".join(
                                (
                                    QCoreApplication.translate(
                                        "CVMessages",
                                        "{code} [{start_frame}–{end_frame}] "
                                        "уровень={severity}",
                                    ).format(
                                        code=issue.code,
                                        start_frame=issue.start_frame,
                                        end_frame=issue.end_frame,
                                        severity=issue.severity,
                                    )
                                    + (
                                        QCoreApplication.translate(
                                            "CVMessages",
                                            "; значение={evidence_value:.4f} "
                                            "{evidence_unit} @ {coordinate_space}",
                                        ).format(
                                            evidence_value=issue.evidence_value,
                                            evidence_unit=issue.evidence_unit,
                                            coordinate_space=issue.coordinate_space,
                                        )
                                        if (issue.evidence_value is not None)
                                        else ""
                                    )
                                )
                                for issue in quality_issues[:12]
                            )
                        )
                    item.setToolTip("; ".join(details))
                    self.track_table.setItem(row, column, item)
                if track.track_id in selected_ids:
                    for column in range(self.track_table.columnCount()):
                        selected_item = self.track_table.item(row, column)
                        if selected_item is not None:
                            selected_item.setSelected(True)
        finally:
            self.track_table.blockSignals(False)
        if snapshot.tracks:
            span_count = sum(len(track.state_spans) for track in snapshot.tracks)
            truncated_count = sum(
                1 for track in snapshot.tracks if track.lifecycle_truncated
            )
            summary = (
                QCoreApplication.translate(
                    "CVMessages",
                    "Треков: {count}. Интервалов состояния: {span_count}",
                ).format(count=len(snapshot.tracks), span_count=span_count)
                + (QCoreApplication.translate(
                    "CVMessages",
                    " ({truncated_count} сокращено). ",
                ).format(truncated_count=truncated_count) if truncated_count else ". ")
                + (
                    QCoreApplication.translate(
                        "CVMessages",
                        "Оценка качества не изменяет данные автоматически; решения "
                        "сохраняются в проекте.",
                    )
                )
            )
            if candidate_projection is not None:
                status = getattr(
                    getattr(candidate_projection, "status", None),
                    "value",
                    "unavailable",
                )
                summary += QCoreApplication.translate(
                    "CVMessages",
                    " Состояние кандидатов: {status}.",
                ).format(status=status)
                projection_issues = tuple(
                    getattr(candidate_projection, "issue_codes", ()) or ()
                )
                if projection_issues:
                    summary += " " + ", ".join(projection_issues)
            if quality_projection is not None:
                quality_status = getattr(
                    getattr(quality_projection, "status", None),
                    "value",
                    "unavailable",
                )
                quality_issues = tuple(getattr(quality_projection, "issues", ()) or ())
                summary += (
                    QCoreApplication.translate(
                        "CVMessages",
                        " Качество треков: {quality_status}; проблем: {count}.",
                    ).format(quality_status=quality_status, count=len(quality_issues))
                )
            self.tracking_summary.setText(summary)
        else:
            summary = QCoreApplication.translate(
                "CVMessages",
                "В выбранном запуске нет треков либо индекс недоступен.",
            )
            if candidate_projection is not None:
                status = getattr(
                    getattr(candidate_projection, "status", None),
                    "value",
                    "unavailable",
                )
                summary += QCoreApplication.translate(
                    "CVMessages",
                    " Состояние кандидатов: {status}.",
                ).format(status=status)
            if quality_projection is not None:
                quality_status = getattr(
                    getattr(quality_projection, "status", None),
                    "value",
                    "unavailable",
                )
                summary += QCoreApplication.translate(
                    "CVMessages",
                    " Качество треков: {quality_status}.",
                ).format(quality_status=quality_status)
            self.tracking_summary.setText(summary)
        if self._tracking_batch_report:
            self.tracking_summary.setText(
                self.tr('{0} Состояние команды: {1}').format(self.tracking_summary.text(), self._tracking_batch_report)
            )
        self._update_tracking_review_controls(snapshot)

    def _profile_changed(self, index: int) -> None:
        if self._rendering or index < 0:
            return
        profile_id = str(self.profile_box.itemData(index) or "")
        try:
            self.inline_settings.release()
            self._snapshot = self._view_model.select_profile(profile_id)
            self._render(self._snapshot)
            self._schedule_presentation_load()
        except Exception as exc:
            self.status_label.setText(str(exc))

    def _method_changed(
        self,
        current: QListWidgetItem | None,
        _previous: QListWidgetItem | None,
    ) -> None:
        if self._rendering or current is None:
            return
        try:
            provider_id = str(current.data(Qt.ItemDataRole.UserRole) or "")
            handoff = self.inline_settings.handoff
            if handoff is not None and handoff.request.provider_id != provider_id:
                self.inline_settings.release()
            self._snapshot = self._view_model.select_provider(provider_id)
            self._render(self._snapshot)
            self._schedule_presentation_load()
            self._schedule_inline_settings_open(provider_id)
        except Exception as exc:
            self.status_label.setText(str(exc))

    def _method_pressed(self, item: QListWidgetItem | None) -> None:
        """Toggle settings for the selected row without resetting its state."""

        if self._rendering or self._snapshot is None or item is None:
            return
        provider_id = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if provider_id != self._snapshot.selected_provider_id:
            return
        handoff = self.inline_settings.handoff
        if handoff is not None and handoff.request.provider_id == provider_id:
            self.inline_settings.set_collapsed(not self.inline_settings.is_collapsed)
            return
        self._schedule_inline_settings_open(provider_id)

    def _schedule_inline_settings_open(self, provider_id: str) -> None:
        """Coalesce Qt press/selection signals into one inline-settings request."""

        self._pending_inline_provider_id = str(provider_id or "")
        self._pending_inline_context_digest = self._snapshot.context.digest if self._snapshot is not None else ""
        QTimer.singleShot(0, self._open_pending_inline_settings)

    def _open_pending_inline_settings(self) -> SequenceAuthoringRequest | None:
        provider_id = self._pending_inline_provider_id
        context_digest = self._pending_inline_context_digest
        self._pending_inline_provider_id = ""
        self._pending_inline_context_digest = ""
        if provider_id:
            return self._open_method_inline(
                expected_provider_id=provider_id,
                expected_context_digest=context_digest,
            )

    def _open_method_inline(
        self,
        *,
        expected_provider_id: str = "",
        expected_context_digest: str = "",
    ) -> SequenceAuthoringRequest | None:
        """Open method settings in the inline panel (replaces modal dialog)."""
        if self._snapshot is None:
            return
        method: SequenceMethodCardSnapshot | None = self._view_model.selected_method
        if method is None:
            self.status_label.setText(self.tr("В активном профиле нет выбранной операции."))
            self.inline_settings.setVisible(False)
            return
        if expected_provider_id and method.provider_id != expected_provider_id:
            return
        if expected_context_digest and self._snapshot.context.digest != expected_context_digest:
            return
        action_state = self.workbench_action_state()
        if not action_state.can_configure:
            self.status_label.setText(action_state.configure_reason)
            return
        try:
            request = self._authoring_adapter.open_in_cv(
                self._snapshot.context,
                method,
                self._snapshot.active_input,
            )
            self.authoring_requested.emit(request)
            self.inline_settings.setVisible(True)
            self.inline_settings.set_collapsed(False)
            if self.inline_settings.handoff is None:
                self.inline_settings.method_label.setText(
                    self.tr('Операция: {0}').format(method.display_name)
                )
                self.inline_settings.range_label.setText(
                    self.tr('Кадры {0}–{1}').format(self._snapshot.context.scope.start_frame, self._snapshot.context.scope.end_frame)
                    if self._snapshot.context.scope is not None
                    else self.tr("Диапазон не задан")
                )
                self.inline_settings.status_label.setText(
                    self.tr("Редактор параметров шага подключается к модулю обработки.")
                )
            self.status_label.setText(
                self.tr('{0}: диапазон зафиксирован, настройте параметры в панели ниже.').format(method.display_name)
            )
            return request
        except Exception as exc:
            self.status_label.setText(str(exc))

    def select_timeline_range(
        self,
        start: int,
        end: int,
        anchor: int,
        *,
        whole_source: bool = False,
    ) -> SequenceWorkspaceSnapshot:
        """Use the committed Timeline interval as the Sequence scope.

        ``whole_source`` selects the whole timeline instead: the range then
        follows the source when frames are appended.
        """

        if self._snapshot is None:
            raise RuntimeError("Sequence context is unavailable.")
        self._scope_follows_source = bool(whole_source)
        self._scope_override = SequenceScope(int(start), int(end), int(anchor))
        self.refresh_from_host()
        provider_id = self._pending_inline_provider_id
        context_digest = self._pending_inline_context_digest
        range_handoff_pending = bool(provider_id and context_digest == self._snapshot.context.digest)
        self.playhead_requested.emit(int(anchor))
        if self._snapshot is None:
            raise RuntimeError("Sequence context disappeared after range selection.")
        if range_handoff_pending:
            # The range receipt must include its owner-authored binding, not
            # the previous range's recipe while a Qt callback is still queued.
            # Drain only this exact handoff; its queued callback becomes a no-op.
            if (self._pending_inline_provider_id != provider_id
                    or self._pending_inline_context_digest != context_digest
                    or self._snapshot.context.digest != context_digest):
                raise RuntimeError("Sequence range authoring context changed.")
            request = self._open_pending_inline_settings()
            if request is None or request.provider_id != provider_id or request.context_digest != context_digest:
                raise RuntimeError("Sequence range authoring handoff did not settle.")
        return self._snapshot

    def clear_timeline_range(self) -> SequenceWorkspaceSnapshot:
        """Restore the full source range after Timeline selection is cleared."""

        if self._snapshot is None or self._snapshot.context.source_frame_count <= 0:
            raise RuntimeError("Sequence source has no frames.")
        scope = self._snapshot.context.scope
        last_frame = self._snapshot.context.source_frame_count - 1
        anchor = min(
            max(0, scope.anchor_frame if scope is not None else 0),
            last_frame,
        )
        return self.select_timeline_range(0, last_frame, anchor, whole_source=True)

    def _on_readiness_item_clicked(self, action_hint: str) -> None:
        """Navigate to a readiness issue when clicked in the checklist."""
        if action_hint == "select_method":
            self.method_list.setFocus()
        elif action_hint == "select_range":
            self.timeline_presentation_host.setFocus()
            self.status_label.setText(
                self.tr("Выделите диапазон мышью непосредственно на таймлайне.")
            )
        elif action_hint == "configure_method":
            method = self._view_model.selected_method
            if method is not None:
                self._schedule_inline_settings_open(method.provider_id)
        elif action_hint == "next_input":
            active = self._snapshot.active_input if self._snapshot is not None else None
            target = self._pair_anchor_fix(active) if active is not None else None
            if target is not None:
                self._navigate_input(1 if target > self._snapshot.context.scope.anchor_frame else -1)

    def _run_changed(self) -> None:
        if self._rendering:
            return
        selected = self.run_table.selectedItems()
        run_id = (
            str(
                self.run_table.item(selected[0].row(), 0).data(Qt.ItemDataRole.UserRole)
                or ""
            )
            if selected
            else ""
        )
        try:
            self.select_run(run_id)
        except Exception as exc:
            self.status_label.setText(str(exc))

    def _pin_selected_baseline(self) -> None:
        if self._rendering:
            return
        try:
            self.pin_baseline()
        except Exception as exc:
            self.status_label.setText(str(exc))

    def _clear_baseline(self) -> None:
        if self._rendering:
            return
        self.clear_baseline()

    def _save_current_experiment(self) -> None:
        if self._rendering:
            return
        try:
            self.save_experiment()
        except Exception as exc:
            self.status_label.setText(str(exc))

    def _export_selected_evidence(self) -> None:
        if self._rendering or self._snapshot is None:
            return
        state = self._snapshot.evidence_handoff
        if state is None or not state.eligible:
            self.status_label.setText(
                state.message
                if state is not None
                else self.tr("Экспорт подтверждающих данных недоступен.")
            )
            return
        run_id = self._snapshot.selected_run_id or "sequence-run"
        path, _selected_filter = QFileDialog.getSaveFileName(
            self,
            self.tr("Экспорт подтверждающих данных последовательности"),
            f"{run_id}.sequence-evidence.json",
            self.tr("Подтверждающие данные (*.json)"),
        )
        if not path:
            return
        try:
            self._view_model.export_selected_evidence(path)
            self._snapshot = self._view_model.snapshot()
            self._render(self._snapshot)
        except Exception as exc:
            self._snapshot = self._view_model.snapshot()
            self._render(self._snapshot)
            self.status_label.setText(str(exc))

    def _open_selected_run_in_runtime(self) -> None:
        if self._rendering or self._snapshot is None:
            return
        try:
            evidence_ref = self._view_model.selected_runtime_evidence_ref()
            main_window = self.window()
            if main_window is self:
                raise RuntimeError(
                    "Sequence Workspace has no owning Selector main window"
                )
            from screen_selector.cv.result_store.runtime_launcher import (
                open_temporal_result_run_inspection,
            )

            window = open_temporal_result_run_inspection(
                evidence_ref=evidence_ref,
                main_window=main_window,
                parent=self,
            )
            if window is not None:
                self.status_label.setText(
                    self.tr(
                        "Сохранённый запуск обработки последовательности открыт в окне «Запуск и проверка»."
                    )
                )
        except Exception as exc:
            self.status_label.setText(str(exc))

    def _experiment_activated(self, row: int, _column: int) -> None:
        if self._rendering or self._snapshot is None:
            return
        item = self.experiment_table.item(int(row), 0)
        if item is None:
            return
        experiment_id = str(item.data(Qt.ItemDataRole.UserRole) or "")
        try:
            self._cancel_experiment_read_jobs()
            request = self._view_model.prepare_saved_experiment_read(experiment_id)
            if request is not None:
                self._experiment_read_request_id = request.request_id
                self._experiment_read_pending = (request, Event())
                self._track_experiment_read_events()
            self._snapshot = self._view_model.snapshot()
            self._render(self._snapshot)
            self._start_pending_experiment_read()
            self.presentation_tabs.setCurrentIndex(3)
            self.content_scroll.ensureWidgetVisible(self.experiment_read_panel, 0, 24)
        except Exception as exc:
            self.status_label.setText(str(exc))

    def _presentation_frame_changed(self) -> None:
        if self._rendering:
            return
        selected = self.result_viewport_table.selectedItems()
        if not selected:
            return
        frame_item = self.result_viewport_table.item(
            selected[0].row(),
            0,
        )
        frame_index = int(frame_item.data(Qt.ItemDataRole.UserRole))
        self._activate_typed_output_frame(frame_index)

    def _typed_output_row_changed(self) -> None:
        if self._rendering:
            return
        selected = self.typed_output_table.selectedItems()
        if not selected:
            return
        frame_item = self.typed_output_table.item(
            selected[0].row(),
            0,
        )
        if frame_item is None:
            return
        frame_index = frame_item.data(Qt.ItemDataRole.UserRole)
        if frame_index is not None:
            self._activate_typed_output_frame(int(frame_index))

    def _compare_sample_row_changed(self) -> None:
        if self._rendering:
            return
        selected = self.compare_sample_table.selectedItems()
        if not selected:
            return
        frame_item = self.compare_sample_table.item(
            selected[0].row(),
            0,
        )
        if frame_item is None:
            return
        frame_index = frame_item.data(Qt.ItemDataRole.UserRole)
        if frame_index is not None:
            self._activate_typed_output_frame(int(frame_index))

    def _activate_typed_output_frame(self, frame_index: int) -> None:
        if self._rendering:
            return
        try:
            normalized = int(frame_index)
            self.select_timeline_frame(normalized)
            self.playhead_requested.emit(normalized)
            self._schedule_presentation_load()
        except Exception as exc:
            self.status_label.setText(str(exc))

    def _track_changed(self) -> None:
        if self._rendering:
            return
        selected_rows = sorted(
            {item.row() for item in self.track_table.selectedItems()}
        )
        if not selected_rows:
            self._tracking_review_selection = ()
            self._clear_tracking_mask_preview()
            self._update_tracking_review_controls(self._snapshot)
            return
        selected_ids = tuple(
            str(self.track_table.item(row, 0).data(Qt.ItemDataRole.UserRole) or "")
            for row in selected_rows
            if self.track_table.item(row, 0) is not None
        )
        self._tracking_review_selection = tuple(item for item in selected_ids if item)
        self._tracking_review_run_id = (
            self._snapshot.selected_run_id if self._snapshot is not None else ""
        )
        self._tracking_review_context_digest = (
            self._snapshot.context.digest if self._snapshot is not None else ""
        )
        current_row = self.track_table.currentRow()
        focus_row = current_row if current_row in selected_rows else selected_rows[0]
        track_item = self.track_table.item(focus_row, 0)
        track_id = str(track_item.data(Qt.ItemDataRole.UserRole) or "")
        try:
            self.select_track(track_id)
            projection = (
                self._snapshot.tracking_candidates
                if self._snapshot is not None
                else None
            )
            selected_row = next(
                (
                    row
                    for row in tuple(
                        getattr(projection, "rows", ()) or ()
                    )
                    if row.candidate_id == track_id
                ),
                None,
            )
            if (
                selected_row is not None
                and selected_row.track.output_kind
                == "track_mask_observation"
            ):
                self._render_tracking_mask_preview(track_id)
            else:
                self._clear_tracking_mask_preview()
        except Exception as exc:
            self.status_label.setText(str(exc))

    def _clear_tracking_mask_preview(self) -> None:
        self.tracking_mask_preview_summary.clear()
        self.tracking_mask_preview_summary.hide()
        self.tracking_mask_preview_image.clear()
        self.tracking_mask_preview_image.hide()

    def _render_tracking_mask_preview(self, track_id: str) -> None:
        self._clear_tracking_mask_preview()
        try:
            preview = self._view_model.load_tracking_mask_preview(track_id)
        except Exception as exc:
            self.tracking_mask_preview_summary.setText(
                self.tr("Mask preview недоступен: ") + str(exc)[:512]
            )
            self.tracking_mask_preview_summary.show()
            return
        issues = tuple(getattr(preview, "issue_codes", ()) or ())
        self.tracking_mask_preview_summary.setText(
            self.tr('Mask — только чтение · coverage {0:.1%} · {1}×{2} · {3} bytes').format(float(preview.coverage_ratio), preview.width, preview.height, preview.mask_byte_count)
            + (" · " + ", ".join(issues) if issues else "")
        )
        self.tracking_mask_preview_summary.show()
        payload = bytes(getattr(preview, "thumbnail_bytes", b"") or b"")
        if payload:
            pixmap = QPixmap()
            if pixmap.loadFromData(payload):
                self.tracking_mask_preview_image.setPixmap(
                    pixmap.scaled(
                        256,
                        256,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
                self.tracking_mask_preview_image.show()

    def _selected_reviewable_tracking_ids(self) -> tuple[str, ...]:
        projection = (
            self._snapshot.tracking_candidates if self._snapshot is not None else None
        )
        selected = set(self._tracking_review_selection)
        return tuple(
            row.candidate_id
            for row in tuple(getattr(projection, "rows", ()) or ())
            if (
                row.candidate_id in selected
                and row.track.output_kind == "track_observation"
            )
        )

    def _selected_accepted_tracking_ids(self) -> tuple[str, ...]:
        projection = (
            self._snapshot.tracking_candidates if self._snapshot is not None else None
        )
        selected = set(self._tracking_review_selection)
        accepted = tuple(
            row.candidate_id
            for row in tuple(getattr(projection, "rows", ()) or ())
            if (
                row.candidate_id in selected
                and row.track.output_kind == "track_observation"
                and row.review_status == "accepted"
            )
        )
        focus = (
            self._snapshot.selection.entity_ref
            if (self._snapshot is not None and self._snapshot.selection is not None)
            else ""
        )
        if focus not in accepted:
            return accepted
        return (focus,) + tuple(item for item in accepted if item != focus)

    def _update_tracking_review_controls(
        self,
        snapshot: SequenceWorkspaceSnapshot | None,
    ) -> None:
        connected = self._tracking_review_adapter is not None
        active = bool(
            connected
            and snapshot is not None
            and snapshot.selected_profile_id
            == TRACKING_WORKSPACE_CONTRIBUTION.profile_id
            and snapshot.selected_run_id
            and snapshot.tracking_candidates is not None
            and tuple(getattr(snapshot.tracking_candidates, "rows", ()) or ())
        )
        has_selection = (
            bool(self._selected_reviewable_tracking_ids()) if active else False
        )
        rows = tuple(
            getattr(snapshot.tracking_candidates, "rows", ()) or ()
        ) if active else ()
        bbox_available = any(
            row.track.output_kind == "track_observation" for row in rows
        )
        selected_ids = set(self._tracking_review_selection)
        mask_selected = any(
            row.candidate_id in selected_ids
            and row.track.output_kind == "track_mask_observation"
            for row in rows
        )
        for button in (
            self.tracking_accept_button,
            self.tracking_reject_button,
            self.tracking_defer_button,
        ):
            button.setEnabled(has_selection)
        self.tracking_apply_button.setEnabled(active and bbox_available)
        accepted_count = len(self._selected_accepted_tracking_ids()) if active else 0
        self.tracking_reassign_button.setEnabled(accepted_count == 1)
        self.tracking_split_button.setEnabled(accepted_count == 1)
        self.tracking_merge_button.setEnabled(accepted_count == 2)
        unavailable = "" if connected else QCoreApplication.translate(
            "CVMessages",
            "Модуль проверки трекинга не подключён.",
        )
        if mask_selected:
            unavailable = (
                QCoreApplication.translate(
                    "CVMessages",
                    "Mask propagation доступен только для чтения; bbox review/apply, "
                    "reassign, split и merge отключены.",
                )
            )
        elif active and not bbox_available:
            unavailable = (
                QCoreApplication.translate(
                    "CVMessages",
                    "Запуск содержит только mask observations; bbox Apply недоступен.",
                )
            )
        descriptions = (
            (
                self.tracking_accept_button,
                QCoreApplication.translate("CVMessages", "Принять выбранные кандидаты трекинга."),
            ),
            (
                self.tracking_reject_button,
                QCoreApplication.translate(
                    "CVMessages",
                    "Отклонить выбранные кандидаты с указанием причины.",
                ),
            ),
            (
                self.tracking_defer_button,
                QCoreApplication.translate(
                    "CVMessages",
                    "Отложить решение по выбранным кандидатам.",
                ),
            ),
            (
                self.tracking_apply_button,
                QCoreApplication.translate(
                    "CVMessages",
                    "Проверить план и применить принятые кандидаты.",
                ),
            ),
            (
                self.tracking_reassign_button,
                QCoreApplication.translate(
                    "CVMessages",
                    "Изменить идентификатор одного принятого кандидата после "
                    "предварительной проверки.",
                ),
            ),
            (
                self.tracking_merge_button,
                QCoreApplication.translate(
                    "CVMessages",
                    "Объединить два принятых кандидата после предварительной проверки.",
                ),
            ),
            (
                self.tracking_split_button,
                QCoreApplication.translate(
                    "CVMessages",
                    "Разделить одного принятого кандидата после предварительной проверки.",
                ),
            ),
        )
        for button, description in descriptions:
            button.setToolTip(unavailable or description)

    def _accept_tracking_selection(self) -> None:
        self._record_tracking_review_decision("accepted")

    def _reject_tracking_selection(self) -> None:
        self._prompt_tracking_review_reason(
            "rejected", self.tr("Отклонить кандидаты")
        )

    def _defer_tracking_selection(self) -> None:
        self._prompt_tracking_review_reason(
            "deferred", self.tr("Отложить кандидаты")
        )

    def _prompt_tracking_review_reason(
        self,
        decision: str,
        title: str,
    ) -> None:
        reason, accepted = QInputDialog.getText(
            self,
            title,
            self.tr("Причина:"),
        )
        normalized = str(reason or "").strip()
        if not accepted:
            return
        if not normalized:
            self.status_label.setText(self.tr("Укажите причину отклонения или отсрочки."))
            return
        self._record_tracking_review_decision(
            decision,
            reason_code=normalized,
        )

    def _record_tracking_review_decision(
        self,
        decision: str,
        *,
        reason_code: str = "",
    ):
        snapshot = self._snapshot
        adapter = self._tracking_review_adapter
        candidate_ids = self._selected_reviewable_tracking_ids()
        if snapshot is None or adapter is None:
            self.status_label.setText(self.tr("Модуль проверки трекинга не подключён."))
            return None
        if not candidate_ids:
            self.status_label.setText(self.tr("Выберите хотя бы одного кандидата трекинга."))
            return None
        labels = {
            row.candidate_id: (
                row.entity_type if row.semantic_type_available else row.candidate_id
            )
            for row in tuple(getattr(snapshot.tracking_candidates, "rows", ()) or ())
            if row.track.output_kind == "track_observation"
        }
        try:
            result = adapter.record_decision(
                snapshot.context,
                snapshot.selected_run_id,
                candidate_ids,
                decision=decision,
                reason_code=reason_code,
                labels=labels,
            )
            self._tracking_batch_plan = None
            self._tracking_batch_report = ""
            self._snapshot = self._view_model.reload_tracking_review()
            self._render(self._snapshot)
            self.status_label.setText(
                self.tr('Решение сохранено: {0}; кандидатов: {1}.').format(decision, len(result.decisions))
            )
            return result
        except Exception as exc:
            self.status_label.setText(self.tr('Проверка трекинга недоступна: {0}').format(exc))
            return None

    def _prepare_tracking_batch(self):
        preview_result = self._request_tracking_batch_preview()
        if not bool(getattr(preview_result, "eligible", False)):
            issues = tuple(getattr(preview_result, "issue_codes", ()) or ())
            raise RuntimeError(
                getattr(preview_result, "message", "")
                or ", ".join(issues)
                or QCoreApplication.translate(
                    "CVMessages",
                    "Предварительная проверка пакета трекинга недоступна.",
                )
            )
        plan = getattr(preview_result, "plan", None)
        if plan is None:
            raise TypeError(QCoreApplication.translate(
                "CVMessages",
                "Предварительная проверка не вернула план изменений.",
            ))
        self._tracking_batch_plan = plan
        return plan

    def _request_tracking_batch_preview(self):
        snapshot = self._snapshot
        adapter = self._tracking_review_adapter
        if snapshot is None or adapter is None:
            raise RuntimeError(QCoreApplication.translate(
                "CVMessages",
                "Модуль проверки трекинга не подключён.",
            ))
        preview = getattr(adapter, "preview_batch", None)
        if not callable(preview):
            raise RuntimeError(
                QCoreApplication.translate(
                    "CVMessages",
                    "Модуль проверки трекинга не поддерживает предварительный просмотр.",
                )
            )
        return preview(
            snapshot.context,
            snapshot.selected_run_id,
        )

    def _render_tracking_batch_blockers(self, preview_result) -> None:
        self._tracking_batch_plan = None
        blocking_ids = tuple(
            getattr(preview_result, "blocking_candidate_ids", ()) or ()
        )
        if blocking_ids and self._snapshot is not None:
            visible_ids = {
                row.candidate_id
                for row in tuple(
                    getattr(
                        self._snapshot.tracking_candidates,
                        "rows",
                        (),
                    )
                    or ()
                )
            }
            self._tracking_review_selection = tuple(
                item for item in blocking_ids if item in visible_ids
            )
        issues = tuple(getattr(preview_result, "issue_codes", ()) or ())
        missing = tuple(getattr(preview_result, "missing_candidate_ids", ()) or ())
        deferred = tuple(getattr(preview_result, "deferred_candidate_ids", ()) or ())
        parts = [
            (
                QCoreApplication.translate(
                    "CVMessages",
                    "Пакет трекинга: {getattr}",
                ).format(
                    getattr=getattr(getattr(preview_result, 'status', None), 'value', 'unavailable'),
                )
            ),
            ", ".join(issues) or QCoreApplication.translate("CVMessages", "причина не указана"),
        ]
        if missing:
            parts.append(QCoreApplication.translate("CVMessages", "отсутствуют: ") + self._bounded_identity_list(missing))
        if deferred:
            parts.append(QCoreApplication.translate("CVMessages", "отложены: ") + self._bounded_identity_list(deferred))
        message = str(getattr(preview_result, "message", "") or "").strip()
        if message:
            parts.append(message)
        report = " · ".join(parts)
        self._tracking_batch_report = report
        if self._snapshot is not None:
            self._render_tracks(self._snapshot)
        self.status_label.setText(report)

    @staticmethod
    def _bounded_identity_list(values) -> str:
        normalized = tuple(str(item) for item in tuple(values or ()))
        visible = normalized[:20]
        suffix = (
            f" (+{len(normalized) - len(visible)})"
            if len(normalized) > len(visible)
            else ""
        )
        return ", ".join(visible) + suffix

    def _apply_prepared_tracking_batch(self, plan):
        snapshot = self._snapshot
        adapter = self._tracking_review_adapter
        if snapshot is None or adapter is None:
            raise RuntimeError(QCoreApplication.translate(
                "CVMessages",
                "Модуль проверки трекинга не подключён.",
            ))
        if plan is not self._tracking_batch_plan:
            raise RuntimeError(QCoreApplication.translate(
                "CVMessages",
                "Предварительная проверка пакета трекинга устарела.",
            ))
        result = adapter.apply_batch(snapshot.context, plan)
        self._tracking_batch_plan = None
        self._tracking_batch_report = ""
        self._snapshot = self._view_model.reload_tracking_review()
        self._render(self._snapshot)
        return result

    def _preview_and_apply_tracking_batch(self) -> None:
        try:
            preview_result = self._request_tracking_batch_preview()
            if not bool(getattr(preview_result, "eligible", False)):
                self._render_tracking_batch_blockers(preview_result)
                return
            plan = getattr(preview_result, "plan", None)
            if plan is None:
                raise TypeError(QCoreApplication.translate(
                    "CVMessages",
                    "Предварительная проверка не вернула план изменений.",
                ))
            self._tracking_batch_plan = plan
            self._tracking_batch_report = ""
            preview = plan.selector_plan.preview
            answer = QMessageBox.question(
                self,
                self.tr("Применить проверенный пакет трекинга"),
                self.tr(
                    "Создать: {create_count}\n"
                    "Обновить: {update_count}\n"
                    "Без изменений: {unchanged_count}\n"
                    "Отклонено: {rejected_count}\n"
                    "Защищённые ручные наблюдения: {protected_manual_count}\n"
                    "Треки: {track_ids}\n\n"
                    "Применить одной отменяемой операцией?"
                ).format(
                    create_count=preview.create_count,
                    update_count=preview.update_count,
                    unchanged_count=preview.unchanged_count,
                    rejected_count=preview.rejected_count,
                    protected_manual_count=preview.protected_manual_count,
                    track_ids=", ".join(preview.track_ids),
                ),
                (QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No),
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self._tracking_batch_plan = None
                self.status_label.setText(
                    self.tr("Применение пакета трекинга отменено без изменений.")
                )
                return
            result = self._apply_prepared_tracking_batch(plan)
            self.status_label.setText(
                self.tr('Пакет трекинга применён: версия {0}, треков {1}.').format(result.revision, len(result.track_ids))
            )
        except Exception as exc:
            self._tracking_batch_plan = None
            if tuple(getattr(exc, "issue_codes", ()) or ()):
                self._render_tracking_batch_blockers(exc)
            else:
                report = (
                    QCoreApplication.translate(
                        "CVMessages",
                        "Не удалось применить пакет трекинга · "
                        "sequence_tracking_batch_apply_failed · {value}",
                    ).format(value=str(exc)[:1024])
                )
                self._tracking_batch_report = report
                if self._snapshot is not None:
                    self._render_tracks(self._snapshot)
                self.status_label.setText(report)

    def _tracking_identity_command(
        self,
        *,
        selected_count: int,
        preview_name: str,
        apply_name: str,
    ):
        snapshot = self._snapshot
        adapter = self._tracking_review_adapter
        if snapshot is None or adapter is None:
            raise RuntimeError(QCoreApplication.translate(
                "CVMessages",
                "Модуль проверки трекинга не подключён.",
            ))
        candidate_ids = self._selected_accepted_tracking_ids()
        if len(candidate_ids) != selected_count:
            raise RuntimeError(
                QCoreApplication.translate(
                    "CVMessages",
                    "Для команды нужно выбрать принятых кандидатов: {selected_count}.",
                ).format(selected_count=selected_count)
            )
        preview = getattr(adapter, preview_name, None)
        apply_command = getattr(adapter, apply_name, None)
        if not callable(preview) or not callable(apply_command):
            raise RuntimeError(
                QCoreApplication.translate(
                    "CVMessages",
                    "Модуль проверки не поддерживает изменение идентичности.",
                )
            )
        return snapshot, candidate_ids, preview, apply_command

    def _render_tracking_identity_blocker(self, result) -> None:
        issues = tuple(getattr(result, "issue_codes", ()) or ())
        candidate_ids = tuple(getattr(result, "candidate_ids", ()) or ())
        candidate_id = str(getattr(result, "candidate_id", "") or "").strip()
        if candidate_id:
            candidate_ids = (candidate_id,)
        parts = [
            (
                QCoreApplication.translate(
                    "CVMessages",
                    "Изменение идентичности: {getattr}",
                ).format(getattr=getattr(getattr(result, 'status', None), 'value', 'failed'))
            ),
            ", ".join(issues) or "sequence_tracking_identity_command_failed",
        ]
        if candidate_ids:
            parts.append(QCoreApplication.translate("CVMessages", "кандидаты: ") + self._bounded_identity_list(candidate_ids))
        message = str(getattr(result, "message", "") or result).strip()
        if message:
            parts.append(message[:1024])
        report = " · ".join(parts)
        self._tracking_batch_report = report
        if self._snapshot is not None:
            self._render_tracks(self._snapshot)
        self.status_label.setText(report)

    def _complete_tracking_identity_command(
        self,
        *,
        operation: str,
        result,
    ) -> None:
        self._tracking_batch_plan = None
        self._tracking_batch_report = ""
        self._snapshot = self._view_model.reload_tracking_review()
        self._render(self._snapshot)
        self.status_label.setText(
            self.tr('Изменение «{0}» применено: версия {1}.').format(operation, result.revision)
        )

    def _preview_and_apply_tracking_reassign(self) -> None:
        try:
            snapshot, candidate_ids, preview_command, apply_command = (
                self._tracking_identity_command(
                    selected_count=1,
                    preview_name="preview_identity_reassign",
                    apply_name="apply_identity_reassign",
                )
            )
            target, accepted = QInputDialog.getText(
                self,
                self.tr("Переименовать объект трекинга"),
                self.tr("Новый идентификатор трека:"),
            )
            target = str(target or "").strip()
            if not accepted:
                return
            if not target:
                raise ValueError(QCoreApplication.translate(
                    "CVMessages",
                    "Новый идентификатор не может быть пустым.",
                ))
            preview = preview_command(
                snapshot.context,
                snapshot.selected_run_id,
                candidate_ids[0],
                target,
            )
            if not bool(getattr(preview, "eligible", False)):
                self._render_tracking_identity_blocker(preview)
                return
            answer = QMessageBox.question(
                self,
                self.tr("Подтвердить переименование"),
                self.tr(
                    "Кандидат: {candidate_id}\n"
                    "Трек: {source_track_id} → {target_track_id}\n"
                    "Версия: {revision} → {next_revision}\n\n"
                    "Сохранённое решение будет обновлено."
                ).format(
                    candidate_id=preview.candidate_id,
                    source_track_id=preview.source_track_id,
                    target_track_id=preview.target_track_id,
                    revision=preview.canonical_revision,
                    next_revision=preview.canonical_revision + 1,
                ),
                (QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No),
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self.status_label.setText(self.tr("Переименование отменено без изменений."))
                return
            result = apply_command(snapshot.context, preview)
            self._complete_tracking_identity_command(
                operation=QCoreApplication.translate("CVMessages", "переименование"),
                result=result,
            )
        except Exception as exc:
            self._render_tracking_identity_blocker(exc)

    def _preview_and_apply_tracking_merge(self) -> None:
        try:
            snapshot, candidate_ids, preview_command, apply_command = (
                self._tracking_identity_command(
                    selected_count=2,
                    preview_name="preview_identity_merge",
                    apply_name="apply_identity_merge",
                )
            )
            policy_items = (
                (self.tr("Запретить пересечение"), "reject"),
                (self.tr("Предпочесть основной трек"), "prefer_primary"),
                (self.tr("Предпочесть ручные данные"), "prefer_manual"),
            )
            policy, accepted = QInputDialog.getItem(
                self,
                self.tr("Объединить объекты трекинга"),
                self.tr("Правило пересечения:"),
                tuple(label for label, _value in policy_items),
                0,
                False,
            )
            if not accepted:
                return
            overlap_policy = dict(policy_items).get(str(policy or ""), "reject")
            preview = preview_command(
                snapshot.context,
                snapshot.selected_run_id,
                candidate_ids,
                overlap_policy=overlap_policy,
            )
            if not bool(getattr(preview, "eligible", False)):
                self._render_tracking_identity_blocker(preview)
                return
            answer = QMessageBox.question(
                self,
                self.tr("Подтвердить объединение"),
                self.tr(
                    "Основной: {primary_track_id}\n"
                    "Дополнительный: {secondary_track_id}\n"
                    "Правило пересечения: {overlap_policy}\n"
                    "Версия: {revision} → {next_revision}\n\n"
                    "Сохранённые решения для обоих объектов будут обновлены."
                ).format(
                    primary_track_id=preview.source_track_ids[0],
                    secondary_track_id=preview.source_track_ids[1],
                    overlap_policy=preview.overlap_policy,
                    revision=preview.canonical_revision,
                    next_revision=preview.canonical_revision + 1,
                ),
                (QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No),
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self.status_label.setText(self.tr("Объединение отменено без изменений."))
                return
            result = apply_command(snapshot.context, preview)
            self._complete_tracking_identity_command(
                operation=QCoreApplication.translate("CVMessages", "объединение"),
                result=result,
            )
        except Exception as exc:
            self._render_tracking_identity_blocker(exc)

    def _preview_and_apply_tracking_split(self) -> None:
        try:
            snapshot, candidate_ids, preview_command, apply_command = (
                self._tracking_identity_command(
                    selected_count=1,
                    preview_name="preview_identity_split",
                    apply_name="apply_identity_split",
                )
            )
            source_track = next(
                (item for item in snapshot.tracks if item.track_id == candidate_ids[0]),
                None,
            )
            if source_track is None:
                raise RuntimeError(
                    QCoreApplication.translate(
                        "CVMessages",
                        "Выбранный объект отсутствует в результатах запуска.",
                    )
                )
            target, accepted = QInputDialog.getText(
                self,
                self.tr("Разделить объект трекинга"),
                self.tr("Идентификатор нового трека:"),
            )
            target = str(target or "").strip()
            if not accepted:
                return
            if not target:
                raise ValueError(QCoreApplication.translate(
                    "CVMessages",
                    "Новый идентификатор не может быть пустым.",
                ))
            split_ordinal, accepted = QInputDialog.getInt(
                self,
                self.tr("Разделить объект трекинга"),
                self.tr("Первый кадр нового трека:"),
                (source_track.first_sequence + source_track.last_sequence + 1) // 2,
            )
            if not accepted:
                return
            preview = preview_command(
                snapshot.context,
                snapshot.selected_run_id,
                candidate_ids[0],
                split_ordinal,
                target,
            )
            if not bool(getattr(preview, "eligible", False)):
                self._render_tracking_identity_blocker(preview)
                return
            answer = QMessageBox.question(
                self,
                self.tr("Подтвердить разделение"),
                self.tr(
                    "Исходный трек: {source_track_id}\n"
                    "Получившиеся треки: {source_track_id}, {new_track_id}\n"
                    "Кадр разделения: {split_ordinal}\n"
                    "Наблюдения: слева {left_count}, справа {right_count}\n"
                    "Версия: {revision} → {next_revision}\n\n"
                    "Сохранённое решение будет обновлено."
                ).format(
                    source_track_id=preview.source_track_id,
                    new_track_id=preview.new_track_id,
                    split_ordinal=preview.split_ordinal,
                    left_count=preview.left_observation_count,
                    right_count=preview.right_observation_count,
                    revision=preview.canonical_revision,
                    next_revision=preview.canonical_revision + 1,
                ),
                (QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No),
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self.status_label.setText(self.tr("Разделение отменено без изменений."))
                return
            result = apply_command(snapshot.context, preview)
            self._complete_tracking_identity_command(
                operation=QCoreApplication.translate("CVMessages", "разделение"),
                result=result,
            )
        except Exception as exc:
            self._render_tracking_identity_blocker(exc)

    def _presentation_observation_changed(self) -> None:
        if self._rendering:
            return
        selected = self.result_observation_table.selectedItems()
        if not selected:
            return
        observation_item = self.result_observation_table.item(
            selected[0].row(),
            0,
        )
        observation_ref = str(observation_item.data(Qt.ItemDataRole.UserRole) or "")
        try:
            self.select_observation(observation_ref)
        except Exception as exc:
            self.status_label.setText(str(exc))

    def _on_timeline_diagnostic(self, message: str) -> None:
        normalized = str(message or "").strip()
        if normalized:
            self.status_label.setText(normalized)

    def _navigate_input(self, step: int) -> None:
        if self._snapshot is None:
            return
        try:
            anchor = self._view_model.input_navigation_anchor(step)
            if anchor is None:
                return
            context = self._snapshot.context
            scope = context.scope
            if scope is None:
                return
            self._scope_override = SequenceScope(
                scope.start_frame,
                scope.end_frame,
                anchor,
            )
            self.playhead_requested.emit(anchor)
            self.refresh_from_host()
        except Exception as exc:
            self.status_label.setText(str(exc))

    def _run_authored_method(self) -> None:
        if self._snapshot is None or self._execution_adapter is None:
            sequence_logger.warning(
                "Sequence run action blocked: snapshot=%s execution_adapter=%s",
                self._snapshot is not None,
                self._execution_adapter is not None,
            )
            return
        method = self._view_model.selected_method
        if method is None:
            sequence_logger.warning(
                "Sequence run action blocked: blocker=method_required"
            )
            self.status_label.setText(self.tr("В активном профиле нет выбранной операции."))
            return
        try:
            authored_ready, authored_issues = (
                self._authoring_adapter.execution_readiness(
                    self._snapshot.context,
                    method,
                )
            )
            sequence_logger.info(
                "Sequence run action started: provider=%s method=%s "
                "configuration_source=%s authored_issues=%s context_revision=%s",
                method.provider_id,
                method.method_id,
                "authored" if authored_ready else "defaults",
                authored_issues[:12],
                self._snapshot.context.context_revision,
            )
            self.start_prepared_execution(self.prepare_execution())
        except Exception as exc:
            sequence_logger.error(
                "Sequence run action failed: provider=%s method=%s "
                "error_type=%s error=%s",
                method.provider_id,
                method.method_id,
                type(exc).__name__,
                str(exc).replace("\n", " ")[:512],
            )
            self.status_label.setText(str(exc))
            self._render_execution_controls(self._snapshot)

    def _cancel_execution(self) -> None:
        if self._execution_adapter is None:
            return
        try:
            self._execution_adapter.cancel()
            self._cancel_requested_run_id = self._active_execution_run_id
            self.status_label.setText(
                self.tr("Отмена запрошена: обработка остановится после текущего кадра.")
            )
            self._execution_poll_timer.start()
        except Exception as exc:
            self.status_label.setText(str(exc))
        if self._snapshot is not None:
            self._render_execution_controls(self._snapshot)

    def _poll_execution_lifecycle(self) -> None:
        adapter = self._execution_adapter
        if adapter is None:
            self._execution_poll_timer.stop()
            return
        try:
            running = adapter.is_running
        except Exception as exc:
            self._execution_poll_timer.stop()
            sequence_logger.error(
                "Sequence execution lifecycle read failed: run_id=%s "
                "error_type=%s error=%s",
                self._active_execution_run_id or "unavailable",
                type(exc).__name__,
                str(exc).replace("\n", " ")[:512],
            )
            self.status_label.setText(self.tr('Жизненный цикл обработки недоступен: {0}').format(exc))
            return
        if running:
            if self._snapshot is not None:
                self._render_execution_controls(self._snapshot)
            progress = self._run_progress()
            if progress is not None and not self._cancel_requested_run_id:
                self.status_label.setText(
                    self.tr("Обработано кадров: {0} из {1}.").format(*progress)
                )
            return
        self._execution_poll_timer.stop()
        completed_run_id = self._active_execution_run_id
        cancel_requested = bool(completed_run_id) and completed_run_id == self._cancel_requested_run_id
        self._active_execution_run_id = ""
        self._cancel_requested_run_id = ""
        self.refresh_from_host()
        if completed_run_id and self._snapshot is not None:
            row = next(
                (
                    item
                    for item in self._snapshot.runs
                    if item.run_id == completed_run_id
                ),
                None,
            )
            if row is None:
                sequence_logger.warning(
                    "Sequence result unavailable after execution became idle: "
                    "run_id=%s inventory_runs=%s project_revision=%s "
                    "timeline_revision=%s",
                    completed_run_id,
                    len(self._snapshot.runs),
                    self._snapshot.context.project_revision,
                    self._snapshot.context.timeline_revision,
                )
                self._pending_result_reveal_run_id = ""
                self.status_label.setText(
                    self.tr("Обработка завершилась, но новый результат не найден "
                    "в текущем проекте и таймлайне.")
                )
            else:
                self._execution_outcomes[row.run_id] = self._run_outcome_text(
                    row, cancel_requested=cancel_requested)
                sequence_logger.info(
                    "Sequence result discovered after execution: run_id=%s "
                    "status=%s visited=%s requested=%s issues=%s stale=%s",
                    row.run_id,
                    row.status,
                    row.visited_count,
                    row.requested_count,
                    row.issue_count,
                    row.stale,
                )
                try:
                    self._snapshot = self._view_model.select_run(
                        completed_run_id
                    )
                    self._render(self._snapshot)
                    self._schedule_presentation_load()
                    self._reveal_execution_result(
                        completed_run_id,
                        loading=self._view_model.presentation_queries_deferred,
                    )
                except Exception as exc:
                    self._pending_result_reveal_run_id = ""
                    sequence_logger.error(
                        "Sequence result selection failed after execution: "
                        "run_id=%s error_type=%s error=%s",
                        completed_run_id,
                        type(exc).__name__,
                        str(exc).replace("\n", " ")[:512],
                    )
                    self.status_label.setText(
                        self.tr('Результат сохранён, но его не удалось открыть: {0}').format(exc)
                    )
                else:
                    sequence_logger.info(
                        "Sequence result selected for presentation: "
                        "run_id=%s deferred_presentation=%s",
                        completed_run_id,
                        self._view_model.presentation_queries_deferred,
                    )

    def _reveal_execution_result(
        self,
        run_id: str,
        *,
        loading: bool,
    ) -> None:
        if run_id != self._pending_result_reveal_run_id:
            return
        self.presentation_tabs.setCurrentIndex(1)
        self.content_scroll.ensureWidgetVisible(self.results_title, 0, 24)
        outcome = self._execution_outcomes.get(run_id) or self.tr("Обработка завершена.")
        self.status_label.setText(
            outcome + " "
            + (
                self.tr("Результат загружается.")
                if loading
                else self.tr("Результат открыт ниже.")
            )
        )
        self.status_label.setToolTip(self.tr("Запуск {0}").format(run_id))
        sequence_logger.info(
            "Sequence result revealed in workspace: run_id=%s loading=%s "
            "result_tab=%s scroll_value=%s",
            run_id,
            loading,
            self.presentation_tabs.currentIndex(),
            self.content_scroll.verticalScrollBar().value(),
        )
        if not loading:
            self._pending_result_reveal_run_id = ""

    def _on_timeline_viewport_changed(
        self,
        start_frame: int,
        end_frame: int,
    ) -> None:
        """Re-query only the bounded indexed viewport selected by Timeline."""

        request = self._view_model.presentation_request()
        if request is None:
            return
        try:
            viewport = self._view_model.set_presentation_viewport(
                int(start_frame),
                int(end_frame),
            )
            if not self._view_model.presentation_queries_deferred:
                context, run_id, context_digest = request
                selection = self._view_model.selection
                sample_request = self._view_model.sample_comparison_request()
                presentation = self._view_model.load_presentation(
                    context,
                    run_id,
                    viewport=viewport,
                    selection=selection,
                )
                sample_comparison = None
                if sample_request is not None:
                    baseline_ref, run_comparison, selection = sample_request
                    sample_comparison = self._view_model.load_sample_comparison(
                        context,
                        run_id,
                        presentation,
                        baseline_ref=baseline_ref,
                        run_comparison=run_comparison,
                        selection=selection,
                    )
                self._snapshot = self._view_model.apply_presentation(
                    context_digest=context_digest,
                    run_id=run_id,
                    presentation=presentation,
                    sample_comparison=sample_comparison,
                )
                self._render(self._snapshot)
                return
            self._schedule_presentation_load(viewport=viewport)
        except Exception as exc:
            self.status_label.setText(str(exc))

    def _schedule_presentation_load(
        self,
        *,
        viewport: tuple[int, int] | None = None,
    ) -> None:
        if not self._view_model.presentation_queries_deferred:
            return
        self._presentation_generation += 1
        request = self._view_model.presentation_request()
        if request is None:
            self._presentation_pending = None
            return
        context, run_id, context_digest = request
        if viewport is not None:
            viewport = self._view_model.set_presentation_viewport(
                int(viewport[0]),
                int(viewport[1]),
            )
        else:
            viewport = self._view_model.presentation_viewport()
        self._presentation_pending = (
            self._presentation_generation,
            context,
            run_id,
            context_digest,
            viewport,
            self._view_model.selection,
            self._view_model.sample_comparison_request(),
        )
        self._snapshot = self._view_model.begin_presentation_load(
            context_digest=context_digest,
            run_id=run_id,
            viewport=viewport,
        )
        self._render(self._snapshot)
        self._start_pending_presentation_load()

    def _start_pending_presentation_load(self) -> None:
        if (
            self._closing
            or self._presentation_inflight
            or self._presentation_pending is None
        ):
            return
        (
            generation,
            context,
            run_id,
            context_digest,
            viewport,
            selection,
            sample_comparison_request,
        ) = self._presentation_pending
        self._presentation_pending = None
        self._presentation_inflight = True
        QThreadPool.globalInstance().start(
            _SequencePresentationRunnable(
                generation=generation,
                context=context,
                run_id=run_id,
                context_digest=context_digest,
                viewport=viewport,
                selection=selection,
                sample_comparison_request=sample_comparison_request,
                loader=self._view_model.load_presentation,
                sample_comparison_loader=(self._view_model.load_sample_comparison),
                deliver=self._on_presentation_loaded,
            )
        )

    @Slot(object)
    def _on_presentation_loaded(
        self,
        values: tuple[_SequencePresentationWorkResult],
    ) -> None:
        result, = values
        self._presentation_inflight = False
        if not self._closing and result.generation == self._presentation_generation:
            if result.error:
                try:
                    self._snapshot = self._view_model.fail_presentation_load(
                        context_digest=result.context_digest,
                        run_id=result.run_id,
                        message=result.error,
                        viewport=result.viewport,
                    )
                    self._render(self._snapshot)
                    if result.run_id == self._pending_result_reveal_run_id:
                        self._pending_result_reveal_run_id = ""
                        self.status_label.setText(
                            self.tr('Результат {0} сохранён, но его представление не загрузилось: {1}').format(result.run_id, result.error)
                        )
                except RuntimeError as exc:
                    sequence_logger.warning(
                        "Sequence stale presentation failure discarded: "
                        "run_id=%s reason=%s",
                        result.run_id,
                        str(exc).replace("\n", " ")[:256],
                    )
            else:
                try:
                    self._snapshot = self._view_model.apply_presentation(
                        context_digest=result.context_digest,
                        run_id=result.run_id,
                        presentation=result.presentation,
                        sample_comparison=result.sample_comparison,
                    )
                    self._render(self._snapshot)
                    self._reveal_execution_result(
                        result.run_id,
                        loading=False,
                    )
                except RuntimeError as exc:
                    # Project/range/run changed while the worker was reading.
                    sequence_logger.info(
                        "Sequence stale presentation result discarded: "
                        "run_id=%s reason=%s",
                        result.run_id,
                        str(exc).replace("\n", " ")[:256],
                    )
        self._start_pending_presentation_load()

    def closeEvent(self, event) -> None:
        self._closing = True
        self._cancel_experiment_read_jobs()
        self._view_model.clear_saved_experiment()
        self.clear_replay_program_action()
        self._execution_poll_timer.stop()
        self._authoring_adapter.close_binding()
        self.inline_settings.release()
        if self._tracking_review_adapter is not None:
            close_review = getattr(
                self._tracking_review_adapter,
                "close_review",
                None,
            )
            if callable(close_review):
                close_review()
        self._presentation_generation += 1
        self._presentation_pending = None
        self._pending_result_reveal_run_id = ""
        if self._timeline_adapter is not None:
            self._timeline_adapter.cleanup()
            self._timeline_adapter = None
        if self._canvas_presentation_adapter is not None:
            self._canvas_presentation_adapter.clear(
                reason="Sequence workspace closed.",
                restore_layout=True,
            )
        super().closeEvent(event)
