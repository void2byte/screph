"""Single presentation-CV UI state derived from application state."""

from __future__ import annotations

from dataclasses import dataclass

from screen_selector.selector.domain.presentation_processing import (
    PresentationProcessingStatus,
)


@dataclass(frozen=True, slots=True)
class PresentationProcessingViewState:
    """Complete state consumed by one presentation processing editor."""

    presentation_id: str
    processing_status: PresentationProcessingStatus
    state_revision: int
    can_apply: bool
    running: bool
    dirty: bool
    blocker: str = ""
    issue_code: str = ""
    issue_message: str = ""
    action_text: str = "Обновить"
    action_style: str = ""
    action_tooltip: str = ""
    editor_enabled: bool = True


class PresentationProcessingViewModel:
    """Derive presentation editor controls without mutating Qt widgets."""

    _BLOCKER_EXPLANATIONS = {
        "presentation_missing": "представление больше не существует",
        "processing_state_invalid": "состояние настроек обработки повреждено",
        "presentation_not_processed_raster": (
            "это не рабочее представление обработки"
        ),
        "input_exact_image_unavailable": (
            "исходные пиксели изображения недоступны"
        ),
        "presentation_stale": "исходное изображение изменилось",
        "presentation_unavailable": "представление пока недоступно",
        "processing_stale": "исходное изображение изменилось",
        "processing_unavailable": "обработка пока недоступна",
    }

    def __init__(self, processing_controller) -> None:
        self._processing = processing_controller

    def state_for(
        self,
        presentation_id: str,
        *,
        scheduler_running: bool,
    ) -> PresentationProcessingViewState:
        normalized = str(presentation_id or "")
        processing = self._processing.processing_state(normalized)
        running = bool(
            scheduler_running
            or processing.status
            in {
                PresentationProcessingStatus.QUEUED,
                PresentationProcessingStatus.RUNNING,
            }
        )
        blocker = str(self._processing.run_blocker(normalized) or "")
        can_apply = not blocker and not running
        issue = processing.issues[0] if processing.issues else None
        issue_code = str(getattr(issue, "code", "") or "")
        issue_message = str(getattr(issue, "message", "") or "")
        dirty = processing.status in {
            PresentationProcessingStatus.DIRTY,
            PresentationProcessingStatus.QUEUED,
            PresentationProcessingStatus.RUNNING,
            PresentationProcessingStatus.ERROR,
        }
        if can_apply:
            tooltip = (
                "Повторить обработку после ошибки."
                if processing.status is PresentationProcessingStatus.ERROR
                else (
                    "Применить изменённые настройки обработки к изображению "
                    "этого представления."
                    if dirty
                    else (
                        "Применить текущие настройки обработки к изображению "
                        "этого представления."
                    )
                )
            )
        elif running:
            tooltip = "Обработка уже выполняется."
        else:
            tooltip = self.blocker_tooltip(blocker)
        return PresentationProcessingViewState(
            presentation_id=normalized,
            processing_status=processing.status,
            state_revision=processing.state_revision,
            can_apply=can_apply,
            running=running,
            dirty=dirty,
            blocker=blocker,
            issue_code=issue_code,
            issue_message=issue_message,
            action_text="Обновляется…" if running else "Обновить",
            action_style="accent" if can_apply else "",
            action_tooltip=tooltip,
            editor_enabled=not running,
        )

    @classmethod
    def blocker_tooltip(cls, blocker: str) -> str:
        reason = cls._BLOCKER_EXPLANATIONS.get(
            str(blocker or ""),
            "не выполнены условия запуска обработки",
        )
        return f"Обновление недоступно: {reason} ({blocker})."
