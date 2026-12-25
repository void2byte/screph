"""Prepare an external plugin workspace through its owner; never execute it."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from threading import Lock
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QObject, QThread, Slot

from ai_agent.contracts import ActionResult, ActionRiskLevel, ActionSpec, ActionStatus
from .action_previews import ActionPreviews


def plugin_authoring_specs():
    return (ActionSpec(
        kind="plugins.prepare_authoring", competence="application", adapter_key="plugins",
        title=QCoreApplication.translate("PluginsAgentAdapter", "Подготовить плагин в Screph Code"),
        summary="Prepare a user-owned external plugin package with the application-wide CDK and a UI task, "
                "then let the originating live task open its draft in Screph Code. Apply accepts a pending "
                "operation, not a completed result; its task waiter observes completion. "
                "The owner selects the external root. "
                "This does not submit an agent turn, install, connect, or execute the plugin. "
                "Use on an explicit implementation request; a proactive suggestion alone has no effects.",
        risk_level=ActionRiskLevel.MEDIUM, permission_required=True,
        input_schema={"type": "object", "additionalProperties": False,
                      "required": ["plugin_id", "title", "objective"], "properties": {
                          "plugin_id": {"type": "string", "pattern": "^[a-z][a-z0-9_.-]{0,127}$"},
                          "title": {"type": "string", "minLength": 1, "maxLength": 160},
                          "objective": {"type": "string", "minLength": 1, "maxLength": 4000},
                          "host": {"enum": ["mode", "code", "application", "workspace"], "default": "code"},
                      }},
    ), ActionSpec(
        kind="plugins.authoring_status", competence="application", adapter_key="plugins",
        title=QCoreApplication.translate("PluginsAgentAdapter", "Состояние подготовки плагина"),
        summary="Observe an accepted authoring operation. This read never opens Code or submits a turn. "
                "The originating live task alone may finish its previously authorized UI handoff.",
        input_schema={"type": "object", "additionalProperties": False,
                      "required": ["operation_ref"], "properties": {
                          "operation_ref": {"type": "string", "pattern": "^[a-f0-9]{32}$"}}},
    ))


class _AuthoringWork:
    """Worker mailbox retains a created package even if the job is cancelled."""
    def __init__(self, owner, arguments):
        self.owner, self.arguments = owner, arguments
        self.lock = Lock()
        self.value = {"prepared": {}, "draft": None, "error_code": ""}

    def execute(self, _request, token):
        token.checkpoint()
        try:
            prepared = self.owner.prepare_authoring(**self.arguments)
            with self.lock:
                self.value["prepared"] = deepcopy(prepared)
            token.checkpoint()
            draft = self.owner.authoring_draft(prepared["path"])
            with self.lock:
                self.value["draft"] = deepcopy(draft)
        except Exception:
            # Raw owner exceptions may contain filesystem or package content.
            with self.lock:
                self.value["error_code"] = "agent.plugins.authoring_failed"
        return self.snapshot()

    def snapshot(self):
        with self.lock:
            return deepcopy(self.value)


@dataclass
class _Operation:
    request: object
    owner: object
    work: _AuthoringWork
    controller: object
    state: str = "pending"
    prepared: dict = field(default_factory=dict)
    draft: dict | None = None
    code: dict = field(default_factory=dict)
    error_code: str = ""
    continuation: object = None
    claimed: bool = False


class PluginsAgentAdapter(QObject):
    key = "plugins"
    competence = "application"

    def __init__(self, *, authoring=None, settings_manager=None):
        super().__init__(QCoreApplication.instance())
        self._authoring = authoring
        self._settings_manager = settings_manager
        self._previews = ActionPreviews()
        self._operations = {}

    def _owner(self):
        if self._authoring is not None:
            return self._authoring
        from application_plugins import authoring
        return authoring

    def action_is_available(self, spec):
        if spec.kind not in {"plugins.prepare_authoring", "plugins.authoring_status"}:
            return False
        try:
            owner = self._owner()
        except ImportError:
            return False
        return all(callable(getattr(owner, name, None)) for name in
                   ("prepare_authoring", "authoring_draft", "open_authoring_draft"))

    def preview(self, request, spec):
        if spec.kind == "plugins.authoring_status":
            return self._status(request, spec, preview=True)
        if spec.kind != "plugins.prepare_authoring":
            return ActionResult.unsupported_action(kind=spec.kind, competence=spec.competence, adapter_key=self.key)
        if not self.action_is_available(spec):
            return self._blocked(spec, "agent.plugins.owner_unavailable")
        # A preview never creates directories, exports a CDK, opens Code or dispatches a turn.
        token = self._previews.prepare(request)
        return ActionResult(
            status=ActionStatus.PREVIEW, kind=spec.kind, competence=spec.competence,
            message=QCoreApplication.translate("PluginsAgentAdapter", "Подготовлен план создания внешнего плагина и открытия задачи в Code."),
            preview_token=token, requires_confirmation=True,
            preview_payload={**dict(request.input_payload), "host": request.input_payload.get("host", "code"),
                             "root": "owner_selected", "task_submitted": False, "connected": False},
        )

    def apply(self, request, spec):
        if spec.kind == "plugins.authoring_status":
            return self._status(request, spec)
        if spec.kind != "plugins.prepare_authoring":
            return ActionResult.unsupported_action(kind=spec.kind, competence=spec.competence, adapter_key=self.key)
        try:
            self._previews.consume(request)
        except ValueError:
            return self._blocked(spec, "agent.plugins.preview_missing_or_changed")
        if not self.action_is_available(spec):
            return self._blocked(spec, "agent.plugins.owner_unavailable")
        operation = None
        try:
            self._require_gui()
            # Bound terminal receipts, never discard a running or unconsumed job.
            for ref, existing in tuple(self._operations.items()):
                if len(self._operations) < 32:
                    break
                if existing.controller is None and existing.state in {"completed", "cancelled", "failed"}:
                    self._operations.pop(ref)
            if len(self._operations) >= 32:
                return self._blocked(spec, "agent.plugins.operation_budget")
            owner = self._owner()
            args = dict(request.input_payload)
            arguments = dict(
                plugin_id=args["plugin_id"], title=args["title"], objective=args["objective"],
                host=args.get("host", "code"))
            # Package texts follow the interface language, as in the Extensions window.
            language = (self._settings_manager.get_setting("language", None)
                        if self._settings_manager is not None else None)
            if language:
                arguments["locale"] = language
            work = _AuthoringWork(owner, arguments)
            from runtime.qt_jobs import QtJobController
            controller = QtJobController(self)
            operation_ref = uuid4().hex
            operation = _Operation(deepcopy(request), owner, work, controller)
            self._operations[operation_ref] = operation
            controller.finished.connect(self._job_finished)
            controller.start("agent.plugins.prepare_authoring", work.execute, timeout_seconds=120)
        except (ValueError, OSError, RuntimeError, ImportError):
            if operation is not None:
                operation.state, operation.error_code = "failed", "agent.plugins.authoring_failed"
                if not controller.is_running:
                    operation.controller = None
                    controller.deleteLater()
            return ActionResult.failed(
                kind=spec.kind, competence=spec.competence, code="agent.plugins.authoring_failed",
                message=QCoreApplication.translate("PluginsAgentAdapter", "Не удалось подготовить или открыть плагин в Code. Проверьте состояние подготовленного пакета."),
                details={"task_submitted": False, "connected": False},
            )
        return ActionResult(
            status=ActionStatus.APPLIED, kind=spec.kind, competence=spec.competence,
            message=QCoreApplication.translate("PluginsAgentAdapter", "Подготовка пакета принята. Исходная задача ожидает результат перед открытием Code."),
            output_payload={"state": "pending", "operation_ref": operation_ref,
                            "task_submitted": False, "connected": False},
        )

    @Slot(object)
    def _job_finished(self, result):
        controller = self.sender()
        operation = next((item for item in self._operations.values() if item.controller is controller), None)
        if operation is None:
            return
        value = operation.work.snapshot()
        operation.prepared, operation.draft = value["prepared"], value["draft"]
        if operation.state != "cancelled":
            operation.error_code = value["error_code"]
            if not result.ok or operation.error_code or operation.draft is None:
                operation.state = "failed"
                operation.error_code = operation.error_code or "agent.plugins.authoring_failed"
            else:
                operation.state = "prepared"
        operation.controller = None
        controller.deleteLater()

    def _status(self, request, spec, *, preview=False):
        try:
            operation_ref = request.input_payload["operation_ref"]
            operation = self._operations[operation_ref]
            if request.context != operation.request.context:
                raise ValueError("agent.plugins.operation_scope_changed")
            payload = self._receipt(operation_ref, operation)
            return ActionResult(status=ActionStatus.PREVIEW if preview else ActionStatus.APPLIED,
                                kind=spec.kind, competence=spec.competence,
                                preview_payload=payload if preview else {},
                                output_payload={} if preview else payload)
        except (KeyError, ValueError):
            return self._blocked(spec, "agent.plugins.operation_unavailable")

    def claim_owned_operation(self, request, operation_ref):
        """Internal GUI waiter capability; never exposed in the tool schema."""
        self._require_gui()
        operation = self._operations.get(operation_ref)
        if (operation is None or operation.claimed or operation.state in {"cancelled", "failed"}
                or ActionPreviews._identity(request) != ActionPreviews._identity(operation.request)):
            raise ValueError("agent.plugins.operation_scope_changed")
        operation.claimed = True
        operation.continuation = object()
        return operation.continuation

    def continue_owned_operation(self, operation_ref, *, continuation, context):
        """Consume the live originating waiter's continuation after its guards."""
        self._require_gui()
        operation = self._operations.get(operation_ref)
        if (operation is None or continuation is None or operation.continuation is not continuation
                or operation.request.context != context or self._owner() is not operation.owner):
            raise ValueError("agent.plugins.operation_scope_changed")
        if operation.state != "prepared":
            raise ValueError("agent.plugins.operation_not_prepared")
        # Consume before calling the owner, including failures or reentrant UI.
        operation.continuation = None
        operation.state = "failed"
        operation.error_code = "agent.plugins.authoring_open_failed"
        try:
            opened = operation.owner.open_authoring_draft(
                deepcopy(operation.draft), settings_manager=self._settings_manager)
            operation.code = deepcopy(opened)
            if opened.get("opened") is not True or opened.get("task_submitted") is not False:
                raise RuntimeError("authoring_open_not_confirmed")
            operation.state, operation.error_code = "completed", ""
        except Exception:
            # Receipt remains queryable after any owner error; never retry a
            # possibly partially delivered GUI operation or reveal its contents.
            pass
        return self._receipt(operation_ref, operation)

    def cancel_owned_operation(self, operation_ref):
        operation = self._operations.get(operation_ref)
        if operation is None or operation.state in {"completed", "failed", "cancelled"}:
            return
        operation.continuation = None
        operation.state = "cancelled"
        if operation.controller is not None:
            operation.controller.cancel("Originating Agent task was revoked")

    @staticmethod
    def _receipt(operation_ref, operation):
        return deepcopy({"operation_ref": operation_ref, "state": operation.state,
                         "prepared": operation.prepared, "code": operation.code,
                         "error_code": operation.error_code,
                         "task_submitted": False, "connected": False})

    @staticmethod
    def _require_gui():
        app = QCoreApplication.instance()
        if app is None or QThread.currentThread() is not app.thread():
            raise RuntimeError("agent.plugins.gui_thread_required")

    def discard_preview_token(self, token):
        self._previews.discard(token)

    @staticmethod
    def _blocked(spec, code):
        return ActionResult.blocked(
            kind=spec.kind, competence=spec.competence, code=code,
            message=QCoreApplication.translate("PluginsAgentAdapter", "Предложение или владелец плагинов больше недоступен. Подготовьте запрос заново."))
