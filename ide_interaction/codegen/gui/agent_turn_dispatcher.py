from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..agent_core import CodegenChatRequest
from .workers import CodegenChatWorker


class CodegenAgentTurnDispatcher:
    """Starts one OpenHands turn and registers it with the shared task UI."""

    def __init__(
        self,
        *,
        worker_factory: Callable[..., Any] = CodegenChatWorker,
    ) -> None:
        self._worker_factory = worker_factory

    def start(
        self,
        *,
        request: CodegenChatRequest,
        parent: object,
        task_controller: object | None,
        task_manager: object,
        task_ui: object,
        on_progress: Callable[[str], None],
        on_token: Callable[[str], None],
        on_finished: Callable[[object], None],
    ) -> Any:
        worker = self._worker_factory(request=request, parent=parent)
        if task_controller is not None:
            task_controller.begin(
                "chat",
                worker,
                show_progress=False,
                reset_progress=None,
            )
        else:
            task_ui.set_busy(True)
            task_manager.set_worker("chat", worker)
        worker.progress.connect(on_progress)
        worker.token.connect(on_token)
        worker.finished_signal.connect(on_finished)
        worker.start()
        return worker
