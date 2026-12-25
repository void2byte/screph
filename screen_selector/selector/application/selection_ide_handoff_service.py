"""Lifecycle-owned handoff for newly created canvas elements.

The trigger is deliberately ``ElementController.element_created``.  Navigation
between existing elements is not a handoff event and must not fill an IDE queue.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QCoreApplication, QObject, QTimer
from PySide6.QtWidgets import QMessageBox, QStatusBar, QToolButton

from ide_interaction.codex_vscode.codex_vscode_launcher import (
    CODEX_BRIDGE_STARTUP_GRACE_MS,
)
from ide_interaction.settings_access import IdeInteractionSettingsPayload
from runtime.agent_hosts.general_stop import CODE as ALL_STOPPED, stopped_text
from ide_interaction.agent_handoff_v2.adapters import DeliveryResource
from ide_interaction.agent_handoff_v2.ids import new_opaque_id
from .selection_handoff_capture import capture_selection, SelectionCapture
from .selection_handoff_snapshot import SelectionSnapshot, prepare_selection_snapshot
from .handoff_jobs import handoff_jobs
from screen_selector.selector.persistence.project_location import resolve_code_project_location
from ide_interaction.agent_handoff_v2.targets import get_agent_ide_target

logger = logging.getLogger(__name__)

_RETRY_INTERVAL_MS = 500
_RETRY_TIMEOUT_SECONDS = (CODEX_BRIDGE_STARTUP_GRACE_MS / 1000.0) + 1.0
_ANNOTATION_WAIT_INTERVAL_MS = 250
_ANNOTATION_WAIT_TIMEOUT_SECONDS = 60.0
_CAPTURE_MEMORY_BYTES = 64 * 1024 * 1024
_MARKER_INTERVAL_MS = 300
_MARKER_TIMEOUT_SECONDS = 600.0
_SAFE_UNMATERIALIZED_RETAIN_CODES = frozenset(
    {
        "adapter_launch_failed",
        "adapter_unavailable",
        "adapter_version_unsupported",
    }
)


class _SelectionSnapshotConfigurationError(ValueError):
    """User-actionable selection handoff configuration error."""


@dataclass(frozen=True)
class _DeferredSelection:
    snapshot: SelectionSnapshot
    deadline: float


class SelectionIdeHandoffService(QObject):
    """Send immutable snapshots of newly created elements to the selected IDE."""

    def __init__(
        self,
        main_window: Any,
        *,
        sender_factories: dict[str, Callable[[], Any]] | None = None,
    ) -> None:
        parent = main_window if isinstance(main_window, QObject) else None
        super().__init__(parent)
        self.main_window = main_window
        self._sender_factories = dict(sender_factories or {})
        self._senders: dict[str, Any] = {}
        self._captures: dict[str, SelectionCapture] = {}
        self._jobs = handoff_jobs(main_window)
        self._dispatching = False
        self._handled_element_ids: set[str] = set()
        self._awaiting_annotations: dict[str, float] = {}
        self._confirmed_annotation_texts: dict[str, str] = {}
        self._pending_snapshots: list[_DeferredSelection] = []
        self._active_marker_request: Path | None = None
        self._active_marker_label = ""
        self._active_marker_last_status = ""
        self._active_marker_deadline = 0.0
        self._retained_after_startup_timeout = False
        self._unsent_indicator_button: QToolButton | None = None
        self._project_transition_suspended = False
        self._project_transition_suspended_at = 0.0
        self._project_epoch = 0
        self._selection_context_ids: dict[str, str] = {}
        self._selection_context_created_at: dict[str, str] = {}

        self._retry_timer = QTimer(self)
        self._retry_timer.setInterval(_RETRY_INTERVAL_MS)
        self._retry_timer.timeout.connect(self._retry_pending_codex_handoff)

        self._annotation_wait_timer = QTimer(self)
        self._annotation_wait_timer.setInterval(_ANNOTATION_WAIT_INTERVAL_MS)
        self._annotation_wait_timer.timeout.connect(self._poll_annotation_waits)

        self._marker_timer = QTimer(self)
        self._marker_timer.setInterval(_MARKER_INTERVAL_MS)
        self._marker_timer.timeout.connect(self._poll_latest_codex_marker)

    @property
    def pending_unmaterialized_count(self) -> int:
        return len(self._pending_snapshots) + len(self._awaiting_annotations)

    def handle_element_created(self, element_id: object) -> None:
        """Stage one explicit creation until its voice annotation is resolved."""

        if self._project_transition_suspended:
            return
        settings = self._load_settings()
        if not bool(settings.send_to_ide_enabled):
            return
        normalized_id = str(element_id or "").strip()
        if not normalized_id or self._element_for_id(normalized_id) is None:
            self._show_status(
                QCoreApplication.translate('SelectionIdeHandoffService',
                    "Новая область не передана в IDE: данные созданного "
                    "элемента недоступны."
                )
            )
            return
        if normalized_id in self._handled_element_ids:
            return
        if len(self._captures) >= 32:
            self._show_status(QCoreApplication.translate('SelectionIdeHandoffService', "Передача области отложена: завершите ожидающие описания областей."))
            return
        remaining = _CAPTURE_MEMORY_BYTES - sum(
            capture.image.sizeInBytes() for capture in self._captures.values() if capture.image is not None)
        self._captures[normalized_id] = capture_selection(
            self.main_window, self._element_for_id(normalized_id), max_pixels=max(0, remaining // 4))
        self._handled_element_ids.add(normalized_id)
        self._awaiting_annotations[normalized_id] = (
            time.monotonic() + _ANNOTATION_WAIT_TIMEOUT_SECONDS
        )
        self._annotation_wait_timer.start()
        self._show_status(
            QCoreApplication.translate('SelectionIdeHandoffService',
                "Новая область создана. Передача в IDE начнётся после "
                "подтверждения голосового описания."
            )
        )

    def handle_voice_annotation_updated(self, delivery) -> None:
        from screen_selector.selector.integrations.voice.target_authority import VoiceDelivery
        if (not isinstance(delivery, VoiceDelivery) or not delivery.is_current(self.main_window)
                or delivery.request.target is None or delivery.request.target.kind != "element"):
            return
        self.handle_annotation_updated(delivery.request.target.target_id, delivery.text)

    def handle_voice_annotation_cancelled(self, request) -> None:
        from screen_selector.selector.integrations.voice.target_authority import VoiceRequest
        if (not isinstance(request, VoiceRequest) or not request.is_current(self.main_window)
                or request.target is None or request.target.kind != "element"):
            return
        self.handle_annotation_cancelled(request.target.target_id)

    def handle_annotation_updated(self, element_id: object, text: str) -> None:
        """Finalize a staged snapshot after the canonical description update."""

        normalized_id = str(element_id or "").strip()
        if normalized_id not in self._awaiting_annotations:
            return
        normalized_text = str(text or "").strip()
        if self._project_transition_suspended:
            self._confirmed_annotation_texts[normalized_id] = normalized_text
            return
        element = self._element_for_id(normalized_id)
        canonical_text = str(
            getattr(element, "description_human", "") or ""
        ).strip()
        if element is None or canonical_text != normalized_text:
            self._confirmed_annotation_texts[normalized_id] = normalized_text
            logger.warning(
                "Voice annotation confirmation arrived before its canonical "
                "model update: element_id=%s",
                normalized_id,
            )
            self._show_status(
                QCoreApplication.translate('SelectionIdeHandoffService',
                    "Голосовое описание распознано, но его canonical-обновление "
                    "ещё не подтверждено. Передача в IDE ожидает модель."
                )
            )
            return
        self._awaiting_annotations.pop(normalized_id, None)
        self._confirmed_annotation_texts.pop(normalized_id, None)
        self._sync_annotation_wait_timer()
        self._finalize_staged_element(normalized_id)

    def handle_annotation_cancelled(self, element_id: object) -> None:
        """Finalize a staged ROI immediately after an explicit VA cancel."""

        normalized_id = str(element_id or "").strip()
        if normalized_id not in self._awaiting_annotations:
            return
        self._awaiting_annotations.pop(normalized_id, None)
        self._confirmed_annotation_texts.pop(normalized_id, None)
        self._sync_annotation_wait_timer()
        if self._project_transition_suspended:
            return
        sent = self._finalize_staged_element(normalized_id)
        if sent:
            self._show_status(
                QCoreApplication.translate('SelectionIdeHandoffService',
                    "Голосовое описание отменено. Текущий canonical snapshot "
                    "новой области передан в IDE."
                )
            )

    def _poll_annotation_waits(self) -> None:
        if self._project_transition_suspended:
            return
        now = time.monotonic()
        canonical_ready: list[str] = []
        for element_id, expected_text in self._confirmed_annotation_texts.items():
            element = self._element_for_id(element_id)
            canonical_text = str(
                getattr(element, "description_human", "") or ""
            ).strip()
            if element is not None and canonical_text == expected_text:
                canonical_ready.append(element_id)
        for element_id in canonical_ready:
            self._awaiting_annotations.pop(element_id, None)
            self._confirmed_annotation_texts.pop(element_id, None)
            self._finalize_staged_element(element_id)

        expired = [
            element_id
            for element_id, deadline in self._awaiting_annotations.items()
            if now >= deadline
        ]
        for element_id in expired:
            self._awaiting_annotations.pop(element_id, None)
            if element_id in self._confirmed_annotation_texts:
                self._confirmed_annotation_texts.pop(element_id, None)
                self._show_status(
                    QCoreApplication.translate('SelectionIdeHandoffService',
                        "Новая область не передана в IDE: подтверждённое "
                        "голосовое описание не попало в canonical-модель."
                    )
                )
            else:
                self._finalize_staged_element(
                    element_id,
                    annotation_timed_out=True,
                )
        self._sync_annotation_wait_timer()

    def _sync_annotation_wait_timer(self) -> None:
        if self._awaiting_annotations:
            if not self._annotation_wait_timer.isActive():
                self._annotation_wait_timer.start()
        else:
            self._annotation_wait_timer.stop()

    def _finalize_staged_element(
        self,
        element_id: str,
        *,
        annotation_timed_out: bool = False,
    ) -> bool:
        capture = self._captures.pop(element_id, None)
        settings = self._load_settings()
        if not bool(settings.send_to_ide_enabled):
            return False
        try:
            snapshot = self._snapshot_for_element(element_id, settings)
        except _SelectionSnapshotConfigurationError as exc:
            self._show_status(str(exc))
            return False
        if snapshot is None:
            self._show_status(
                QCoreApplication.translate('SelectionIdeHandoffService',
                    "Новая область не передана в IDE: она удалена или её "
                    "данные больше недоступны."
                )
            )
            return False
        if annotation_timed_out:
            self._show_status(
                QCoreApplication.translate('SelectionIdeHandoffService',
                    "Голосовое описание не подтверждено за 60 секунд. "
                    "Screph передаёт текущий снимок новой области."
                )
            )
        if capture is not None and capture.geometry.to_payload() != snapshot.task_context["element"]["geometry"]:
            self._show_status(QCoreApplication.translate('SelectionIdeHandoffService', "Передача области отменена: форма изменилась после создания. Повторите передачу."))
            return False
        from dataclasses import replace
        from PySide6.QtWidgets import QWidget
        from ide_interaction.project_handoff_choice import choose_project_file_policy
        mode = choose_project_file_policy(
            self.main_window.settings_manager,
            self.main_window if isinstance(self.main_window, QWidget) else None)
        if mode is None:
            return False
        snapshot = replace(snapshot, project_file_policy=mode)
        def execute(_request, token):
            token.checkpoint()
            return prepare_selection_snapshot(snapshot, capture)
        def finished(result):
            if self._project_transition_suspended or not self._snapshot_is_current(snapshot):
                return
            if result.ok:
                self._dispatch_snapshot(result.value, allow_deferred_retry=True)
            else:
                self._show_status(str(result.error.message if result.error else "Selection preparation failed"))
        self._jobs.submit(self, execute, finished,
                          current=lambda: not self._project_transition_suspended and self._snapshot_is_current(snapshot))
        return False

    def _load_settings(self) -> IdeInteractionSettingsPayload:
        return IdeInteractionSettingsPayload.load(
            getattr(self.main_window, "settings_manager", None),
            context="SelectionIdeHandoffService",
        )

    def _element_for_id(self, element_id: object) -> Any | None:
        normalized = str(element_id or "").strip()
        if not normalized:
            return None
        canvas = getattr(self.main_window, "canvas_controller", None)
        elements = getattr(canvas, "elements_cache", None)
        if isinstance(elements, dict):
            return elements.get(normalized)
        graph = getattr(canvas, "graph_manager", None)
        elements = getattr(graph, "elements", None)
        return elements.get(normalized) if isinstance(elements, dict) else None

    def _project_label(self) -> str:
        canvas = getattr(self.main_window, "canvas_controller", None)
        explicit = str(getattr(canvas, "current_project_name", "") or "").strip()
        if explicit:
            return explicit
        raw_path = str(
            getattr(canvas, "current_project_file_path", "") or ""
        ).strip()
        return Path(raw_path).stem if raw_path else ""

    @staticmethod
    def _element_type(element: Any) -> str:
        value = getattr(element, "element_type", "")
        return str(getattr(value, "value", value) or "")

    def _freshness_fingerprint(
        self,
        *,
        element: Any,
        settings_fingerprint: tuple[str, ...],
        canonical_project_path: Path,
    ) -> tuple[Any, ...]:
        try:
            canonical_stat = canonical_project_path.stat()
            canonical_token = (
                str(canonical_project_path.resolve()),
                int(canonical_stat.st_size),
                int(canonical_stat.st_mtime_ns),
            )
        except OSError:
            canonical_token = (str(canonical_project_path), -1, -1)
        return (
            self._project_epoch,
            str(getattr(element, "id", "") or ""),
            str(getattr(element, "description_human", "") or ""),
            str(getattr(element, "name", "") or ""),
            self._element_type(element),
            element.geometry_v1.content_hash,
            json.dumps({k: v for k, v in (element.properties or {}).items() if k.startswith("geometry_source_")}, sort_keys=True),
            int(getattr(element, "x1", 0)),
            int(getattr(element, "y1", 0)),
            int(getattr(element, "x2", 0)),
            int(getattr(element, "y2", 0)),
            int(getattr(element, "geometry_revision", 0) or 0),
            str(getattr(element, "parent_id", "") or ""),
            tuple(
                str(item)
                for item in list(
                    getattr(element, "children_ids", []) or []
                )
            ),
            tuple(settings_fingerprint),
            canonical_token,
        )

    def _element_payload(self, element):
        geometry = element.geometry_v1.to_payload()
        return {
            "coordinate_contract": {k: geometry[k] for k in ("space", "units", "origin")},
            "element": {
                "id": str(element.id), "uuid": str(element.uuid_val or ""),
                "name": str(element.name or ""), "element_type": self._element_type(element),
                "description_human": str(element.description_human or ""),
                "geometry": geometry, "parent_id": str(element.parent_id or ""),
                "children_ids": [str(item) for item in element.children_ids or []],
            },
        }

    def _snapshot_for_element(
        self,
        element_id: object,
        settings: IdeInteractionSettingsPayload,
    ) -> SelectionSnapshot | None:
        element = self._element_for_id(element_id)
        if element is None:
            return None
        selected_ide = str(settings.selected_ide or "").strip().lower()
        try:
            target = get_agent_ide_target(selected_ide)
        except Exception as exc:
            logger.warning("Unsupported selection IDE target: %s", selected_ide)
            raise _SelectionSnapshotConfigurationError(
                QCoreApplication.translate('SelectionIdeHandoffService',
                    "Новая область не передана: выберите поддерживаемую "
                    "целевую IDE в настройках."
                )
            ) from exc
        if not target.selection_supported:
            raise _SelectionSnapshotConfigurationError(
                QCoreApplication.translate('SelectionIdeHandoffService',
                    "Новая область не передана: выбранная IDE не поддерживает "
                    "typed selection handoff."
                )
            )
        target_workspace = ""
        settings_fingerprint: tuple[str, ...] = ()
        if selected_ide == "codex_vscode":
            from ide_interaction.launcher_settings import (
                load_codex_vscode_launcher_settings,
            )

            launcher_settings = load_codex_vscode_launcher_settings(
                getattr(self.main_window, "settings_manager", None),
                context="SelectionIdeHandoffService.snapshot",
            )
            target_workspace = str(launcher_settings.workspace)
            if (
                not launcher_settings.workspace_text
                or not launcher_settings.workspace.is_absolute()
            ):
                logger.warning(
                    "Codex selection handoff requires an absolute workspace: %r",
                    launcher_settings.workspace_text,
                )
                raise _SelectionSnapshotConfigurationError(
                    QCoreApplication.translate('SelectionIdeHandoffService',
                        "Новая область не передана: укажите абсолютный workspace "
                        "Codex VS Code в настройках IDE."
                    )
                )
            settings_fingerprint = (
                str(launcher_settings.executable_path),
                target_workspace,
                str(launcher_settings.extra_args_raw),
                str(settings.codex_vscode_readiness_strategy),
                str(settings.codex_vscode_readiness_fixed_delay_ms),
                str(settings.default_projection_strategy),
            )
        canvas = getattr(self.main_window, "canvas_controller", None)
        canonical_project_path = Path(
            str(
                getattr(canvas, "current_project_file_path", "")
                or ""
            ).strip()
        )
        if (
            not canonical_project_path.is_absolute()
            or not canonical_project_path.is_file()
        ):
            raise _SelectionSnapshotConfigurationError(
                QCoreApplication.translate('SelectionIdeHandoffService',
                    "Новая область не передана: сначала сохраните canonical "
                    "project JSON."
                )
            )
        try:
            location = resolve_code_project_location(canonical_project_path)
            canonical_project_path = location.canonical_path
        except (ValueError, OSError) as exc:
            raise _SelectionSnapshotConfigurationError(str(exc)) from exc
        if selected_ide == "pearai":
            from ide_interaction.launcher_settings import (
                load_pearai_launcher_settings,
            )

            launcher_settings = load_pearai_launcher_settings(
                getattr(self.main_window, "settings_manager", None),
                context="SelectionIdeHandoffService.snapshot",
            )
            target_workspace = str(launcher_settings.workspace)
            if (
                not launcher_settings.workspace_text
                or not launcher_settings.workspace.is_absolute()
            ):
                raise _SelectionSnapshotConfigurationError(
                    QCoreApplication.translate('SelectionIdeHandoffService',
                        "Новая область не передана: укажите абсолютный "
                        "workspace PearAI в настройках IDE."
                    )
                )
            settings_fingerprint = (
                str(launcher_settings.executable_path),
                target_workspace,
                str(launcher_settings.extra_args_raw),
                str(settings.default_projection_strategy),
            )
        elif selected_ide in {"trae", "codegen", "generic_manual", "codex_cli"}:
            target_workspace = str(location.workspace_root)
            settings_fingerprint = (
                selected_ide,
                target_workspace,
                str(settings.default_projection_strategy),
            )
        payload = self._element_payload(
            element,
        )
        item = payload["element"]
        normalized_element_id = str(item["id"])
        selection_id = self._selection_context_ids.setdefault(
            normalized_element_id,
            new_opaque_id(),
        )
        created_at = self._selection_context_created_at.setdefault(
            normalized_element_id,
            datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        )
        task_context = {
            "selection_id": selection_id, "project_epoch": self._project_epoch,
            "coordinate_contract": payload["coordinate_contract"], "element": item,
            "created_at": created_at,
        }
        return SelectionSnapshot(
            element_id=str(getattr(element, "id", "") or ""),
            selected_ide=selected_ide,
            target_workspace=target_workspace,
            settings_fingerprint=settings_fingerprint,
            task_label=QCoreApplication.translate('SelectionIdeHandoffService', "новая область: ")
            + str(item["name"] or item["id"]),
            canonical_project_path=str(canonical_project_path.resolve()),
            task_context=task_context,
            delivery_resources=(),
            freshness_fingerprint=self._freshness_fingerprint(
                element=element,
                settings_fingerprint=settings_fingerprint,
                canonical_project_path=canonical_project_path,
            ),
        )

    def _sender_for(self, selected_ide: str) -> Any:
        cached = self._senders.get(selected_ide)
        if cached is not None:
            return cached
        factory = self._sender_factories.get(selected_ide)
        if factory is None:
            settings_manager = getattr(self.main_window, "settings_manager", None)
            if selected_ide == "codex_vscode":
                from ide_interaction.codex_vscode.from_savearea_to_codex_vscode import (
                    SaveAreaToCodexVSCode,
                )

                factory = lambda: SaveAreaToCodexVSCode(settings_manager)
            elif selected_ide == "trae":
                from ide_interaction.trae.from_savearea_to_trae import SaveAreaToTrae

                factory = lambda: SaveAreaToTrae(settings_manager)
            elif selected_ide == "pearai":
                from ide_interaction.pearai.from_savearea_to_pearai import (
                    SaveAreaToPearAI,
                )

                factory = lambda: SaveAreaToPearAI(settings_manager)
            elif selected_ide == "codegen":
                from ide_interaction.codegen.from_savearea_to_codegen import (
                    SaveAreaToScrephCode,
                )

                factory = lambda: SaveAreaToScrephCode(settings_manager)
            elif selected_ide == "codex_cli":
                from ide_interaction.codex_cli import SaveAreaToCodexCLI
                factory = lambda: SaveAreaToCodexCLI(settings_manager)
            elif selected_ide == "generic_manual":
                from ide_interaction.generic_manual import (
                    SaveAreaToGenericManual,
                )

                factory = lambda: SaveAreaToGenericManual(settings_manager)
            else:
                raise ValueError(f"Unsupported selection IDE: {selected_ide}")
        sender = factory()
        self._senders[selected_ide] = sender
        return sender

    def _attempt_dispatch(
        self,
        snapshot: SelectionSnapshot,
        *,
        after_bridge_start: bool = False,
        sender=None, checkpoint=lambda: None,
    ) -> tuple[bool, str, Path | None, str]:
        try:
            checkpoint()
            sender = sender or self._sender_for(snapshot.selected_ide)
            method = getattr(sender, "send_selection_v2", None)
            if not callable(method):
                raise TypeError(
                    f"selection adapter {snapshot.selected_ide} has no v2 boundary"
                )
            success = bool(
                method(
                    canonical_project_path=Path(
                        snapshot.canonical_project_path
                    ),
                    workspace=Path(snapshot.target_workspace),
                    task_context=dict(snapshot.task_context),
                    delivery_resources=tuple(snapshot.delivery_resources),
                    project_file_policy=snapshot.project_file_policy,
                    after_bridge_start=after_bridge_start,
                    **({"checkpoint": checkpoint} if snapshot.selected_ide == "codex_cli" else {}),
                )
            )
            error_code = str(getattr(sender, "last_error_code", "") or "")
            request_path = getattr(sender, "last_request_path", None)
            return (
                success,
                error_code,
                Path(request_path) if request_path else None,
                str(getattr(sender, "last_presentation", "")),
            )
        except Exception:
            logger.exception(
                "Failed to hand off newly created element %s to %s",
                snapshot.element_id,
                snapshot.selected_ide,
            )
            return False, "adapter_request_invalid", None, ""

    def _dispatch_snapshot(
        self,
        snapshot: SelectionSnapshot,
        *,
        allow_deferred_retry: bool,
    ) -> bool:
        if self._project_transition_suspended:
            return False
        if (
            allow_deferred_retry
            and snapshot.selected_ide == "codex_vscode"
            and self._pending_snapshots
        ):
            self._enqueue_deferred_snapshot(snapshot)
            if not self._retained_after_startup_timeout:
                self._retry_timer.start()
            self._update_unsent_indicator()
            self._show_status(
                (
                    QCoreApplication.translate('SelectionIdeHandoffService',
                        "Codex Bridge уже запускается. Снимок новой области "
                        "добавлен в локальную FIFO-очередь: "
                    )
                    if not self._retained_after_startup_timeout
                    else QCoreApplication.translate('SelectionIdeHandoffService',
                        "Снимок новой области добавлен к неотправленным ROI "
                        "текущей сессии: "
                    )
                )
                + str(len(self._pending_snapshots))
            )
            return False
        sender = self._sender_for(snapshot.selected_ide)
        def execute(_request, token):
            return self._attempt_dispatch(snapshot, sender=sender, checkpoint=token.checkpoint)
        def finished(result):
            if self._project_transition_suspended or not self._snapshot_is_current(snapshot):
                return
            if result.ok:
                self._complete_dispatch(snapshot, result.value, allow_deferred_retry=allow_deferred_retry)
            else:
                self._show_dispatch_failure(snapshot.selected_ide, str(result.error.message if result.error else "dispatch_failed"))
        self._jobs.submit(self, execute, finished,
                          current=lambda: not self._project_transition_suspended and self._snapshot_is_current(snapshot))
        return False

    def _complete_dispatch(self, snapshot, outcome, *, allow_deferred_retry):
        success, error_code, request_path, presentation = outcome
        if success:
            if snapshot.selected_ide == "codex_vscode":
                self._show_status(
                    QCoreApplication.translate('SelectionIdeHandoffService',
                        "Новая область поставлена в очередь Codex. В VS Code "
                        "выполните Prepare/Retry, проверьте composer и нажмите Send."
                    )
                )
                if request_path is not None:
                    self.watch_codex_request(
                        request_path,
                        task_label=snapshot.task_label,
                    )
            elif snapshot.selected_ide == "trae":
                self._show_status(
                    QCoreApplication.translate('SelectionIdeHandoffService',
                        "Команда ввода новой области отправлена в выбранное "
                        "окно Trae. Проверьте нужный чат."
                    )
                )
            elif snapshot.selected_ide == "pearai":
                self._show_status(
                    QCoreApplication.translate('SelectionIdeHandoffService',
                        "Typed selection task записан в очередь PearAI. "
                        "Проверьте целевой чат перед отправкой."
                    )
                )
            elif snapshot.selected_ide == "codex_cli":
                if presentation == "desktop":
                    self._show_status(QCoreApplication.translate('SelectionIdeHandoffService', "Область подготовлена для Codex Desktop. Проверьте аккаунт, модель и текст, затем нажмите Send."))
                else:
                    from ide_interaction.codex_session_ui import show_coding_session
                    show_coding_session(self.main_window, snapshot.target_workspace)
                    self._show_status(QCoreApplication.translate('SelectionIdeHandoffService', "Новая область передана Codex. Ход выполнения доступен в окне Codex."))
            elif snapshot.selected_ide == "codegen":
                self._show_status(
                    QCoreApplication.translate('SelectionIdeHandoffService',
                        "Typed selection task передан в Screph Code/OpenHands. "
                        "Ход выполнения и результат видны в окне Screph Code."
                    )
                )
            else:
                self._show_status(
                    QCoreApplication.translate('SelectionIdeHandoffService',
                        "Manual selection bundle подготовлен. Откройте request "
                        "JSON, приложите перечисленные файлы и отправьте prompt "
                        "в выбранной agent IDE вручную."
                    )
                )
            return True

        if (
            snapshot.selected_ide == "codex_vscode"
            and error_code == "adapter_starting"
            and allow_deferred_retry
        ):
            self._enqueue_deferred_snapshot(snapshot)
            self._retry_timer.start()
            self._show_status(
                QCoreApplication.translate('SelectionIdeHandoffService',
                    "Codex Bridge запускается. Screph поставит снимок новой "
                    "области в очередь после готовности, если данные области, "
                    "проект и настройки не изменятся."
                )
            )
            return False

        if (
            snapshot.selected_ide == "codex_vscode"
            and request_path is None
            and error_code in _SAFE_UNMATERIALIZED_RETAIN_CODES
        ):
            self._enqueue_deferred_snapshot(snapshot)
            self._retained_after_startup_timeout = True
            self._retry_timer.stop()
            self._update_unsent_indicator()
            self._show_status(
                QCoreApplication.translate('SelectionIdeHandoffService',
                    "Request Codex ещё не создан. Снимок ROI сохранён в "
                    "текущей сессии: исправьте IDE/bridge и используйте "
                    "постоянную кнопку Codex без перерисовки области."
                )
                + f" [{error_code}]"
            )
            return False

        self._show_dispatch_failure(snapshot.selected_ide, error_code)
        return False

    def _snapshot_is_current(self, expected: SelectionSnapshot) -> bool:
        settings = self._load_settings()
        if not bool(settings.send_to_ide_enabled):
            return False
        element = self._element_for_id(expected.element_id)
        if element is None:
            return False
        selected_ide = str(settings.selected_ide or "").strip().lower()
        if selected_ide != expected.selected_ide:
            return False
        if selected_ide == "codex_vscode":
            from ide_interaction.launcher_settings import (
                load_codex_vscode_launcher_settings,
            )

            launcher_settings = load_codex_vscode_launcher_settings(
                getattr(self.main_window, "settings_manager", None),
                context="SelectionIdeHandoffService.freshness",
            )
            settings_fingerprint = (
                str(launcher_settings.executable_path),
                str(launcher_settings.workspace),
                str(launcher_settings.extra_args_raw),
                str(settings.codex_vscode_readiness_strategy),
                str(settings.codex_vscode_readiness_fixed_delay_ms),
                str(settings.default_projection_strategy),
            )
        else:
            settings_fingerprint = (
                selected_ide,
                expected.target_workspace,
                str(settings.default_projection_strategy),
            )
        return expected.freshness_fingerprint == self._freshness_fingerprint(
            element=element,
            settings_fingerprint=settings_fingerprint,
            canonical_project_path=Path(expected.canonical_project_path),
        )

    def _enqueue_deferred_snapshot(self, snapshot: SelectionSnapshot) -> None:
        for index, item in enumerate(self._pending_snapshots):
            if item.snapshot.element_id != snapshot.element_id:
                continue
            self._pending_snapshots[index] = _DeferredSelection(
                snapshot=snapshot,
                deadline=max(
                    item.deadline,
                    time.monotonic() + _RETRY_TIMEOUT_SECONDS,
                ),
            )
            self._update_unsent_indicator()
            return
        self._pending_snapshots.append(
            _DeferredSelection(
                snapshot=snapshot,
                deadline=time.monotonic() + _RETRY_TIMEOUT_SECONDS,
            )
        )
        self._update_unsent_indicator()

    def _retry_pending_codex_handoff(self) -> None:
        if self._project_transition_suspended or self._dispatching:
            return
        if not self._pending_snapshots:
            self._sync_retry_timer()
            return
        pending = self._pending_snapshots[0]
        snapshot = pending.snapshot
        if not self._snapshot_is_current(snapshot):
            self._pending_snapshots.pop(0)
            if not self._pending_snapshots:
                self._retained_after_startup_timeout = False
            self._sync_retry_timer()
            self._update_unsent_indicator()
            self._show_status(
                QCoreApplication.translate('SelectionIdeHandoffService',
                    "Автоповтор передачи в Codex отменён: данные новой области, "
                    "проект или настройки изменились."
                )
            )
            return
        if time.monotonic() >= pending.deadline:
            self._retained_after_startup_timeout = True
            self._retry_timer.stop()
            self._update_unsent_indicator()
            self._show_status(
                QCoreApplication.translate('SelectionIdeHandoffService',
                    "Codex Bridge не успел запуститься. Снимки новых областей "
                    "сохранены в текущей сессии Screph; нажмите постоянную "
                    "кнопку Codex в "
                    "status bar, чтобы открыть IDE и повторить без перерисовки ROI."
                )
            )
            return

        self._retry_one(snapshot, after_bridge_start=True)

    def _retry_one(self, snapshot, *, after_bridge_start):
        if self._dispatching:
            return
        self._dispatching = True
        sender = self._sender_for(snapshot.selected_ide)
        epoch = self._project_epoch
        def execute(_request, token):
            return self._attempt_dispatch(snapshot, sender=sender, checkpoint=token.checkpoint,
                                          after_bridge_start=after_bridge_start)
        def finished(result):
            self._dispatching = False
            if self._project_epoch != epoch or self._project_transition_suspended:
                return
            success, error_code, request_path, presentation = result.value if result.ok else (False, "dispatch_failed", None, "")
            if success:
                self._pending_snapshots = [p for p in self._pending_snapshots if p.snapshot is not snapshot]
                self._retained_after_startup_timeout = False
                self._complete_dispatch(snapshot, (success, error_code, request_path, presentation), allow_deferred_retry=False)
                QTimer.singleShot(0, self._retry_pending_codex_handoff)
            elif error_code != "adapter_starting":
                self._retained_after_startup_timeout = True
                self._show_dispatch_failure(snapshot.selected_ide, error_code)
            self._sync_retry_timer()
            self._update_unsent_indicator()
        self._jobs.submit(self, execute, finished,
                          current=lambda: self._project_epoch == epoch and not self._project_transition_suspended
                          and self._snapshot_is_current(snapshot))

    def retry_retained_codex_handoffs(self) -> None:
        """A user retry gets a fresh startup deadline; it never rebuilds stale ROIs."""
        if self._project_transition_suspended or self._dispatching:
            return
        self._pending_snapshots = [p for p in self._pending_snapshots if self._snapshot_is_current(p.snapshot)]
        now = time.monotonic()
        self._pending_snapshots = [_DeferredSelection(p.snapshot, now + _RETRY_TIMEOUT_SECONDS)
                                   for p in self._pending_snapshots]
        self._retained_after_startup_timeout = False
        self._update_unsent_indicator()
        if self._pending_snapshots:
            self._retry_one(self._pending_snapshots[0].snapshot, after_bridge_start=False)
        else:
            self._sync_retry_timer()

    def _unsent_indicator(self) -> QToolButton | None:
        if self._unsent_indicator_button is not None:
            return self._unsent_indicator_button
        status_bar_getter = getattr(self.main_window, "statusBar", None)
        if not callable(status_bar_getter):
            return None
        status_bar = status_bar_getter()
        if not isinstance(status_bar, QStatusBar):
            return None
        button = QToolButton(status_bar)
        button.setObjectName("selectionIdeUnsentStatusButton")
        button.setAutoRaise(True)
        button.setVisible(False)
        button.clicked.connect(self._show_unsent_actions)
        status_bar.addPermanentWidget(button)
        self._unsent_indicator_button = button
        return button

    def _show_unsent_actions(self) -> None:
        count = len(self._pending_snapshots)
        if count <= 0:
            self._update_unsent_indicator()
            return
        box = QMessageBox(self.main_window)
        box.setWindowTitle(QCoreApplication.translate('SelectionIdeHandoffService', "Неотправленные области Codex"))
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText(
            QCoreApplication.translate('SelectionIdeHandoffService',
                "В текущей сессии Screph ожидают передачи снимки ROI: "
            )
            + str(count)
        )
        box.setInformativeText(
            QCoreApplication.translate('SelectionIdeHandoffService',
                "Можно открыть/проверить Codex VS Code и повторить без "
                "перерисовки областей либо отменить эти передачи."
            )
        )
        retry_button = box.addButton(
            QCoreApplication.translate('SelectionIdeHandoffService', "Открыть IDE и повторить"),
            QMessageBox.ButtonRole.AcceptRole,
        )
        discard_button = box.addButton(
            QCoreApplication.translate('SelectionIdeHandoffService', "Отменить передачи"),
            QMessageBox.ButtonRole.DestructiveRole,
        )
        box.addButton(QMessageBox.StandardButton.Close)
        box.exec()
        clicked = box.clickedButton()
        if clicked is retry_button:
            self.retry_retained_codex_handoffs()
        elif clicked is discard_button:
            self.discard_retained_codex_handoffs()

    def discard_retained_codex_handoffs(self) -> None:
        """Explicitly discard only pre-materialization selection snapshots."""

        count = len(self._pending_snapshots)
        if count <= 0:
            self._update_unsent_indicator()
            return
        self._pending_snapshots.clear()
        self._retained_after_startup_timeout = False
        self._retry_timer.stop()
        self._update_unsent_indicator()
        self._show_status(
            QCoreApplication.translate('SelectionIdeHandoffService', "Неотправленные снимки ROI отменены: ") + str(count)
        )

    def _update_unsent_indicator(self) -> None:
        button = self._unsent_indicator()
        if button is None:
            return
        count = len(self._pending_snapshots)
        visible = bool(count and self._retained_after_startup_timeout)
        button.setVisible(visible)
        if not visible:
            return
        button.setText(QCoreApplication.translate('SelectionIdeHandoffService', "Codex: не передано ROI — ") + str(count))
        button.setToolTip(
            QCoreApplication.translate('SelectionIdeHandoffService',
                "Снимки ROI сохранены в текущей сессии Screph и ещё не создали "
                "request. "
                "Нажмите, чтобы открыть/проверить Codex VS Code и повторить. "
                "Смена проекта или закрытие Screph отменит эту очередь."
            )
        )

    def _sync_retry_timer(self) -> None:
        if self._pending_snapshots and not self._retained_after_startup_timeout:
            if not self._retry_timer.isActive():
                self._retry_timer.start()
        else:
            self._retry_timer.stop()

    def _show_dispatch_failure(self, selected_ide: str, error_code: str) -> None:
        if error_code == ALL_STOPPED:
            message = stopped_text()
        elif selected_ide == "codex_vscode" and error_code == "adapter_version_unsupported":
            message = QCoreApplication.translate('SelectionIdeHandoffService',
                "Codex Bridge несовместим с Screph; новая область не поставлена "
                "в очередь. Обновите/перезапустите VS Code."
            )
        elif selected_ide == "codex_vscode":
            message = QCoreApplication.translate('SelectionIdeHandoffService',
                "Новая область не поставлена в очередь Codex. Проверьте "
                "раздел «Код и IDE» и повторите создание области."
            )
        else:
            try:
                display_name = get_agent_ide_target(
                    selected_ide
                ).display_name
            except Exception:
                display_name = selected_ide or QCoreApplication.translate('SelectionIdeHandoffService', "выбранную IDE")
            message = (
                QCoreApplication.translate('SelectionIdeHandoffService', "Новая область не передана в ")
                + display_name
                + QCoreApplication.translate('SelectionIdeHandoffService',
                    ". Проверьте доступность и настройки выбранного адаптера."
                )
            )
        self._show_status(message)

    def watch_codex_request(
        self,
        request_path: Path,
        *,
        task_label: str,
    ) -> None:
        """Project the latest ad-hoc Codex request back into Selector status."""

        if self._project_transition_suspended:
            return
        self._active_marker_request = Path(request_path)
        self._active_marker_label = str(task_label or "").strip() or QCoreApplication.translate('SelectionIdeHandoffService', "задача")
        self._active_marker_last_status = ""
        self._active_marker_deadline = time.monotonic() + _MARKER_TIMEOUT_SECONDS
        self._marker_timer.start()

    def _poll_latest_codex_marker(self) -> None:
        if self._project_transition_suspended:
            return
        request_path = self._active_marker_request
        if request_path is None:
            self._stop_marker_watch()
            return
        if time.monotonic() >= self._active_marker_deadline:
            label = self._active_marker_label
            self._stop_marker_watch()
            self._show_status(
                QCoreApplication.translate('SelectionIdeHandoffService',
                    "Задача всё ещё ожидает действия в Codex. Проверьте "
                    "очередь IDE: "
                )
                + label
            )
            return
        try:
            from ide_interaction.codex_vscode.bridge_response_monitor import (
                FINAL_STATUSES,
                NON_RETRYABLE_FINAL_STATUSES,
                bridge_marker_path,
            )

            marker_path = bridge_marker_path(request_path)
            marker = json.loads(marker_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except Exception:
            logger.exception("Failed to read Codex selection marker")
            return

        status = str(marker.get("status") or "").strip()
        if not status or status == self._active_marker_last_status:
            return
        self._active_marker_last_status = status
        label = self._active_marker_label
        if status in {
            "context_commands_accepted_readiness_probe_used",
            "context_attached_prompt_copied_for_user",
        }:
            self._stop_marker_watch()
            self._show_status(
                QCoreApplication.translate('SelectionIdeHandoffService',
                    "Файлы приложены, prompt скопирован. Вставьте его в Codex, "
                    "проверьте контекст и нажмите Send: "
                )
                + label
            )
        elif status == "cancelled_user":
            self._stop_marker_watch()
            self._show_status(QCoreApplication.translate('SelectionIdeHandoffService', "Задача отменена в Codex: ") + label)
        elif status in NON_RETRYABLE_FINAL_STATUSES:
            self._stop_marker_watch()
            self._show_status(
                QCoreApplication.translate('SelectionIdeHandoffService', "Codex не подготовил задачу")
                + f" ({status}, {label}). "
                + QCoreApplication.translate('SelectionIdeHandoffService',
                    "Проверьте детали в VS Code и создайте новую задачу. "
                    "Codex мог получить часть файлов: очистите контекст или "
                    "откройте новый thread."
                )
            )
        elif status in FINAL_STATUSES:
            self._show_status(
                QCoreApplication.translate('SelectionIdeHandoffService', "Подготовка Codex завершилась ошибкой")
                + f" ({status}, {label}). "
                + QCoreApplication.translate('SelectionIdeHandoffService',
                    "Исправьте причину в VS Code и снова выполните "
                    "Prepare/Retry; request остаётся в очереди."
                )
            )
        elif status == "sending_to_codex":
            self._show_status(
                QCoreApplication.translate('SelectionIdeHandoffService', "Codex повторно подготавливает задачу: ") + label
            )

    def _stop_marker_watch(self) -> None:
        self._marker_timer.stop()
        self._active_marker_request = None
        self._active_marker_label = ""
        self._active_marker_last_status = ""
        self._active_marker_deadline = 0.0

    def suspend_for_project_transition(self) -> None:
        """Pause old-project callbacks while a reversible transition is pending."""

        if self._project_transition_suspended:
            return
        self._jobs.cancel_owner(self)
        self._project_transition_suspended = True
        self._project_transition_suspended_at = time.monotonic()
        self._annotation_wait_timer.stop()
        self._retry_timer.stop()
        self._marker_timer.stop()

    def resume_after_project_transition_abort(self) -> None:
        """Resume retained work only when no project mutation has started."""

        if not self._project_transition_suspended:
            return
        paused_for = max(
            0.0,
            time.monotonic() - self._project_transition_suspended_at,
        )
        self._project_transition_suspended = False
        self._project_transition_suspended_at = 0.0
        self._awaiting_annotations = {
            element_id: deadline + paused_for
            for element_id, deadline in self._awaiting_annotations.items()
        }
        self._pending_snapshots = [
            _DeferredSelection(
                snapshot=item.snapshot,
                deadline=item.deadline + paused_for,
            )
            for item in self._pending_snapshots
        ]
        self._sync_annotation_wait_timer()
        self._sync_retry_timer()
        if self._active_marker_request is not None:
            self._active_marker_deadline += paused_for
            self._marker_timer.start()
        self._update_unsent_indicator()
        if self._awaiting_annotations:
            self._show_status(
                QCoreApplication.translate('SelectionIdeHandoffService',
                    "Создание нового проекта отменено. Старый проект "
                    "восстановлен; незавершённое голосовое описание при "
                    "необходимости запишите повторно."
                )
            )

    def reset_for_project_transition(self) -> None:
        """Drop all in-process work owned by the project being closed."""

        self._jobs.cancel_owner(self)
        self._dispatching = False
        self._captures.clear()
        self._project_epoch += 1
        self._project_transition_suspended = False
        self._project_transition_suspended_at = 0.0
        self._annotation_wait_timer.stop()
        self._handled_element_ids.clear()
        self._awaiting_annotations.clear()
        self._confirmed_annotation_texts.clear()
        self._selection_context_ids.clear()
        self._selection_context_created_at.clear()
        self._retry_timer.stop()
        self._pending_snapshots.clear()
        self._retained_after_startup_timeout = False
        self._update_unsent_indicator()
        self._stop_marker_watch()

    def _show_status(self, message: str) -> None:
        status_bar_getter = getattr(self.main_window, "statusBar", None)
        if not callable(status_bar_getter):
            return
        try:
            status_bar = status_bar_getter()
            if status_bar is not None and hasattr(status_bar, "showMessage"):
                status_bar.showMessage(str(message), 12_000)
        except Exception:
            logger.exception("Failed to show selection IDE handoff status")
