"""Agent access to the current Learning dataset, through its shared owner API."""

from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass
import json

from jsonschema import Draft202012Validator, ValidationError
from PySide6.QtCore import QCoreApplication

from learning_workspace.dataset_workflow import LearningDatasetWorkflow

from ai_agent.contracts import ActionResult, ActionStatus
from .learning_workspace_schemas import learning_workspace_specs, WORKFLOW_OPERATIONS
from .action_previews import ActionPreviews


@dataclass(frozen=True)
class _Read:
    service: LearningDatasetWorkflow
    draft_id: str
    revision: int
    context_revision: str


@dataclass(frozen=True)
class _Preview:
    read: _Read
    owner_token: str


class LearningWorkspaceAgentAdapter:
    key = "learning_workspace"
    competence = "model_training"
    CACHE_LIMIT = 32

    def __init__(self, host):
        self.host = host
        self._reads = OrderedDict()
        self._previews = OrderedDict()
        self._action_previews = ActionPreviews()

    @property
    def available(self):
        return getattr(self.host, "learning_workspace", None) is not None

    def action_is_available(self, spec):
        return self.available

    def _require_owner(self, owner):
        from PySide6.QtCore import QObject
        from shiboken6 import isValid

        if getattr(self.host, "learning_workspace", None) is not owner:
            raise RuntimeError("learning_workspace_owner_changed")
        if any(isinstance(item, QObject) and not isValid(item) for item in (self.host, owner)):
            raise RuntimeError("learning_workspace_closed")

    def preview(self, request, spec):
        return self._dispatch(request, spec, apply=False)

    def apply(self, request, spec):
        return self._dispatch(request, spec, apply=True)

    def _read(self, arguments):
        read = self._reads.get(arguments["dataset_ref"])
        if read is None:
            raise ValueError("learning_dataset_read_required")
        if arguments["expected_revision"] != read.revision:
            raise ValueError("learning_stale_revision")
        if read.service.context_revision() != read.context_revision:
            raise ValueError("learning_dataset_context_changed")
        return read

    def _inspect(self):
        from uuid import uuid4

        owner = getattr(self.host, "learning_workspace", None)
        if owner is None:
            raise RuntimeError("learning_workspace_unavailable")
        service = LearningDatasetWorkflow(owner, require_active=lambda: self._require_owner(owner))
        snapshot = service.snapshot()
        reference = uuid4().hex
        self._remember(self._reads, reference, _Read(service, snapshot["draft_id"], snapshot["revision"], snapshot["context_revision"]))
        return {**snapshot, "dataset_ref": reference, "workflow": service.describe()}

    def _dispatch(self, request, spec, *, apply):
        kind = spec.kind
        arguments = deepcopy(dict(request.input_payload))
        pending = None
        # Consume even an altered payload before validation, so a rejected
        # confirmation cannot leave a reusable approval for another attempt.
        if apply and kind in WORKFLOW_OPERATIONS:
            pending = self._previews.pop(request.preview_token, None)
        try:
            Draft202012Validator(spec.input_schema).validate(arguments)
            json.dumps(arguments, ensure_ascii=False, allow_nan=False)
            if kind == "learning.inspect_dataset":
                output = self._inspect()
            elif kind in {"learning.list_dataset_classes", "learning.list_dataset_samples"}:
                read = self._read(arguments)
                output = (read.service.classes() if kind.endswith("classes") else
                    read.service.samples(after_ordinal=arguments.get("after_ordinal", -1),
                        limit=arguments.get("limit", 50), expected_revision=read.revision))
                # Owner callbacks may refresh selection while computing a read.
                self._read(arguments)
                output = {**output, "dataset_ref": arguments["dataset_ref"],
                          "context_revision": read.context_revision}
            elif kind in WORKFLOW_OPERATIONS:
                if not isinstance(request.request_id, str) or not request.request_id.strip():
                    raise ValueError("learning_request_identity_required")
                if apply:
                    if pending is None:
                        raise ValueError("learning_preview_expired")
                    if request.confirmed is not True:
                        raise ValueError("learning_confirmation_required")
                    self._action_previews.consume(request)
                    if self._read(arguments) is not pending.read:
                        raise ValueError("learning_dataset_context_changed")
                    pending.read.service.check_change(pending.owner_token)
                    try:
                        output = pending.read.service.apply_change(pending.owner_token)
                        self._require_receipt(output, pending.read, kind, arguments)
                    except Exception:
                        self._discard(pending)
                        return ActionResult.failed(kind=kind, competence=self.competence,
                            code="agent.learning.execution_outcome_unknown",
                            message=QCoreApplication.translate("AgentLearningWorkspace",
                                "Владелец сообщил ошибку при применении. Изменение могло произойти; прочитайте состояние датасета перед дальнейшими действиями."))
                    return ActionResult(status=ActionStatus.APPLIED, kind=kind, competence=self.competence,
                        output_payload=output,
                        message=QCoreApplication.translate("AgentLearningWorkspace", "Состояние образцов датасета изменено."))
                read = self._read(arguments)
                operation, value_key = WORKFLOW_OPERATIONS[kind]
                preview = read.service.preview_change(operation,
                    {"sample_ids": arguments["sample_ids"], "value": arguments[value_key]},
                    expected_revision=read.revision)
                owner_token = preview.pop("token")
                token = self._action_previews.prepare(request)
                self._remember(self._previews, token, _Preview(read, owner_token))
                return ActionResult(status=ActionStatus.PREVIEW, kind=kind, competence=self.competence,
                    preview_payload={**preview, "dataset_ref": arguments["dataset_ref"],
                                     "context_revision": read.context_revision},
                    preview_token=token, requires_confirmation=True,
                    message=QCoreApplication.translate("AgentLearningWorkspace", "Проверьте изменения образцов и подтвердите действие."))
            else:
                return ActionResult.unsupported_action(kind=kind, competence=self.competence, adapter_key=self.key)
            return ActionResult(status=ActionStatus.APPLIED if apply else ActionStatus.PREVIEW,
                kind=kind, competence=self.competence, output_payload=output,
                message=QCoreApplication.translate("AgentLearningWorkspace", "Данные датасета прочитаны."))
        except (ValidationError, ValueError, RuntimeError, KeyError, AttributeError, TypeError) as exc:
            if pending is not None:
                self._discard(pending)
            self._action_previews.discard(request.preview_token)
            reason = str(exc)
            code = reason.removeprefix("learning_") if reason.startswith("learning_") and " " not in reason else "workflow_rejected"
            return ActionResult.blocked(kind=kind, competence=self.competence,
                code=f"agent.learning.{code}",
                message=QCoreApplication.translate("AgentLearningWorkspace", "Операция датасета отклонена. Заново прочитайте текущий датасет и проверьте его ревизию, режим и блокировку обучения."))

    def discard_preview_token(self, token):
        pending = self._previews.pop(token, None)
        self._action_previews.discard(token)
        if pending is not None:
            self._discard(pending)

    @staticmethod
    def _require_receipt(output, read, kind, arguments):
        operation, value_key = WORKFLOW_OPERATIONS[kind]
        state_key = "label_id" if operation == "label" else "review_state" if operation == "review" else "excluded"
        rows = output["samples"]
        if (output["draft_id"] != read.draft_id or output["revision_before"] != read.revision
                or type(output["revision"]) is not int or output["revision"] < read.revision
                or type(output["changed_count"]) is not int
                or not 0 <= output["changed_count"] <= len(arguments["sample_ids"])
                or len(rows) != len(arguments["sample_ids"])
                or {row["sample_id"] for row in rows} != set(arguments["sample_ids"])
                or any(row["state"][state_key] != arguments[value_key] for row in rows)):
            raise RuntimeError("learning_owner_receipt_mismatch")

    @staticmethod
    def _discard(pending):
        # A revoked host/selection must still forget the adapter's approval.
        try:
            pending.read.service.discard(pending.owner_token)
        except (ValueError, RuntimeError):
            pass

    def _remember(self, cache, key, value):
        cache[key] = value
        while len(cache) > self.CACHE_LIMIT:
            expired, record = cache.popitem(last=False)
            if cache is self._previews:
                self._discard(record)
                self._action_previews.discard(expired)
