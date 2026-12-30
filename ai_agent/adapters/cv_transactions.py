"""Bounded, one-use CV preview authority shared by the CV action handlers."""

from __future__ import annotations
from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import json
import logging
import secrets
from threading import RLock
import time
from typing import Any, Callable
from PySide6.QtCore import QCoreApplication
from ..contracts import ActionRequest, ActionResult, ActionSpec, ActionStatus
from .cv_payloads import canonical_json, _failed
from .cv_sequence_schemas import SEQUENCE_MUTATIONS
from .cv_action_kinds import (
    CV_INDUSTRIAL_DRAFT_MUTATION_ACTIONS, CV_GENERIC_MODE_DRAFT_MUTATION_ACTIONS,
    CV_GROUND_ROBOTICS_PLAN_MUTATION_ACTIONS, CV_UAV_DRAFT_MUTATION_ACTIONS,
)

logger = logging.getLogger(__name__)

CV_PREVIEW_TRANSACTION_ACTIONS = {
    "cv.open_practice",
    "cv.create_pipeline_draft",
    "cv.patch_pipeline_spec",
    "cv.review_pipeline_code",
    "cv.repair_graph",
    "cv.create_graph_draft",
    "cv.patch_graph_spec",
    "cv.insert_snippet",
    "cv.apply_param_patch",
    "cv.apply_cross_mode_param_patch",
    "cv.select_method",
    "cv.run_current",
    "cv.apply_result_regions",
    "cv.assign_current_workflow",
    "cv.restore_bound_workflow",
    "cv.set_bound_template_threshold",
    "cv.set_input_scope",
    "cv.save_snippet",
    "cv.export_repro_bundle",
} | SEQUENCE_MUTATIONS | CV_INDUSTRIAL_DRAFT_MUTATION_ACTIONS | (
    CV_GENERIC_MODE_DRAFT_MUTATION_ACTIONS | CV_GROUND_ROBOTICS_PLAN_MUTATION_ACTIONS
    | CV_UAV_DRAFT_MUTATION_ACTIONS
)
CV_PREVIEW_TRANSACTION_SCHEMA_VERSION = "0.1.0"
_CV_PREVIEW_TRANSACTION_CACHE_LIMIT = 128
_CV_PREVIEW_TRANSACTION_MAX_BYTES = 1024 * 1024
_CV_PREVIEW_TRANSACTION_CACHE_MAX_BYTES = 4 * 1024 * 1024
_CV_PREVIEW_TRANSACTION_TTL_SECONDS = 15 * 60


@dataclass(frozen=True)
class _CVPreviewTransaction:
    action_kind: str
    request_digest: str
    context_digest: str
    payload_json: str
    payload_bytes: int
    issued_monotonic: float
    owner: object | None


class CVPreviewTransactions:
    key = "cv"

    def __init__(self) -> None:
        self._preview_transactions: OrderedDict[str, _CVPreviewTransaction] = (
            OrderedDict()
        )
        self._preview_transaction_lock = RLock()

    def resolve(
        self,
        request: ActionRequest,
        spec: ActionSpec,
        status: ActionStatus,
        preview_builder: Callable[
            [], tuple[dict[str, Any] | None, ActionResult | None]
        ],
        *,
        owner: object | None = None,
    ) -> tuple[dict[str, Any] | None, ActionResult | None, str]:
        if spec.kind not in CV_PREVIEW_TRANSACTION_ACTIONS:
            raise ValueError(
                f"{spec.kind!r} is not a CV spec preview transaction action"
            )
        if status is ActionStatus.PREVIEW:
            payload, error = preview_builder()
            if error is not None:
                return None, error, ""
            assert payload is not None
            try:
                payload_json = canonical_json(payload)
                snapshot = json.loads(payload_json)
                request_digest = _preview_transaction_request_digest(request)
                context_digest = _preview_transaction_context_digest(request)
            except Exception as exc:
                logger.exception(
                    "agent.cv.preview_transaction_snapshot_failed kind=%s",
                    spec.kind,
                )
                return (
                    None,
                    _failed(
                        spec,
                        "agent.cv.preview_transaction_snapshot_failed",
                        QCoreApplication.translate(
                            "AgentMessages",
                            "Не удалось зафиксировать CV preview transaction: {exc}",
                        ).format(exc=exc),
                        {"adapter_key": self.key},
                    ),
                    "",
                )
            payload_bytes = len(payload_json.encode("utf-8"))
            if payload_bytes > _CV_PREVIEW_TRANSACTION_MAX_BYTES:
                return (
                    None,
                    ActionResult.blocked(
                        kind=spec.kind,
                        competence=spec.competence,
                        code="agent.cv.preview_transaction_too_large",
                        message=(
                            QCoreApplication.translate(
                                "AgentMessages",
                                "CV preview transaction превышает допустимый размер. "
                                "Уменьшите patch и повторите preview.",
                            )
                        ),
                        details={
                            "adapter_key": self.key,
                            "payload_bytes": payload_bytes,
                            "max_payload_bytes": (_CV_PREVIEW_TRANSACTION_MAX_BYTES),
                        },
                    ),
                    "",
                )
            token = f"cvpt_{secrets.token_urlsafe(24)}"
            transaction = _CVPreviewTransaction(
                action_kind=spec.kind,
                request_digest=request_digest,
                context_digest=context_digest,
                payload_json=payload_json,
                payload_bytes=payload_bytes,
                issued_monotonic=time.monotonic(),
                owner=owner,
            )
            with self._preview_transaction_lock:
                self._purge_expired_preview_transactions_locked()
                self._preview_transactions[token] = transaction
                self._preview_transactions.move_to_end(token)
                while (
                    len(self._preview_transactions)
                    > _CV_PREVIEW_TRANSACTION_CACHE_LIMIT
                    or self._preview_transaction_cache_bytes_locked()
                    > _CV_PREVIEW_TRANSACTION_CACHE_MAX_BYTES
                ):
                    self._preview_transactions.popitem(last=False)
            return snapshot, None, token

        token = str(request.preview_token or "").strip()
        if not token:
            return (
                None,
                ActionResult.blocked(
                    kind=spec.kind,
                    competence=spec.competence,
                    code="agent.cv.preview_token_required",
                    message=(
                        QCoreApplication.translate(
                            "AgentMessages",
                            "CV action не применён: сначала нужен новый preview, а затем "
                            "подтверждение выданного preview token.",
                        )
                    ),
                    details={
                        "adapter_key": self.key,
                        "preview_transaction_schema_version": (
                            CV_PREVIEW_TRANSACTION_SCHEMA_VERSION
                        ),
                    },
                ),
                "",
            )
        try:
            request_digest = _preview_transaction_request_digest(request)
            context_digest = _preview_transaction_context_digest(request)
        except Exception as exc:
            logger.error(
                "agent.cv.preview_transaction_request_invalid kind=%s " "error=%s",
                spec.kind,
                exc,
            )
            return (
                None,
                ActionResult.blocked(
                    kind=spec.kind,
                    competence=spec.competence,
                    code="agent.cv.preview_transaction_request_invalid",
                    message=(
                        QCoreApplication.translate(
                            "AgentMessages",
                            "CV action не применён: request/context не является строгим "
                            "JSON contract. Повторите preview.",
                        )
                    ),
                    details={"adapter_key": self.key},
                ),
                "",
            )
        with self._preview_transaction_lock:
            self._purge_expired_preview_transactions_locked()
            transaction = self._preview_transactions.get(token)
            if transaction is None:
                return (
                    None,
                    ActionResult.blocked(
                        kind=spec.kind,
                        competence=spec.competence,
                        code="agent.cv.preview_token_invalid",
                        message=(
                            QCoreApplication.translate(
                                "AgentMessages",
                                "CV action не применён: preview token неизвестен, уже "
                                "использован или вытеснен. Повторите preview.",
                            )
                        ),
                        details={
                            "adapter_key": self.key,
                            "preview_transaction_schema_version": (
                                CV_PREVIEW_TRANSACTION_SCHEMA_VERSION
                            ),
                        },
                    ),
                    "",
                )
            if transaction.action_kind != spec.kind:
                return (
                    None,
                    ActionResult.blocked(
                        kind=spec.kind,
                        competence=spec.competence,
                        code="agent.cv.preview_token_action_mismatch",
                        message=(
                            QCoreApplication.translate(
                                "AgentMessages",
                                "CV action не применён: preview token выдан для другого "
                                "действия.",
                            )
                        ),
                        details={"adapter_key": self.key},
                    ),
                    "",
                )
            if transaction.owner is not owner:
                self._preview_transactions.pop(token)
                return (
                    None,
                    ActionResult.blocked(
                        kind=spec.kind,
                        competence=spec.competence,
                        code="agent.cv.preview_owner_changed",
                        message=QCoreApplication.translate(
                            "AgentCVParameters",
                            "Редактор CV заменён. Подготовьте действие заново.",
                        ),
                    ),
                    "",
                )
            if transaction.request_digest != request_digest:
                return (
                    None,
                    ActionResult.blocked(
                        kind=spec.kind,
                        competence=spec.competence,
                        code="agent.cv.preview_token_request_mismatch",
                        message=(
                            QCoreApplication.translate(
                                "AgentMessages",
                                "CV action не применён: параметры подтверждаемого действия "
                                "отличаются от показанного preview.",
                            )
                        ),
                        details={"adapter_key": self.key},
                    ),
                    "",
                )
            if transaction.context_digest != context_digest:
                return (
                    None,
                    ActionResult.blocked(
                        kind=spec.kind,
                        competence=spec.competence,
                        code="agent.cv.preview_token_context_mismatch",
                        message=(
                            QCoreApplication.translate(
                                "AgentMessages",
                                "CV action не применён: agent context/session отличается "
                                "от контекста показанного preview.",
                            )
                        ),
                        details={"adapter_key": self.key},
                    ),
                    "",
                )
            transaction = self._preview_transactions.pop(token)
        try:
            snapshot = json.loads(transaction.payload_json)
        except Exception as exc:
            logger.exception(
                "agent.cv.preview_transaction_corrupt kind=%s",
                spec.kind,
            )
            return (
                None,
                _failed(
                    spec,
                    "agent.cv.preview_transaction_corrupt",
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Не удалось прочитать сохранённый CV preview transaction: {exc}",
                    ).format(exc=exc),
                    {"adapter_key": self.key},
                ),
                "",
            )
        if not isinstance(snapshot, dict):
            return (
                None,
                _failed(
                    spec,
                    "agent.cv.preview_transaction_corrupt",
                    QCoreApplication.translate(
                        "AgentMessages",
                        "Сохранённый CV preview transaction имеет неверный формат.",
                    ),
                    {"adapter_key": self.key},
                ),
                "",
            )
        return snapshot, None, token

    def discard_preview_token(self, token: str) -> bool:
        normalized = str(token or "").strip()
        if not normalized:
            return False
        with self._preview_transaction_lock:
            return self._preview_transactions.pop(normalized, None) is not None

    def _purge_expired_preview_transactions_locked(self) -> None:
        cutoff = time.monotonic() - _CV_PREVIEW_TRANSACTION_TTL_SECONDS
        expired = [
            token
            for token, transaction in self._preview_transactions.items()
            if transaction.issued_monotonic <= cutoff
        ]
        for token in expired:
            self._preview_transactions.pop(token, None)

    def _preview_transaction_cache_bytes_locked(self) -> int:
        return sum(
            transaction.payload_bytes
            for transaction in self._preview_transactions.values()
        )


def _preview_transaction_request_digest(request: ActionRequest) -> str:
    canonical = canonical_json(
        {
            "kind": str(request.kind or ""),
            "input_payload": dict(request.input_payload or {}),
        }
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _preview_transaction_context_digest(request: ActionRequest) -> str:
    context = request.context
    payload: dict[str, Any]
    if context is None:
        payload = {"present": False}
    else:
        payload = {
            "present": True,
            "source": str(context.source or ""),
            "competence": str(context.competence or ""),
            "subject_type": str(context.subject_type or ""),
            "subject_id": str(context.subject_id or ""),
            "project_path": str(context.project_path or ""),
            "session_id": str(context.session_id or ""),
            "metadata": dict(context.metadata or {}),
        }
    canonical = canonical_json(payload)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
