"""Sequential disk-backed LLM planning queue for action CV bundles."""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

from ..domain.manifests import ActionCvArtifactLayout
from ..domain.models import ActionBundle, ActionCvDiagnostic, ActionCvPlan
from .request_builder import (
    ActionLlmLabelingRequest,
    ActionLlmRequestBuilder,
)
from .response_parser import ActionLlmPlanResponseParser

ACTION_LLM_RESPONSE_ROLE = "action_cv_llm_labeling_response"
logger = logging.getLogger(__name__)


class ActionLlmClient(Protocol):
    def invoke_action_labeling(
        self,
        request: ActionLlmLabelingRequest,
        *,
        cancel_requested: Callable[[], bool] | None = None,
        progress_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> Any:
        """Return an LLM response for `request` as text, dict, or client response."""


@dataclass(frozen=True)
class ActionLlmClientResponse:
    text: str
    model: str = ""
    provider: str = ""
    latency_ms: int = 0
    usage: dict[str, Any] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "model": self.model,
            "provider": self.provider,
            "latency_ms": self.latency_ms,
            "usage": dict(self.usage),
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True)
class ActionLlmResponseArtifact:
    request_id: str
    action_id: str
    status: str
    request_ref: str
    cache_key: str
    cache_hit: bool = False
    client: dict[str, Any] = field(default_factory=dict)
    raw_text: str = ""
    raw_payload: dict[str, Any] = field(default_factory=dict)
    plan: ActionCvPlan | None = None
    diagnostics: tuple[ActionCvDiagnostic, ...] = ()
    json_role: str = ACTION_LLM_RESPONSE_ROLE
    schema_version: int = 1

    @property
    def ok(self) -> bool:
        return self.plan is not None and self.status in {"parsed", "cache_hit"}

    def to_dict(self) -> dict[str, Any]:
        return {
            "json_role": self.json_role,
            "schema_version": self.schema_version,
            "request_id": self.request_id,
            "action_id": self.action_id,
            "status": self.status,
            "request_ref": self.request_ref,
            "cache_key": self.cache_key,
            "cache_hit": self.cache_hit,
            "client": dict(self.client),
            "raw_text": self.raw_text,
            "raw_payload": dict(self.raw_payload),
            "plan": self.plan.to_dict() if self.plan is not None else None,
            "diagnostics": [
                diagnostic.to_dict() for diagnostic in self.diagnostics
            ],
        }


@dataclass(frozen=True)
class ActionLlmPlanningItemResult:
    bundle: ActionBundle
    request: ActionLlmLabelingRequest
    request_path: Path
    response_path: Path | None
    response: ActionLlmResponseArtifact

    @property
    def plan(self) -> ActionCvPlan | None:
        return self.response.plan


@dataclass(frozen=True)
class ActionLlmPlanningQueueResult:
    items: tuple[ActionLlmPlanningItemResult, ...]
    diagnostics: tuple[ActionCvDiagnostic, ...]
    cancelled: bool = False

    @property
    def plans(self) -> tuple[ActionCvPlan, ...]:
        return tuple(item.plan for item in self.items if item.plan is not None)

    @property
    def stats(self) -> dict[str, Any]:
        statuses: dict[str, int] = {}
        for item in self.items:
            statuses[item.response.status] = statuses.get(item.response.status, 0) + 1
        diagnostics_by_severity: dict[str, int] = {}
        for diagnostic in self.diagnostics:
            diagnostics_by_severity[diagnostic.severity] = (
                diagnostics_by_severity.get(diagnostic.severity, 0) + 1
            )
        return {
            "items_total": len(self.items),
            "plans_total": len(self.plans),
            "cancelled": self.cancelled,
            "statuses": statuses,
            "diagnostics_by_severity": diagnostics_by_severity,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "stats": self.stats,
            "items": [
                {
                    "action_id": item.bundle.action_id,
                    "request_path": str(item.request_path),
                    "response_path": str(item.response_path) if item.response_path else "",
                    "response": item.response.to_dict(),
                }
                for item in self.items
            ],
            "diagnostics": [
                diagnostic.to_dict() for diagnostic in self.diagnostics
            ],
        }


@dataclass(frozen=True)
class ActionLlmResponseCache:
    root: Path

    def get(
        self,
        request: ActionLlmLabelingRequest,
        *,
        client_id: str = "",
    ) -> dict[str, Any] | None:
        path = self.path_for(request, client_id=client_id)
        if not path.exists():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None
        return payload if isinstance(payload, dict) else None

    def put(
        self,
        request: ActionLlmLabelingRequest,
        response_payload: dict[str, Any],
        *,
        client_id: str = "",
    ) -> Path:
        path = self.path_for(request, client_id=client_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(response_payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return path

    def path_for(
        self,
        request: ActionLlmLabelingRequest,
        *,
        client_id: str = "",
    ) -> Path:
        return self.root / f"{cache_key_for_request(request, client_id=client_id)}.json"


@dataclass(frozen=True)
class ActionLlmPlanningQueue:
    session_dir: Path
    layout: ActionCvArtifactLayout
    client: ActionLlmClient
    request_builder: ActionLlmRequestBuilder | None = None
    parser: ActionLlmPlanResponseParser | None = None
    cache: ActionLlmResponseCache | None = None
    client_id: str = ""
    use_cache: bool = True
    retry_count: int = 0

    def run(
        self,
        bundles: tuple[ActionBundle, ...] | list[ActionBundle],
        *,
        cancel_requested: Callable[[], bool] | None = None,
        max_actions: int | None = None,
        progress_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> ActionLlmPlanningQueueResult:
        builder = self.request_builder or ActionLlmRequestBuilder(
            session_dir=self.session_dir,
            layout=self.layout,
        )
        parser = self.parser or ActionLlmPlanResponseParser()
        cache = self.cache or ActionLlmResponseCache(
            self.layout.llm_responses_dir / "cache"
        )

        self.layout.llm_requests_dir.mkdir(parents=True, exist_ok=True)
        self.layout.llm_responses_dir.mkdir(parents=True, exist_ok=True)
        diagnostics: list[ActionCvDiagnostic] = []
        items: list[ActionLlmPlanningItemResult] = []
        cancelled = False
        selected_bundles = list(bundles)
        if max_actions is not None:
            selected_bundles = selected_bundles[: max(0, int(max_actions))]

        actions_total = len(selected_bundles)
        logger.info(
            "Action CV LLM queue starting: session_dir=%s actions_total=%s cache=%s retry_count=%s client_id=%s",
            self.session_dir,
            actions_total,
            self.use_cache,
            self.retry_count,
            self.client_id,
        )
        self._write_summary(items, diagnostics, cancelled)
        for index, bundle in enumerate(selected_bundles, start=1):
            if cancel_requested is not None and cancel_requested():
                cancelled = True
                diagnostics.append(
                    ActionCvDiagnostic(
                        code="llm_planning_cancelled",
                        message="LLM planning queue was cancelled before the next action.",
                        severity="warning",
                        action_id=bundle.action_id,
                    )
                )
                _emit_progress(
                    progress_callback,
                    {
                        "event": "llm_planning_cancelled",
                        "action_id": bundle.action_id,
                        "actions_done": len(items),
                        "actions_total": actions_total,
                    },
                )
                logger.info(
                    "Action CV LLM queue cancelled before action: action_id=%s actions_done=%s/%s",
                    bundle.action_id,
                    len(items),
                    actions_total,
                )
                self._write_summary(items, diagnostics, cancelled)
                break

            logger.info(
                "Action CV LLM item starting: action_id=%s action_index=%s/%s frames=%s durable_frames=%s",
                bundle.action_id,
                index,
                actions_total,
                len(bundle.frames),
                bundle.durable_image_count,
            )
            _emit_progress(
                progress_callback,
                {
                    "event": "llm_item_started",
                    "action_id": bundle.action_id,
                    "action_index": index,
                    "actions_done": len(items),
                    "actions_total": actions_total,
                },
            )
            request = builder.build_request(bundle)
            request_path = self._write_request(request)
            response = self._response_from_cache_or_client(
                bundle,
                request,
                request_path,
                parser,
                cache,
                diagnostics,
                cancel_requested=cancel_requested,
                progress_callback=progress_callback,
            )
            response_path = self._write_response(response)
            item_result = ActionLlmPlanningItemResult(
                bundle=bundle,
                request=request,
                request_path=request_path,
                response_path=response_path,
                response=response,
            )
            items.append(item_result)
            self._write_summary(items, diagnostics, cancelled)
            _emit_progress(
                progress_callback,
                {
                    "event": "llm_item_finished",
                    "action_id": bundle.action_id,
                    "action_index": index,
                    "actions_done": len(items),
                    "actions_total": actions_total,
                    "status": response.status,
                    "response_path": str(response_path),
                },
            )
            logger.info(
                "Action CV LLM item finished: action_id=%s action_index=%s/%s status=%s cache_hit=%s plan=%s diagnostics=%s response=%s",
                bundle.action_id,
                index,
                actions_total,
                response.status,
                response.cache_hit,
                bool(response.plan),
                _diagnostic_counts(response.diagnostics),
                response_path,
            )
            if cancel_requested is not None and cancel_requested():
                cancelled = True
                if not any(
                    diagnostic.code == "llm_planning_cancelled"
                    and diagnostic.action_id == bundle.action_id
                    for diagnostic in diagnostics
                ):
                    diagnostics.append(
                        ActionCvDiagnostic(
                            code="llm_planning_cancelled",
                            message="LLM planning queue was cancelled during the active VLM request.",
                            severity="warning",
                            action_id=bundle.action_id,
                            event_id=bundle.event.event_id,
                        )
                    )
                _emit_progress(
                    progress_callback,
                    {
                        "event": "llm_planning_cancelled",
                        "action_id": bundle.action_id,
                        "actions_done": len(items),
                        "actions_total": actions_total,
                    },
                )
                logger.info(
                    "Action CV LLM queue cancelled after active item: action_id=%s actions_done=%s/%s",
                    bundle.action_id,
                    len(items),
                    actions_total,
                )
                self._write_summary(items, diagnostics, cancelled)
                break

        self._write_summary(items, diagnostics, cancelled)
        logger.info(
            "Action CV LLM queue finished: session_dir=%s items=%s/%s cancelled=%s diagnostics=%s",
            self.session_dir,
            len(items),
            actions_total,
            cancelled,
            _diagnostic_counts(tuple(diagnostics)),
        )
        return ActionLlmPlanningQueueResult(
            items=tuple(items),
            diagnostics=tuple(diagnostics),
            cancelled=cancelled,
        )

    def _response_from_cache_or_client(
        self,
        bundle: ActionBundle,
        request: ActionLlmLabelingRequest,
        request_path: Path,
        parser: ActionLlmPlanResponseParser,
        cache: ActionLlmResponseCache,
        diagnostics: list[ActionCvDiagnostic],
        cancel_requested: Callable[[], bool] | None = None,
        progress_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> ActionLlmResponseArtifact:
        cache_key = cache_key_for_request(request, client_id=self.client_id)
        request_ref = _relative_path(request_path, self.layout.root)
        if request.diagnostics:
            diagnostics.extend(request.diagnostics)
        blocking_diagnostics = tuple(
            diagnostic
            for diagnostic in request.diagnostics
            if diagnostic.severity == "error"
        )
        if blocking_diagnostics:
            status = (
                "blocked_privacy"
                if any(
                    diagnostic.code.startswith("llm_privacy")
                    or diagnostic.code.startswith("llm_image")
                    or diagnostic.code == "llm_request_no_images"
                    for diagnostic in blocking_diagnostics
                )
                else "blocked_request"
            )
            logger.warning(
                "Action CV LLM request blocked before client call: action_id=%s status=%s diagnostics=%s request=%s",
                request.action_id,
                status,
                [diagnostic.code for diagnostic in blocking_diagnostics],
                request_path,
            )
            return ActionLlmResponseArtifact(
                request_id=request.request_id,
                action_id=request.action_id,
                status=status,
                request_ref=request_ref,
                cache_key=cache_key,
                diagnostics=blocking_diagnostics,
            )
        cached = cache.get(request, client_id=self.client_id) if self.use_cache else None
        if cached is not None:
            logger.info(
                "Action CV LLM cache hit: action_id=%s request_id=%s cache_key=%s",
                request.action_id,
                request.request_id,
                cache_key,
            )
            artifact = self._artifact_from_payload(
                cached,
                request=request,
                request_ref=request_ref,
                cache_key=cache_key,
                cache_hit=True,
                parser=parser,
            )
            diagnostics.extend(artifact.diagnostics)
            return artifact

        logger.info(
            "Action CV LLM invoking client: action_id=%s request_id=%s images=%s cache_key=%s",
            request.action_id,
            request.request_id,
            len(request.image_refs),
            cache_key,
        )
        client_response = self._invoke_with_retries(
            bundle,
            request,
            diagnostics,
            cancel_requested=cancel_requested,
            progress_callback=progress_callback,
        )
        if client_response is None:
            artifact = ActionLlmResponseArtifact(
                request_id=request.request_id,
                action_id=request.action_id,
                status="failed_retryable",
                request_ref=request_ref,
                cache_key=cache_key,
                diagnostics=tuple(
                    diagnostic
                    for diagnostic in diagnostics
                    if diagnostic.action_id == bundle.action_id
                ),
            )
            logger.warning(
                "Action CV LLM client failed after retries: action_id=%s request_id=%s diagnostics=%s",
                request.action_id,
                request.request_id,
                _diagnostic_counts(artifact.diagnostics),
            )
            return artifact

        parse = parser.parse(client_response.text, action_id=bundle.action_id)
        status = "parsed" if parse.ok else "invalid_response"
        artifact = ActionLlmResponseArtifact(
            request_id=request.request_id,
            action_id=request.action_id,
            status=status,
            request_ref=request_ref,
            cache_key=cache_key,
            client={
                "client_id": self.client_id,
                "model": client_response.model,
                "provider": client_response.provider,
                "latency_ms": client_response.latency_ms,
                "usage": dict(client_response.usage),
                "warnings": list(client_response.warnings),
            },
            raw_text=client_response.text,
            raw_payload=parse.raw_payload,
            plan=parse.plan,
            diagnostics=tuple(parse.diagnostics),
        )
        diagnostics.extend(artifact.diagnostics)
        logger.info(
            "Action CV LLM client response parsed: action_id=%s request_id=%s status=%s model=%s provider=%s latency_ms=%s diagnostics=%s",
            request.action_id,
            request.request_id,
            status,
            client_response.model,
            client_response.provider,
            client_response.latency_ms,
            _diagnostic_counts(artifact.diagnostics),
        )
        if self.use_cache and artifact.ok and artifact.raw_text:
            cache.put(
                request,
                artifact.to_dict(),
                client_id=self.client_id,
            )
        return artifact

    def _artifact_from_payload(
        self,
        payload: dict[str, Any],
        *,
        request: ActionLlmLabelingRequest,
        request_ref: str,
        cache_key: str,
        cache_hit: bool,
        parser: ActionLlmPlanResponseParser,
    ) -> ActionLlmResponseArtifact:
        raw_text = str(payload.get("raw_text") or payload.get("text") or "")
        plan_payload = payload.get("plan")
        if raw_text:
            parse = parser.parse(raw_text, action_id=request.action_id)
        elif isinstance(plan_payload, dict):
            parse = parser.parse(plan_payload, action_id=request.action_id)
        else:
            parse = parser.parse(dict(payload.get("raw_payload", {}) or {}), action_id=request.action_id)
        status = "cache_hit" if parse.ok else "invalid_response"
        return ActionLlmResponseArtifact(
            request_id=request.request_id,
            action_id=request.action_id,
            status=status,
            request_ref=request_ref,
            cache_key=cache_key,
            cache_hit=cache_hit,
            client=dict(payload.get("client", {}) or {}),
            raw_text=raw_text,
            raw_payload=parse.raw_payload,
            plan=parse.plan,
            diagnostics=tuple(parse.diagnostics),
        )

    def _invoke_with_retries(
        self,
        bundle: ActionBundle,
        request: ActionLlmLabelingRequest,
        diagnostics: list[ActionCvDiagnostic],
        cancel_requested: Callable[[], bool] | None = None,
        progress_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> ActionLlmClientResponse | None:
        attempts = max(1, int(self.retry_count) + 1)
        for attempt in range(1, attempts + 1):
            try:
                logger.info(
                    "Action CV LLM client attempt: action_id=%s request_id=%s attempt=%s/%s",
                    bundle.action_id,
                    request.request_id,
                    attempt,
                    attempts,
                )
                return _coerce_client_response(
                    self.client.invoke_action_labeling(
                        request,
                        cancel_requested=cancel_requested,
                        progress_callback=progress_callback,
                    )
                )
            except Exception as exc:
                if cancel_requested is not None and cancel_requested():
                    logger.info(
                        "Action CV LLM client cancelled: action_id=%s request_id=%s attempt=%s/%s error=%s",
                        bundle.action_id,
                        request.request_id,
                        attempt,
                        attempts,
                        exc,
                    )
                    diagnostics.append(
                        ActionCvDiagnostic(
                            code="llm_planning_cancelled",
                            message="LLM planning queue was cancelled during the active VLM request.",
                            severity="warning",
                            action_id=bundle.action_id,
                            event_id=bundle.event.event_id,
                            details={"attempt": attempt, "attempts": attempts},
                        )
                    )
                    _emit_progress(
                        progress_callback,
                        {
                            "event": "llm_planning_cancelled",
                            "action_id": bundle.action_id,
                            "request_id": request.request_id,
                            "attempt": attempt,
                            "attempts": attempts,
                        },
                    )
                    return None
                severity = "warning" if attempt < attempts else "error"
                logger.warning(
                    "Action CV LLM client attempt failed: action_id=%s request_id=%s attempt=%s/%s error=%s",
                    bundle.action_id,
                    request.request_id,
                    attempt,
                    attempts,
                    exc,
                    exc_info=attempt == attempts,
                )
                diagnostics.append(
                    ActionCvDiagnostic(
                        code="llm_client_invoke_failed",
                        message=f"LLM client invocation failed: {exc}",
                        severity=severity,
                        action_id=bundle.action_id,
                        event_id=bundle.event.event_id,
                        details={"attempt": attempt, "attempts": attempts},
                    )
                )
        return None

    def _write_request(self, request: ActionLlmLabelingRequest) -> Path:
        path = self.layout.llm_request_path(request.request_id)
        path.write_text(
            json.dumps(request.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return path

    def _write_response(self, response: ActionLlmResponseArtifact) -> Path:
        path = self.layout.llm_response_path(response.request_id)
        path.write_text(
            json.dumps(response.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return path

    def _write_summary(
        self,
        items: list[ActionLlmPlanningItemResult],
        diagnostics: list[ActionCvDiagnostic],
        cancelled: bool,
    ) -> None:
        path = self.layout.diagnostics_dir / "llm_planning_queue.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": 1,
            "cancelled": cancelled,
            "items": [
                {
                    "action_id": item.bundle.action_id,
                    "request": _relative_path(item.request_path, self.layout.root),
                    "response": (
                        _relative_path(item.response_path, self.layout.root)
                        if item.response_path
                        else ""
                    ),
                    "status": item.response.status,
                    "cache_hit": item.response.cache_hit,
                    "plan_id": item.plan.plan_id if item.plan is not None else "",
                }
                for item in items
            ],
            "diagnostics": [
                diagnostic.to_dict() for diagnostic in diagnostics
            ],
        }
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


def cache_key_for_request(
    request: ActionLlmLabelingRequest,
    *,
    client_id: str = "",
) -> str:
    payload = {
        "input_hash": request.input_hash,
        "image_hashes": [image.content_hash for image in request.image_refs],
        "privacy": dict(request.privacy),
        "prompt_version": request.prompt_version,
        "method_catalog_version": request.method_catalog_version,
        "client_id": client_id,
    }
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def _emit_progress(
    progress_callback: Callable[[dict[str, Any]], None] | None,
    payload: dict[str, Any],
) -> None:
    if progress_callback is None:
        return
    try:
        progress_callback(dict(payload))
    except Exception:
        return


def _coerce_client_response(value: Any) -> ActionLlmClientResponse:
    if isinstance(value, ActionLlmClientResponse):
        return value
    if isinstance(value, str):
        return ActionLlmClientResponse(text=value)
    if isinstance(value, dict):
        text = str(value.get("text") or value.get("raw_text") or json.dumps(value, ensure_ascii=False))
        return ActionLlmClientResponse(
            text=text,
            model=str(value.get("model", "")),
            provider=str(value.get("provider", "")),
            latency_ms=int(value.get("latency_ms", 0) or 0),
            usage=dict(value.get("usage", {}) or {}),
            warnings=tuple(str(item) for item in value.get("warnings", []) or ()),
        )
    text = getattr(value, "text", None)
    if text is not None:
        return ActionLlmClientResponse(
            text=str(text),
            model=str(getattr(value, "model", "")),
            provider=str(getattr(value, "provider", "")),
            latency_ms=int(getattr(value, "latency_ms", 0) or 0),
            usage=dict(getattr(value, "usage", {}) or {}),
            warnings=tuple(str(item) for item in getattr(value, "warnings", ()) or ()),
        )
    raise TypeError(f"Unsupported action LLM response type: {type(value)!r}")


def _relative_path(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def _diagnostic_counts(diagnostics: tuple[ActionCvDiagnostic, ...]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for diagnostic in diagnostics:
        severity = str(diagnostic.severity or "warning")
        counts[severity] = counts.get(severity, 0) + 1
    return counts
