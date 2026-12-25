"""Build disk-backed LLM labeling requests from action bundles."""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..deterministic.roi import ActionRoiConfig, build_click_roi
from ..domain.coordinates import CAPTURE_FRAME_PX, Rect
from ..domain.manifests import ActionCvArtifactLayout
from ..domain.models import ActionBundle, ActionCvDiagnostic
from ...app_mode import AppMode
from .catalog import ActionCvMethodCatalog, build_action_cv_method_catalog

ACTION_LLM_REQUEST_ROLE = "action_cv_llm_labeling_request"
ACTION_LLM_PROMPT_VERSION = "action-cv-llm-labeling.v1"
ACTION_LLM_IMAGE_POLICY_VERSION = "action-cv-image-privacy.v1"
IMAGE_PRIVACY_MODE_ROI_ONLY = "roi_only"
IMAGE_PRIVACY_MODE_ALLOW_UNREDACTED = "allow_unredacted"
IMAGE_PRIVACY_MODE_BLOCK_UNREDACTED = "block_unredacted"
ACTION_LLM_RESPONSE_CONTRACT_OBJECT_DESCRIPTOR = "object_descriptor"
ACTION_LLM_RESPONSE_CONTRACT_CV_PLAN = "cv_plan"
ACTION_LLM_RESPONSE_CONTRACT_HYBRID = "hybrid_plan_and_descriptor"
ACTION_LLM_RESPONSE_CONTRACTS = frozenset(
    {
        ACTION_LLM_RESPONSE_CONTRACT_OBJECT_DESCRIPTOR,
        ACTION_LLM_RESPONSE_CONTRACT_CV_PLAN,
        ACTION_LLM_RESPONSE_CONTRACT_HYBRID,
    }
)
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ActionLlmImageRef:
    phase: str
    frame_id: str
    path: str
    primary: bool = False
    content_hash: str = ""
    source_path: str = ""
    source_content_hash: str = ""
    width: int = 0
    height: int = 0
    privacy_mode: str = IMAGE_PRIVACY_MODE_ROI_ONLY
    redacted: bool = True

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "phase": self.phase,
            "frame_id": self.frame_id,
            "path": self.path,
            "primary": self.primary,
            "privacy_mode": self.privacy_mode,
            "redacted": self.redacted,
        }
        _add_if(payload, "content_hash", self.content_hash)
        _add_if(payload, "source_path", self.source_path)
        _add_if(payload, "source_content_hash", self.source_content_hash)
        _add_if(payload, "width", self.width)
        _add_if(payload, "height", self.height)
        return payload


@dataclass(frozen=True)
class ActionLlmLabelingRequest:
    request_id: str
    action_id: str
    bundle_ref: str
    prompt_version: str
    method_catalog_version: str
    system_prompt: str
    user_prompt: str
    image_refs: tuple[ActionLlmImageRef, ...]
    payload: dict[str, Any] = field(default_factory=dict)
    privacy: dict[str, Any] = field(default_factory=dict)
    diagnostics: tuple[ActionCvDiagnostic, ...] = ()
    input_hash: str = ""
    json_role: str = ACTION_LLM_REQUEST_ROLE
    schema_version: int = 1

    @property
    def has_blocking_diagnostics(self) -> bool:
        return any(diagnostic.severity == "error" for diagnostic in self.diagnostics)

    def to_dict(self) -> dict[str, Any]:
        return {
            "json_role": self.json_role,
            "schema_version": self.schema_version,
            "request_id": self.request_id,
            "action_id": self.action_id,
            "bundle_ref": self.bundle_ref,
            "prompt_version": self.prompt_version,
            "method_catalog_version": self.method_catalog_version,
            "input_hash": self.input_hash,
            "system_prompt": self.system_prompt,
            "user_prompt": self.user_prompt,
            "image_refs": [image.to_dict() for image in self.image_refs],
            "privacy": dict(self.privacy),
            "diagnostics": [
                diagnostic.to_dict() for diagnostic in self.diagnostics
            ],
            "payload": dict(self.payload),
        }


@dataclass(frozen=True)
class ActionLlmRequestBuilder:
    session_dir: Path
    layout: ActionCvArtifactLayout
    catalog: ActionCvMethodCatalog | None = None
    cv_mode: AppMode | str = AppMode.GENERAL
    prompt_version: str = ACTION_LLM_PROMPT_VERSION
    max_images_per_action: int = 3
    roi_config: ActionRoiConfig = ActionRoiConfig()
    image_privacy_mode: str = IMAGE_PRIVACY_MODE_ROI_ONLY
    redaction_padding_px: int = 16
    response_contract: str = ACTION_LLM_RESPONSE_CONTRACT_OBJECT_DESCRIPTOR
    descriptor_detail_level: str = "normal"
    include_future_search_recommendation: bool = True
    include_alternative_methods: bool = True
    require_review_default: bool = True

    def build_request(
        self,
        bundle: ActionBundle,
        *,
        bundle_ref: str = "",
    ) -> ActionLlmLabelingRequest:
        diagnostics: list[ActionCvDiagnostic] = []
        catalog = self.catalog or build_action_cv_method_catalog(cv_mode=self.cv_mode)
        point = bundle.target_point(CAPTURE_FRAME_PX)
        primary = bundle.primary_frame()
        raw_image_refs = self._raw_image_refs(bundle)
        roi_hint = None
        if point is not None and primary is not None:
            frame_size = self._frame_size(primary.path)
            if frame_size is not None:
                roi_hint = build_click_roi(
                    point,
                    frame_width=frame_size[0],
                    frame_height=frame_size[1],
                    config=self.roi_config,
                ).to_dict()

        privacy_mode = _normalized_image_privacy_mode(self.image_privacy_mode)
        image_refs = self._prepared_image_refs(
            bundle,
            raw_image_refs,
            roi_hint=roi_hint,
            diagnostics=diagnostics,
        )
        if not image_refs:
            diagnostics.append(
                ActionCvDiagnostic(
                    code="llm_request_no_images",
                    message="LLM request has no usable image refs after privacy preparation.",
                    severity="error",
                    action_id=bundle.action_id,
                    event_id=bundle.event.event_id,
                )
            )

        privacy = {
            "policy_version": ACTION_LLM_IMAGE_POLICY_VERSION,
            "mode": privacy_mode,
            "redaction_padding_px": max(0, int(self.redaction_padding_px)),
            "all_images_redacted": bool(image_refs)
            and all(image.redacted for image in image_refs),
            "remote_llm_allowed": bool(image_refs)
            and not any(diagnostic.severity == "error" for diagnostic in diagnostics),
        }
        response_contract = _normalized_response_contract(self.response_contract)
        payload = {
            "action": {
                "action_id": bundle.action_id,
                "event": bundle.event.to_dict(),
                "target_point": point.to_dict() if point is not None else None,
            },
            "frames": [image.to_dict() for image in image_refs],
            "cv_mode": str(getattr(catalog, "cv_mode", self.cv_mode) or ""),
            "roi_hint": roi_hint,
            "privacy": privacy,
            "method_catalog": catalog.to_dict(),
            "response_contract": response_contract,
            "response_schema": _response_schema(response_contract),
            "instructions": {
                "response_contract": response_contract,
                "use_only_step_type_from_catalog": True,
                "coordinates_space": "capture_frame_px",
                "return_single_plan": response_contract
                in {
                    ACTION_LLM_RESPONSE_CONTRACT_CV_PLAN,
                    ACTION_LLM_RESPONSE_CONTRACT_HYBRID,
                },
                "return_object_descriptor": response_contract
                in {
                    ACTION_LLM_RESPONSE_CONTRACT_OBJECT_DESCRIPTOR,
                    ACTION_LLM_RESPONSE_CONTRACT_HYBRID,
                },
                "descriptor_detail_level": str(self.descriptor_detail_level or "normal"),
                "include_future_search_recommendation": bool(
                    self.include_future_search_recommendation
                ),
                "include_alternative_methods": bool(self.include_alternative_methods),
                "require_review_default": bool(self.require_review_default),
                "image_refs_are_privacy_prepared": True,
            },
        }
        stable_hash = _stable_hash(
            {
                "prompt_version": self.prompt_version,
                "catalog_version": catalog.version,
                "action": payload["action"],
                "frames": payload["frames"],
                "roi_hint": roi_hint,
                "privacy": privacy,
                "response_contract": response_contract,
                "descriptor_detail_level": str(self.descriptor_detail_level or "normal"),
                "include_future_search_recommendation": bool(
                    self.include_future_search_recommendation
                ),
                "include_alternative_methods": bool(self.include_alternative_methods),
            }
        )
        request_id = f"llm_req_{_safe_name(bundle.action_id)}_{stable_hash[:12]}"
        request = ActionLlmLabelingRequest(
            request_id=request_id,
            action_id=bundle.action_id,
            bundle_ref=bundle_ref
            or _relative_path(
                self.layout.bundle_path(bundle.action_id),
                self.layout.root,
            ),
            prompt_version=self.prompt_version,
            method_catalog_version=catalog.version,
            system_prompt=_system_prompt(response_contract),
            user_prompt=_user_prompt(payload),
            image_refs=image_refs,
            payload=payload,
            privacy=privacy,
            diagnostics=tuple(diagnostics),
            input_hash=f"sha256:{stable_hash}",
        )
        log_payload = {
            "action_id": bundle.action_id,
            "request_id": request.request_id,
            "raw_images": len(raw_image_refs),
            "prepared_images": len(image_refs),
            "privacy_mode": privacy_mode,
            "remote_llm_allowed": request.privacy.get("remote_llm_allowed"),
            "roi_hint": bool(roi_hint),
            "diagnostics": [diagnostic.code for diagnostic in request.diagnostics],
        }
        if request.has_blocking_diagnostics:
            logger.warning("Action CV LLM request has blocking diagnostics: %s", log_payload)
        else:
            logger.info("Action CV LLM request prepared: %s", log_payload)
        return request

    def write_request(
        self,
        bundle: ActionBundle,
        *,
        bundle_ref: str = "",
    ) -> Path:
        request = self.build_request(bundle, bundle_ref=bundle_ref)
        self.layout.llm_requests_dir.mkdir(parents=True, exist_ok=True)
        path = self.layout.llm_request_path(request.request_id)
        path.write_text(
            json.dumps(request.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        logger.info(
            "Action CV LLM request written: action_id=%s request_id=%s path=%s images=%s blocking=%s",
            request.action_id,
            request.request_id,
            path,
            len(request.image_refs),
            request.has_blocking_diagnostics,
        )
        return path

    def write_requests(
        self,
        bundles: tuple[ActionBundle, ...] | list[ActionBundle],
    ) -> tuple[Path, ...]:
        return tuple(self.write_request(bundle) for bundle in bundles)

    def _raw_image_refs(self, bundle: ActionBundle) -> tuple[ActionLlmImageRef, ...]:
        primary = bundle.primary_frame()
        refs: list[ActionLlmImageRef] = []
        for frame in bundle.frames:
            if not frame.path:
                continue
            refs.append(
                ActionLlmImageRef(
                    phase=frame.phase,
                    frame_id=frame.frame_id,
                    path=frame.path,
                    primary=primary is not None and frame.frame_id == primary.frame_id,
                    privacy_mode=IMAGE_PRIVACY_MODE_ALLOW_UNREDACTED,
                    redacted=False,
                )
            )
        preferred = {"action": 0, "after": 1, "before": 2}
        refs.sort(key=lambda item: (preferred.get(item.phase, 99), item.frame_id))
        return tuple(refs[: max(1, int(self.max_images_per_action))])

    def _prepared_image_refs(
        self,
        bundle: ActionBundle,
        raw_refs: tuple[ActionLlmImageRef, ...],
        *,
        roi_hint: dict[str, Any] | None,
        diagnostics: list[ActionCvDiagnostic],
    ) -> tuple[ActionLlmImageRef, ...]:
        mode = _normalized_image_privacy_mode(self.image_privacy_mode)
        refs: list[ActionLlmImageRef] = []
        for raw_ref in raw_refs:
            source_path = _resolve_frame_path(raw_ref.path, self.session_dir, self.layout)
            if source_path is None or not source_path.exists():
                diagnostics.append(
                    ActionCvDiagnostic(
                        code="llm_image_path_missing",
                        message="LLM image source path does not exist.",
                        severity="error",
                        action_id=bundle.action_id,
                        event_id=bundle.event.event_id,
                        frame_id=raw_ref.frame_id,
                        details={"path": raw_ref.path},
                    )
                )
                continue

            source_hash = _file_hash(source_path)
            if mode == IMAGE_PRIVACY_MODE_ALLOW_UNREDACTED:
                width, height = _image_size(source_path)
                refs.append(
                    ActionLlmImageRef(
                        phase=raw_ref.phase,
                        frame_id=raw_ref.frame_id,
                        path=_relative_path(source_path, self.layout.root),
                        primary=raw_ref.primary,
                        content_hash=source_hash,
                        source_path=raw_ref.path,
                        source_content_hash=source_hash,
                        width=width,
                        height=height,
                        privacy_mode=mode,
                        redacted=False,
                    )
                )
                continue

            if mode == IMAGE_PRIVACY_MODE_BLOCK_UNREDACTED:
                diagnostics.append(
                    ActionCvDiagnostic(
                        code="llm_privacy_unredacted_images_blocked",
                        message="LLM image policy blocks unredacted screenshot transfer.",
                        severity="error",
                        action_id=bundle.action_id,
                        event_id=bundle.event.event_id,
                        frame_id=raw_ref.frame_id,
                        details={"path": raw_ref.path},
                    )
                )
                continue

            if roi_hint is None:
                diagnostics.append(
                    ActionCvDiagnostic(
                        code="llm_privacy_roi_missing",
                        message="ROI-only LLM image redaction requires an action ROI hint.",
                        severity="error",
                        action_id=bundle.action_id,
                        event_id=bundle.event.event_id,
                        frame_id=raw_ref.frame_id,
                        details={"path": raw_ref.path},
                    )
                )
                continue

            target_path = self.layout.llm_image_path(
                action_id=bundle.action_id,
                phase=raw_ref.phase,
                frame_id=raw_ref.frame_id,
            )
            redacted = _write_roi_only_image(
                source_path,
                target_path,
                Rect.from_dict(roi_hint),
                padding_px=max(0, int(self.redaction_padding_px)),
            )
            if not redacted.ok:
                diagnostics.append(
                    ActionCvDiagnostic(
                        code=redacted.diagnostic_code,
                        message=redacted.message,
                        severity="error",
                        action_id=bundle.action_id,
                        event_id=bundle.event.event_id,
                        frame_id=raw_ref.frame_id,
                        details={"path": raw_ref.path},
                    )
                )
                continue
            content_hash = _file_hash(target_path)
            refs.append(
                ActionLlmImageRef(
                    phase=raw_ref.phase,
                    frame_id=raw_ref.frame_id,
                    path=_relative_path(target_path, self.layout.root),
                    primary=raw_ref.primary,
                    content_hash=content_hash,
                    source_path=raw_ref.path,
                    source_content_hash=source_hash,
                    width=redacted.width,
                    height=redacted.height,
                    privacy_mode=IMAGE_PRIVACY_MODE_ROI_ONLY,
                    redacted=True,
                )
            )
        return tuple(refs)

    def _frame_size(self, raw_path: str) -> tuple[int, int] | None:
        path = _resolve_frame_path(raw_path, self.session_dir, self.layout)
        if path is None:
            return None
        width, height = _image_size(path)
        return (width, height) if width and height else None


@dataclass(frozen=True)
class _RedactedImageResult:
    ok: bool
    width: int = 0
    height: int = 0
    diagnostic_code: str = ""
    message: str = ""


def _system_prompt(response_contract: str) -> str:
    contract = _normalized_response_contract(response_contract)
    role = (
        "planner and object descriptor"
        if contract == ACTION_LLM_RESPONSE_CONTRACT_HYBRID
        else (
            "object descriptor"
            if contract == ACTION_LLM_RESPONSE_CONTRACT_OBJECT_DESCRIPTOR
            else "computer vision planner"
        )
    )
    return (
        f"You are an action-based {role} for Screph. "
        "You receive one user action, related screenshots, a coordinate contract, "
        "and a whitelist of CV pipeline step_type values. "
        "Return only valid JSON. Do not invent operations, parameters, or coordinate spaces."
    )


def _user_prompt(payload: dict[str, Any]) -> str:
    compact = json.dumps(payload, ensure_ascii=False, indent=2)
    contract = _normalized_response_contract(payload.get("response_contract"))
    if contract == ACTION_LLM_RESPONSE_CONTRACT_OBJECT_DESCRIPTOR:
        lead = (
            "Describe the object the user interacted with. Return object identity, "
            "estimated size/bbox when visible, visual features, and a future_search "
            "recommendation with method, params, ROI advice, confidence and alternatives. "
            "Do not return executable steps unless they are part of future_search."
        )
    elif contract == ACTION_LLM_RESPONSE_CONTRACT_HYBRID:
        lead = (
            "Describe the object the user interacted with and build one executable "
            "ActionCvPlan. Use future_search for the recommended future detection "
            "method, and steps for the runtime plan."
        )
    else:
        lead = "Build one executable ActionCvPlan for the action target."
    return (
        f"{lead} Use capture_frame_px coordinates. Prefer a tight ROI around the "
        "object the user interacted with. Use only method_catalog.entries[].step_type "
        "values and only params listed for that step. JSON input follows:\n"
        f"{compact}"
    )


def _response_schema(response_contract: str) -> dict[str, Any]:
    contract = _normalized_response_contract(response_contract)
    object_descriptor = {
        "object": {
            "description": "string",
            "target_kind": "string",
            "action_relation": "string",
            "bbox_estimate": {
                "space": "capture_frame_px",
                "x": "number",
                "y": "number",
                "width": "number",
                "height": "number",
            },
            "dimensions_px": {"width": "number", "height": "number"},
            "visual_features": ["string"],
        },
        "future_search": {
            "recommended_step_type": "catalog step_type",
            "params": "object",
            "roi": "capture_frame_px rect or null",
            "confidence": "number 0..1",
            "rationale": "string",
            "alternatives": [
                {
                    "step_type": "catalog step_type",
                    "params": "object",
                    "reason": "string",
                }
            ],
        },
        "risk_flags": ["string"],
        "requires_review": True,
    }
    plan_schema = {
        "plan_id": "string",
        "action_id": "string",
        "roi": {
            "space": "capture_frame_px",
            "x": "number",
            "y": "number",
            "width": "number",
            "height": "number",
        },
        "steps": [
            {
                "step_id": "string",
                "step_type": "catalog step_type",
                "params": "object",
            }
        ],
        "confidence": "number 0..1",
        "rationale": "string",
        "risk_flags": ["string"],
        "requires_review": True,
    }
    if contract == ACTION_LLM_RESPONSE_CONTRACT_OBJECT_DESCRIPTOR:
        return object_descriptor
    if contract == ACTION_LLM_RESPONSE_CONTRACT_HYBRID:
        return {**object_descriptor, "plan": plan_schema}
    return plan_schema


def _resolve_frame_path(
    raw_path: str,
    session_dir: Path,
    layout: ActionCvArtifactLayout,
) -> Path | None:
    if not raw_path:
        return None
    path = Path(raw_path)
    if path.is_absolute():
        return path
    layout_path = layout.root / path
    if layout_path.exists():
        return layout_path
    return session_dir / path


def _write_roi_only_image(
    source_path: Path,
    target_path: Path,
    roi: Rect,
    *,
    padding_px: int,
) -> _RedactedImageResult:
    try:
        import cv2
        import numpy as np
    except Exception:
        return _RedactedImageResult(
            ok=False,
            diagnostic_code="llm_privacy_redaction_dependencies_missing",
            message="OpenCV and NumPy are required for ROI-only LLM image redaction.",
        )
    image = cv2.imread(str(source_path), cv2.IMREAD_COLOR)
    if image is None:
        return _RedactedImageResult(
            ok=False,
            diagnostic_code="llm_privacy_redaction_image_load_failed",
            message="OpenCV could not read the source image for LLM redaction.",
        )
    height, width = image.shape[:2]
    x1 = max(0, int(round(roi.x)) - padding_px)
    y1 = max(0, int(round(roi.y)) - padding_px)
    x2 = min(width, int(round(roi.right)) + padding_px)
    y2 = min(height, int(round(roi.bottom)) + padding_px)
    if x2 <= x1 or y2 <= y1:
        return _RedactedImageResult(
            ok=False,
            diagnostic_code="llm_privacy_redaction_roi_empty",
            message="ROI-only LLM image redaction produced an empty safe region.",
        )
    redacted = np.full_like(image, 238)
    redacted[y1:y2, x1:x2] = image[y1:y2, x1:x2]
    target_path.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(target_path), redacted):
        return _RedactedImageResult(
            ok=False,
            diagnostic_code="llm_privacy_redaction_write_failed",
            message="Could not write ROI-only redacted LLM image.",
        )
    return _RedactedImageResult(ok=True, width=int(width), height=int(height))


def _image_size(path: Path) -> tuple[int, int]:
    try:
        import cv2

        image = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if image is None:
            return 0, 0
        height, width = image.shape[:2]
        return int(width), int(height)
    except Exception:
        return 0, 0


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return f"sha256:{digest.hexdigest()}"


def _normalized_image_privacy_mode(value: str) -> str:
    mode = str(value or IMAGE_PRIVACY_MODE_ROI_ONLY)
    if mode in {
        IMAGE_PRIVACY_MODE_ROI_ONLY,
        IMAGE_PRIVACY_MODE_ALLOW_UNREDACTED,
        IMAGE_PRIVACY_MODE_BLOCK_UNREDACTED,
    }:
        return mode
    return IMAGE_PRIVACY_MODE_ROI_ONLY


def _normalized_response_contract(value: object) -> str:
    contract = str(value or ACTION_LLM_RESPONSE_CONTRACT_OBJECT_DESCRIPTOR).strip()
    if contract in ACTION_LLM_RESPONSE_CONTRACTS:
        return contract
    return ACTION_LLM_RESPONSE_CONTRACT_OBJECT_DESCRIPTOR


def _relative_path(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def _stable_hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def _add_if(payload: dict[str, Any], key: str, value: Any) -> None:
    if value in (None, "", 0, False):
        return
    payload[key] = value


def _safe_name(value: str) -> str:
    cleaned = "".join(char if char.isalnum() or char in {"-", "_"} else "_" for char in value)
    return cleaned.strip("_") or "item"
