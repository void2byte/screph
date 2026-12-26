"""Per-turn artifact consent helpers for agent chat requests."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .workspace_store import AgentWorkspaceStore


@dataclass(frozen=True)
class ArtifactPolicy:
    """Attachment choices for this turn, including consent to send files."""

    default_payload_mode: str = "text_only"
    allow_images: bool = False
    allow_artifacts: bool = False
    require_artifact_consent: bool = True
    artifact_consent_granted: bool = False


def build_artifact_policy(settings: Any = None, *, artifact_consent_granted: bool = False) -> ArtifactPolicy:
    return ArtifactPolicy(
        default_payload_mode=str(getattr(settings, "context_payload_mode", "text_only") or "text_only"),
        allow_images=bool(getattr(settings, "allow_images", False)),
        allow_artifacts=bool(getattr(settings, "allow_artifacts", False)),
        require_artifact_consent=bool(getattr(settings, "require_artifact_consent", True)),
        artifact_consent_granted=artifact_consent_granted,
    )


@dataclass(frozen=True)
class AgentArtifactConsentState:
    """Metadata-only artifact policy state for a single agent turn."""

    mode: str
    allow_artifacts: bool
    require_artifact_consent: bool
    artifact_consent_granted: bool
    prompt_required: bool
    prompt_shown: bool
    artifact_ref_count: int
    workspace_artifact_ref_count: int
    context_artifact_ref_count: int
    included_artifact_ref_count: int
    blocked_artifact_ref_count: int
    artifact_policy: str
    preview_refs: tuple[Mapping[str, Any], ...] = ()
    native_image_history: bool = False  # with images that no message has brought

    def as_dict(self, *, include_preview_refs: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "mode": self.mode,
            "allow_artifacts": self.allow_artifacts,
            "require_artifact_consent": self.require_artifact_consent,
            "artifact_consent_granted": self.artifact_consent_granted,
            "prompt_required": self.prompt_required,
            "prompt_shown": self.prompt_shown,
            "workspace_artifact_ref_count": self.workspace_artifact_ref_count,
            "context_artifact_ref_count": self.context_artifact_ref_count,
            "artifact_ref_count": self.artifact_ref_count,
            "included_artifact_ref_count": self.included_artifact_ref_count,
            "blocked_artifact_ref_count": self.blocked_artifact_ref_count,
            "artifact_policy": self.artifact_policy,
            "native_image_history": self.native_image_history,
        }
        if include_preview_refs:
            payload["preview_refs"] = [dict(ref) for ref in self.preview_refs]
        return payload


def inspect_workspace_artifact_consent(
    store: AgentWorkspaceStore,
    *,
    settings: Any = None,
    context_payload: Mapping[str, Any] | None = None,
    artifact_ref_limit: int = 50,
    artifact_consent_granted: bool = False,
    prompt_shown: bool = False,
) -> AgentArtifactConsentState:
    """Inspect artifact refs that may be exposed to a turn.

    The helper only reads metadata refs and the native-history image marker.
    Artifact bodies and native history are not loaded here.
    """

    from ..conversations.native_history import history_needs_consent
    from ..conversations.store import ConversationStore

    native_images = history_needs_consent(ConversationStore(store).read())
    policy = build_artifact_policy(
        settings,
        artifact_consent_granted=artifact_consent_granted,
    )
    workspace_refs = tuple(
        store.load_artifact_refs(limit=max(1, int(artifact_ref_limit)))
    )
    context_refs = tuple(
        collect_context_artifact_refs(
            context_payload or {},
        )
    )
    refs = _dedupe_refs((*workspace_refs, *context_refs))
    artifacts_allowed = artifacts_allowed_by_policy(policy)
    history_image_access = bool(
        native_images and policy.allow_images
        and policy.default_payload_mode in {"text_with_images", "selected_full_context"}
        and getattr(settings, "attachment_retention_mode", "metadata_only") == "full_project_artifacts"
    )
    prompt_required = bool(
        ((refs and (policy.allow_artifacts or policy.allow_images)) or history_image_access)
        and policy.require_artifact_consent
        and not policy.artifact_consent_granted
    )
    images_allowed = bool(
        policy.allow_images
        and policy.default_payload_mode in {"text_with_images", "selected_full_context"}
        and (not policy.require_artifact_consent or policy.artifact_consent_granted)
    )
    included_count = sum(
        bool(artifacts_allowed or (images_allowed and ref.get("media_kind") == "image"))
        for ref in refs
    )
    blocked_count = len(refs) - included_count
    return AgentArtifactConsentState(
        mode=policy.default_payload_mode,
        allow_artifacts=bool(policy.allow_artifacts),
        require_artifact_consent=bool(policy.require_artifact_consent),
        artifact_consent_granted=bool(policy.artifact_consent_granted),
        prompt_required=prompt_required,
        prompt_shown=bool(prompt_shown),
        artifact_ref_count=len(refs),
        workspace_artifact_ref_count=len(workspace_refs),
        context_artifact_ref_count=len(context_refs),
        included_artifact_ref_count=included_count,
        blocked_artifact_ref_count=blocked_count,
        artifact_policy=artifact_policy_for_policy(policy, artifacts_allowed or bool(included_count)),
        preview_refs=refs[: min(5, len(refs))],
        native_image_history=native_images,
    )


def collect_context_artifact_refs(
    payload: Mapping[str, Any],
) -> tuple[Mapping[str, Any], ...]:
    """Collect every selected context ref; source history paging lives elsewhere."""
    refs: list[Mapping[str, Any]] = []

    def walk(value: Any) -> None:
        if isinstance(value, Mapping):
            for child_key, child_value in value.items():
                if _is_artifact_ref_key(str(child_key or "")):
                    refs.extend(_refs_from_value(child_value))
                walk(child_value)
        elif isinstance(value, (list, tuple)):
            for item in value:
                walk(item)

    walk(payload)
    return _dedupe_refs(tuple(refs))


def context_without_attachment_refs(value: Any) -> Any:
    """Deliver attachment references once, through the turn's attachment context.

    The snapshot and recent messages/actions may still contain the original
    candidates. They must not reintroduce a file omitted by the consent owner.
    """
    if isinstance(value, Mapping):
        return {
            key: context_without_attachment_refs(item)
            for key, item in value.items()
            if not ((_is_artifact_ref_key(str(key)) or str(key).lower() == "image_refs")
                    and isinstance(item, (Mapping, list, tuple)))
        }
    if isinstance(value, (list, tuple)):
        return [context_without_attachment_refs(item) for item in value]
    return value


def artifacts_allowed_by_policy(policy: ArtifactPolicy) -> bool:
    return policy.allow_artifacts and (not policy.require_artifact_consent or policy.artifact_consent_granted)


def _refs_from_value(value: Any) -> tuple[Mapping[str, Any], ...]:
    items = (value,) if isinstance(value, Mapping) else value
    if not isinstance(items, (list, tuple)):
        return ()
    return tuple(dict(item) for item in items if isinstance(item, Mapping))


def _dedupe_refs(refs: tuple[Mapping[str, Any], ...]) -> tuple[Mapping[str, Any], ...]:
    seen: set[str] = set()
    result: list[Mapping[str, Any]] = []
    for ref in refs:
        marker = _ref_marker(ref)
        if marker in seen:
            continue
        seen.add(marker)
        result.append(dict(ref))
    return tuple(result)


def _ref_marker(ref: Mapping[str, Any]) -> str:
    for key in ("id", "artifact_id", "uri", "path", "href"):
        value = str(ref.get(key) or "").strip()
        if value:
            return f"{key}:{value}"
    return repr(sorted((str(key), str(value)) for key, value in ref.items()))


def _is_artifact_ref_key(key: str) -> bool:
    lowered = key.lower()
    return lowered in {
        "artifact_ref",
        "artifact_refs",
        "artifacts",
        "attachments",
    }


def artifact_policy_for_policy(policy: ArtifactPolicy, artifacts_allowed: bool) -> str:
    if artifacts_allowed:
        return "included"
    if not policy.allow_artifacts:
        return "disabled_by_settings"
    if policy.require_artifact_consent and not policy.artifact_consent_granted:
        return "consent_required"
    return "blocked_by_context_policy"
