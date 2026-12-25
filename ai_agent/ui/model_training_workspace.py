"""Focused, read-only Agent workspace for model-training guidance."""

from __future__ import annotations

from typing import Any, Mapping

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ai_agent.adapters.model_training import (
    ModelTrainingAgentPort,
    build_model_training_invocation_context,
    model_training_context_document,
)
from ai_agent.chat import (
    AgentArtifactConsentState,
    AgentInvocationContext,
    AgentWorkspaceStateStore,
    AgentWorkspaceStore,
)
from ai_agent.contracts import AgentContextSnapshot
from ai_agent.ui.workspace import AgentWorkspaceWindow, show_agent_workspace
from ai_agent.chat.workspace_state import default_workspace_state_path


class ModelTrainingAgentWorkspaceWindow(AgentWorkspaceWindow):
    """Common Agent workspace plus one compact Learning-context tab."""

    is_general = False

    def __init__(
        self,
        *,
        runtime: Any,
        port: ModelTrainingAgentPort,
        initial_task: str = "",
        store: AgentWorkspaceStore | None = None,
        state_store: AgentWorkspaceStateStore | None = None,
        parent: QWidget | None = None,
    ) -> None:
        if not isinstance(port, ModelTrainingAgentPort):
            raise TypeError(
                "ModelTrainingAgentWorkspaceWindow requires attached port"
            )
        self.training_agent_port = port
        if state_store is None:
            state_store = AgentWorkspaceStateStore(
                default_workspace_state_path().with_name("model_training_workspace_state.json")
            )
        super().__init__(
            runtime=runtime,
            context=port.capture_snapshot(),
            initial_task=initial_task,
            store=store,
            state_store=state_store,
            parent=parent,
        )

    def _init_ui(self) -> None:
        super()._init_ui()
        training_tab = QWidget(self.views.tabs)
        training_tab.setObjectName("model_training_context_tab")
        layout = QVBoxLayout(training_tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        header = QHBoxLayout()
        self.training_context_label = QLabel(training_tab)
        self.training_context_label.setObjectName("model_training_context_summary")
        self.training_context_label.setWordWrap(True)
        self.training_context_refresh_btn = QPushButton(training_tab)
        self.training_context_refresh_btn.setObjectName(
            "model_training_context_refresh"
        )
        header.addWidget(self.training_context_label, 1)
        header.addWidget(self.training_context_refresh_btn)

        self.training_context_view = QPlainTextEdit(training_tab)
        self.training_context_view.setObjectName("model_training_context_view")
        self.training_context_view.setReadOnly(True)
        self.training_context_view.setLineWrapMode(
            QPlainTextEdit.LineWrapMode.WidgetWidth
        )
        layout.addLayout(header)
        layout.addWidget(self.training_context_view, 1)
        self.views.tabs.addTab(training_tab, "")

        self.training_context_refresh_btn.clicked.connect(self.refresh_training_context)

    def retranslate_ui(self) -> None:
        super().retranslate_ui()
        self.setWindowTitle(self.tr("Помощник обучения моделей"))
        self.views.tabs.setTabText(self.views.tabs.count() - 1, self.tr("Обучение"))
        self.training_context_label.setText(
            self.tr(
                "Безопасная сводка текущего обучения. Помощник не запускает "
                "обучение и не меняет настройки."
            )
        )
        self.training_context_refresh_btn.setText(self.tr("Обновить"))
        self.training_context_refresh_btn.setToolTip(
            self.tr("Заново прочитать текущее состояние вкладки обучения.")
        )
        self.training_context_refresh_btn.setAccessibleName(
            self.tr("Обновить контекст обучения")
        )
        self.training_context_view.setAccessibleName(
            self.tr("Безопасная сводка обучения")
        )
        self.training_context_view.setAccessibleDescription(
            self.tr(
                "Только агрегированные сведения без изображений, разметки, "
                "весов, путей и строк закрытой test-выборки."
            )
        )
        self.views.llm_model_selector.combo.setToolTip(
            self.tr("LLM-модель для роли помощника обучения")
        )
        self._refresh_training_context_view()

    def set_invocation_context(
        self,
        context: AgentContextSnapshot | None,
        *,
        _continuation: bool = False,
    ) -> None:
        if context is None or context.competence != "model_training":
            raise ValueError(
                "Model-training workspace accepts only model_training context"
            )
        super().set_invocation_context(context, _continuation=_continuation)
        if hasattr(self, "training_context_view"):
            self._refresh_training_context_view()

    def refresh_training_context(self) -> None:
        if self.has_live_task():
            self.views.status_label.setText(self.tr(
                "Сводка не обновлена: агент ещё работает с прежней. Обновите её после его ответа."))
            return
        snapshot = self.training_agent_port.capture_snapshot(
            session_id=self.store.session_id
        )
        self.set_invocation_context(snapshot)
        self.views.status_label.setText(self.tr("Контекст обучения обновлён."))

    def _invocation_context_payload(
        self,
        context_payload: Mapping[str, Any],
    ) -> AgentInvocationContext:
        return build_model_training_invocation_context(context_payload)

    def _resolve_artifact_consent_for_turn(
        self,
        context_payload: Mapping[str, Any],
    ) -> AgentArtifactConsentState:
        workspace_ref_count = len(self.store.load_artifact_refs(limit=50))
        return AgentArtifactConsentState(
            mode="text_only",
            allow_artifacts=False,
            require_artifact_consent=True,
            artifact_consent_granted=False,
            prompt_required=False,
            prompt_shown=False,
            artifact_ref_count=workspace_ref_count,
            workspace_artifact_ref_count=workspace_ref_count,
            context_artifact_ref_count=0,
            included_artifact_ref_count=0,
            blocked_artifact_ref_count=workspace_ref_count,
            artifact_policy="model_training_sanitized_only",
            preview_refs=(),
        )

    def _refresh_training_context_view(self) -> None:
        document = model_training_context_document(self._context_payload())
        self.training_context_view.setPlainText(_render_training_context(document))


def open_model_training_agent_workspace_window(
    parent: QWidget,
    *,
    runtime: Any,
    port: ModelTrainingAgentPort,
    initial_task: str = "",
    submit_initial_task: bool = False,
) -> ModelTrainingAgentWorkspaceWindow:
    """Open or reattach the one non-modal model-training workspace."""

    window = getattr(parent, "model_training_agent_workspace", None)
    if not isinstance(window, ModelTrainingAgentWorkspaceWindow):
        window = ModelTrainingAgentWorkspaceWindow(
            runtime=runtime,
            port=port,
            initial_task=initial_task,
            parent=parent,
        )
        setattr(parent, "model_training_agent_workspace", window)
    else:
        window.runtime = runtime
        window.training_agent_port = port
        if not window.has_live_task():
            window.refresh_training_context()
        if initial_task and not submit_initial_task:
            window.set_initial_task(initial_task)
    return show_agent_workspace(window, submit_text=initial_task if submit_initial_task else "")


def _render_training_context(document: Mapping[str, Any]) -> str:
    texts = _training_messages()
    subject = _mapping(document.get("subject"))
    task = _mapping(document.get("task"))
    dataset = _mapping(document.get("dataset"))
    model = _mapping(document.get("model"))
    recipe = _mapping(document.get("recipe"))
    recipe_values = _mapping(recipe.get("values"))
    readiness = _mapping(document.get("readiness"))
    runtime = _mapping(document.get("runtime"))
    advice = _mapping(document.get("advice"))
    activities = list(document.get("activities") or [])
    lines = [
        texts["status"].format(value=readiness.get("status") or "unknown"),
        texts["next_step"].format(value=readiness.get("next_step_code") or "—"),
        texts["blockers"].format(value=_joined_codes(readiness.get("blocker_codes"))),
        texts["runtime"].format(value=runtime.get("status") or "unknown"),
        texts["runtime_blockers"].format(
            value=_joined_codes(runtime.get("blocker_codes"))
        ),
        "",
        texts["task"].format(value=task.get("task_ref") or "—"),
        texts["dataset"].format(
            kind=_mapping(dataset.get("identity")).get("context_kind") or "—",
            train=dataset.get("train_sample_count") or 0,
            validation=dataset.get("validation_sample_count") or 0,
        ),
        texts["classes"].format(value=dataset.get("class_count") or 0),
        texts["model"].format(
            architecture=model.get("architecture") or "—",
            backend=model.get("backend_ref") or "—",
        ),
        texts["program_mode"].format(
            value=_mapping(document.get("policy")).get("program_mode") or "—"
        ),
        "",
        texts["recipe"],
        texts["epochs"].format(value=recipe_values.get("epochs") or 0),
        texts["batch_size"].format(value=recipe_values.get("batch_size") or 0),
        texts["learning_rate"].format(value=recipe_values.get("learning_rate") or 0),
        texts["image_size"].format(value=recipe_values.get("image_size") or 0),
        texts["device"].format(value=recipe_values.get("requested_device") or "—"),
        "",
        texts["advisor"],
    ]
    if not advice:
        lines.append(texts["advice_missing"])
    else:
        patches = list(advice.get("proposed_patch") or [])
        if not patches:
            lines.append(texts["advice_unchanged"])
        for item in patches:
            patch = _mapping(item)
            lines.append(
                texts["advice_patch"].format(
                    field=patch.get("field") or "—",
                    before=patch.get("before"),
                    after=patch.get("after"),
                    reason=patch.get("rationale") or patch.get("rationale_code") or "—",
                )
            )
        warnings = _joined_codes(advice.get("warning_codes"))
        if warnings != "—":
            lines.append(texts["advice_warnings"].format(value=warnings))
    if activities:
        lines.extend(("", texts["activities"]))
        for value in activities:
            activity = _mapping(value)
            lines.append(
                texts["activity"].format(
                    kind=activity.get("kind") or "—",
                    ref=activity.get("ref") or "—",
                    state=activity.get("state") or "—",
                    terminal=(
                        texts["yes"] if activity.get("terminal") else texts["no"]
                    ),
                )
            )
            metrics = [
                texts["metric"].format(
                    split=_mapping(metric).get("split") or "—",
                    metric=_mapping(metric).get("metric_ref") or "—",
                    value=_mapping(metric).get("value"),
                )
                for metric in list(activity.get("metrics") or [])
            ]
            lines.extend(metrics)
    lines.extend(
        (
            "",
            texts["context"].format(
                kind=subject.get("kind") or "—",
                revision=subject.get("revision") or "—",
            ),
            texts["privacy"],
        )
    )
    return "\n".join(str(line) for line in lines)


def _training_messages() -> dict[str, str]:
    return {
        "status": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "Состояние: {value}",
        ),
        "next_step": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "Следующий шаг: {value}",
        ),
        "blockers": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "Блокеры: {value}",
        ),
        "runtime": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "Среда выполнения: {value}",
        ),
        "runtime_blockers": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "Препятствия в среде выполнения: {value}",
        ),
        "task": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "Задача: {value}",
        ),
        "dataset": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "Датасет: {kind}, train {train}, validation {validation}",
        ),
        "classes": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "Классов: {value}",
        ),
        "model": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "Модель: {architecture} ({backend})",
        ),
        "program_mode": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "Режим программы: {value}",
        ),
        "recipe": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "Настройки обучения:",
        ),
        "epochs": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "  эпохи: {value}",
        ),
        "batch_size": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "  batch size: {value}",
        ),
        "learning_rate": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "  learning rate: {value}",
        ),
        "image_size": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "  размер изображения: {value}",
        ),
        "device": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "  устройство: {value}",
        ),
        "advisor": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "Recipe Advisor:",
        ),
        "advice_missing": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "  рекомендация ещё не рассчитана",
        ),
        "advice_unchanged": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "  текущие основные настройки сохранены",
        ),
        "advice_patch": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "  {field}: {before} → {after} — {reason}",
        ),
        "advice_warnings": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "  предупреждения: {value}",
        ),
        "context": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "Контекст: {kind} / {revision}",
        ),
        "privacy": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "Передаются только агрегированные метаданные; test-строки и файлы недоступны.",
        ),
        "activities": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "Текущие запуски и результаты:",
        ),
        "activity": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "  {kind} {ref}: {state}, завершено: {terminal}",
        ),
        "metric": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "    {split} / {metric}: {value}",
        ),
        "yes": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "да",
        ),
        "no": QCoreApplication.translate(
            "ModelTrainingAgentWorkspaceWindow",
            "нет",
        ),
    }


def _joined_codes(value: object) -> str:
    rows = [str(item) for item in list(value or []) if str(item)]
    return ", ".join(rows) if rows else "—"


def _mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    return {}


__all__ = [
    "ModelTrainingAgentWorkspaceWindow",
    "open_model_training_agent_workspace_window",
]
