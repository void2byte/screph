"""Bounded AI-agent access to the application demonstration catalog.

The Test Lab owns playback, its isolated workspace, and process lifecycle.  This
adapter only projects the named public catalog and requests playback of one
known demonstration.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping

from PySide6.QtCore import QCoreApplication

from ai_agent.contracts import (
    ActionRequest,
    ActionResult,
    ActionRiskLevel,
    ActionSpec,
    ActionStatus,
)


DEMONSTRATIONS_LIST_ACTION = "demonstrations.list"
DEMONSTRATIONS_DESCRIBE_ACTION = "demonstrations.describe"
DEMONSTRATIONS_LAUNCH_ACTION = "demonstrations.launch"

_EMPTY_INPUT_SCHEMA = {
    "type": "object",
    "properties": {},
    "additionalProperties": False,
}
_SCENARIO_INPUT_SCHEMA = {
    "type": "object",
    "required": ["scenario_id"],
    "properties": {
        "scenario_id": {
            "type": "string",
            "minLength": 1,
            "maxLength": 128,
            "pattern": r"^[a-z][a-z0-9_.-]*$",
        },
    },
    "additionalProperties": False,
}



def demonstration_specs() -> tuple[ActionSpec, ...]:
    """Return the fixed, narrow contracts exposed to the agent."""

    return (
        ActionSpec(
            kind=DEMONSTRATIONS_LIST_ACTION,
            competence="demonstrations",
            adapter_key="demonstrations",
            title=QCoreApplication.translate('DemonstrationsAgentAdapter', "List Screph demonstrations"),
            summary=QCoreApplication.translate('DemonstrationsAgentAdapter',
                "List the named Screph demonstrations and their short summaries. "
                "Use describe for a selected demonstration; launch only after an "
                "explicit user request."
            ),
            input_schema=_EMPTY_INPUT_SCHEMA,
        ),
        ActionSpec(
            kind=DEMONSTRATIONS_DESCRIBE_ACTION,
            competence="demonstrations",
            adapter_key="demonstrations",
            title=QCoreApplication.translate('DemonstrationsAgentAdapter', "Describe a Screph demonstration"),
            summary=QCoreApplication.translate('DemonstrationsAgentAdapter',
                "Get the canonical description and a screph-demo link for one "
                "named demonstration."
            ),
            required_input_keys=("scenario_id",),
            input_schema=_SCENARIO_INPUT_SCHEMA,
        ),
        ActionSpec(
            kind=DEMONSTRATIONS_LAUNCH_ACTION,
            competence="demonstrations",
            adapter_key="demonstrations",
            title=QCoreApplication.translate('DemonstrationsAgentAdapter', "Launch a Screph demonstration"),
            summary=QCoreApplication.translate('DemonstrationsAgentAdapter',
                "Launch exactly one named demonstration through the managed, "
                "isolated playback service. Call only for an explicit user request; "
                "playback does not record video."
            ),
            risk_level=ActionRiskLevel.LOW,
            can_apply_directly=True,
            required_input_keys=("scenario_id",),
            input_schema=_SCENARIO_INPUT_SCHEMA,
        ),
    )


def launch_demonstration(
    scenario_id: str,
    settings_manager: Any,
    *,
    playback_factory: Callable[[], Any] | None = None,
) -> dict[str, str]:
    """Start one known demo and return a safe, user-facing receipt.

    ``DemonstrationPlayback`` is deliberately the only execution boundary here:
    it validates the selected id, creates an isolated session and disables video
    recording.  This function does not expose its paths, run plan, or settings.
    """

    definition = _definition_for(scenario_id)
    if not _require_gui_thread():
        raise RuntimeError(QCoreApplication.translate('DemonstrationsAgentAdapter', "Demonstrations can only be started from the application interface."))
    try:
        if playback_factory is None:
            from application_test_lab.demo_playback import demonstration_playback

            playback_factory = demonstration_playback
        player = playback_factory()
    except Exception as exc:
        raise RuntimeError(QCoreApplication.translate('DemonstrationsAgentAdapter', "Could not start demonstration.")) from exc
    if bool(getattr(player, "busy", False)):
        raise RuntimeError(QCoreApplication.translate('DemonstrationsAgentAdapter', "Demonstration playback is already busy."))
    try:
        player.start((definition.scenario_id,), settings_manager)
    except Exception as exc:
        raise RuntimeError(QCoreApplication.translate('DemonstrationsAgentAdapter', "Could not start demonstration.")) from exc
    if not bool(getattr(player, "busy", False)):
        message = str(getattr(player, "message", "") or "").strip()
        raise RuntimeError(message or QCoreApplication.translate('DemonstrationsAgentAdapter', "Demonstration playback did not start."))
    return {
        "scenario_id": definition.scenario_id,
        "title": _catalog_text(definition.title),
        "link": _demo_link(definition.scenario_id),
        "status": "started",
    }


class DemonstrationsAgentAdapter:
    """Project catalog metadata; defer all execution to DemonstrationPlayback."""

    key = "demonstrations"
    competence = "demonstrations"

    def __init__(
        self,
        *,
        settings_manager: Any,
        playback_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.settings_manager = settings_manager
        self._playback_factory = playback_factory

    def preview(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        return self._dispatch(request, spec, status=ActionStatus.PREVIEW)

    def apply(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        return self._dispatch(request, spec, status=ActionStatus.APPLIED)

    def revert(
        self,
        revert_token: Mapping[str, Any],
        *,
        context: object | None = None,
    ) -> ActionResult:
        del context
        return ActionResult.unsupported_action(
            kind=str(revert_token.get("kind") or "demonstrations.revert"),
            competence=self.competence,
            adapter_key=self.key,
        )

    def _dispatch(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        if spec.kind == DEMONSTRATIONS_LIST_ACTION:
            return self._list(spec, status=status)
        if spec.kind == DEMONSTRATIONS_DESCRIBE_ACTION:
            return self._describe(request, spec, status=status)
        if spec.kind == DEMONSTRATIONS_LAUNCH_ACTION:
            return self._launch(request, spec, status=status)
        return ActionResult.unsupported_action(
            kind=spec.kind,
            competence=spec.competence,
            adapter_key=self.key,
        )

    def _list(self, spec: ActionSpec, *, status: ActionStatus) -> ActionResult:
        from application_test_lab.demonstrations import DEMONSTRATIONS

        payload = {
            "demonstrations": [
                {
                    "scenario_id": item.scenario_id,
                    "title": _catalog_text(item.title),
                    "summary": _catalog_text(item.description),
                    "chapter": item.chapter,
                }
                for item in DEMONSTRATIONS
            ]
        }
        return _result(status, spec, QCoreApplication.translate('DemonstrationsAgentAdapter', "Screph demonstration catalog."), payload)

    def _describe(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        try:
            definition = _definition_for(request.input_payload.get("scenario_id"))
        except ValueError as exc:
            return _invalid_scenario(spec, str(exc))
        payload = {
            "scenario_id": definition.scenario_id,
            "title": _catalog_text(definition.title),
            "description": _catalog_text(definition.description),
            "chapter": definition.chapter,
            "link": _demo_link(definition.scenario_id),
            "markdown_link": _markdown_link(definition),
        }
        return _result(
            status,
            spec,
            QCoreApplication.translate('DemonstrationsAgentAdapter', "{title}: {description}").format(
                title=_catalog_text(definition.title),
                description=_catalog_text(definition.description),
            ),
            payload,
        )

    def _launch(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        *,
        status: ActionStatus,
    ) -> ActionResult:
        try:
            definition = _definition_for(request.input_payload.get("scenario_id"))
        except ValueError as exc:
            return _invalid_scenario(spec, str(exc))
        if status is ActionStatus.PREVIEW:
            return _result(
                status,
                spec,
                QCoreApplication.translate('DemonstrationsAgentAdapter', "Ready to launch {title} when the explicit request is executed.").format(
                    title=_catalog_text(definition.title)
                ),
                {
                    "scenario_id": definition.scenario_id,
                    "title": _catalog_text(definition.title),
                    "link": _demo_link(definition.scenario_id),
                    "markdown_link": _markdown_link(definition),
                },
            )
        try:
            payload = launch_demonstration(
                definition.scenario_id,
                self.settings_manager,
                playback_factory=self._playback_factory,
            )
        except RuntimeError as exc:
            return ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.demonstrations.launch_failed",
                message=str(exc),
                details={"scenario_id": definition.scenario_id},
            )
        return _result(
            status,
            spec,
            QCoreApplication.translate('DemonstrationsAgentAdapter', "Started demonstration: {title}.").format(
                title=_catalog_text(definition.title)
            ),
            payload,
        )


def _definition_for(scenario_id: object):
    value = str(scenario_id or "").strip()
    from application_test_lab.demonstrations import DEMONSTRATIONS

    definition = next((item for item in DEMONSTRATIONS if item.scenario_id == value), None)
    if definition is None:
        raise ValueError(QCoreApplication.translate('DemonstrationsAgentAdapter', "Unknown Screph demonstration."))
    return definition


def _demo_link(scenario_id: str) -> str:
    return f"screph-demo:{scenario_id}"


def _markdown_link(definition: Any) -> str:
    title = _catalog_text(definition.title)
    escaped = title.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")
    return f"[{escaped}]({_demo_link(definition.scenario_id)})"


def _catalog_text(value: object) -> str:
    source = str(value)
    return QCoreApplication.translate("ApplicationTestLabCatalog", source)


def _require_gui_thread() -> bool:
    from utils.qt_threading import require_qt_gui_thread

    return require_qt_gui_thread("agent.demonstrations.launch")


def _invalid_scenario(spec: ActionSpec, message: str) -> ActionResult:
    return ActionResult.failed(
        kind=spec.kind,
        competence=spec.competence,
        code="agent.demonstrations.unknown_scenario",
        message=message,
    )


def _result(
    status: ActionStatus,
    spec: ActionSpec,
    message: str,
    payload: Mapping[str, Any],
) -> ActionResult:
    return ActionResult(
        status=status,
        kind=spec.kind,
        competence=spec.competence,
        message=message,
        preview_payload=dict(payload) if status is ActionStatus.PREVIEW else {},
        output_payload=dict(payload) if status is ActionStatus.APPLIED else {},
    )
