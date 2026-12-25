"""Explicit preview owner for finite platform adapters, without transport authority."""

from collections import OrderedDict
from dataclasses import replace
from hashlib import sha256
import json
import logging
from pathlib import Path
from PySide6.QtCore import QCoreApplication

from ai_agent.contracts import ActionResult, ActionRiskLevel, ActionStatus
from .action_previews import ActionPreviews

logger = logging.getLogger(__name__)


def file_scope(value, *, content: bool = True):
    """Detached identity/revision; file bytes and secrets never enter a proposal."""
    if not value:
        return None
    path = Path(value).expanduser().resolve()
    if not path.exists():
        return {"path": str(path), "exists": False}
    info = path.stat()
    result = {"path": str(path), "exists": True, "size": info.st_size,
              "mtime_ns": info.st_mtime_ns, "inode": info.st_ino, "directory": path.is_dir()}
    if content and path.is_file():
        digest = sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        result["sha256"] = digest.hexdigest()
    return result


def scope_digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                             allow_nan=False, separators=(",", ":")).encode("utf-8")).hexdigest()


class PlatformActionPreviewOwner:
    """The concrete owner supplies a pure ``_preview_scope(request, spec)``.

    Subclasses initialize this owner with ``_init_action_previews`` and implement
    ``_preview_action``/``_apply_action``. Scope is captured independently of
    native preview, so apply never repeats preview I/O or a network preflight.
    The scope hook returns detached JSON data, including that owner's target
    identity and current revisions. This class does not invent a domain scope.
    """

    def _init_action_previews(self):
        self._action_previews = ActionPreviews()
        self._action_scopes = OrderedDict()

    def _preview_scope(self, request, spec):
        raise NotImplementedError("The platform owner must define its immutable action scope.")

    def preview(self, request, spec):
        try:
            revision = (scope_digest(self._preview_scope(request, spec))
                        if spec.risk_level != ActionRiskLevel.READ_ONLY else None)
            result = self._preview_action(request, spec)
            if result.status != ActionStatus.PREVIEW or spec.risk_level == ActionRiskLevel.READ_ONLY:
                return result
            if revision != scope_digest(self._preview_scope(request, spec)):
                return self._preview_error(spec, "agent.platform_preview_stale")
            token = self._action_previews.prepare(request)
            self._action_scopes[token] = revision
            while len(self._action_scopes) > 64:
                expired, _ = self._action_scopes.popitem(last=False)
                self.discard_preview_token(expired)
            return replace(result, preview_token=token)
        except Exception as exc:
            logger.warning("agent.platform_preview_failed kind=%s", spec.kind, exc_info=True)
            return self._preview_refused(spec, exc)

    def apply(self, request, spec):
        try:
            if spec.risk_level != ActionRiskLevel.READ_ONLY:
                expected = self._action_scopes.pop(request.preview_token, None)
                try:
                    self._action_previews.consume(request)
                finally:
                    self.discard_preview_token(request.preview_token)
                if expected is None or expected != scope_digest(self._preview_scope(request, spec)):
                    return self._preview_error(spec, "agent.platform_preview_stale")
        except Exception:
            return self._preview_error(spec, "agent.platform_preview_missing_or_changed")
        try:
            return self._apply_action(request, spec)
        except Exception:
            # The one-use token is already consumed. An owner can fail after
            # performing its effect; reporting a stale preview invites a retry.
            logger.exception("agent.platform_execution_outcome_unknown kind=%s", spec.kind)
            return ActionResult.failed(kind=spec.kind, competence=spec.competence,
                code="agent.platform_execution_outcome_unknown",
                message=QCoreApplication.translate("PlatformActionPreviewOwner",
                    "The owner raised during execution. An effect may have occurred; inspect the current state before taking further action."))

    def discard_preview_token(self, token):
        self._action_scopes.pop(token, None)
        self._action_previews.discard(token)

    def _preview_refused(self, spec, _error):
        """An owner overrides this when its own refusal says more than "prepare it again"."""
        return self._preview_error(spec, "agent.platform_preview_failed")

    @staticmethod
    def _preview_error(spec, code):
        return ActionResult.blocked(kind=spec.kind, competence=spec.competence, code=code,
            message=QCoreApplication.translate("PlatformActionPreviewOwner",
                "The owner action is unavailable or its preview changed. Prepare it again."))
