"""Explicit owner preview/apply sequence for platform action integration tests."""
from dataclasses import replace

from ai_agent.contracts import ActionStatus


def apply_previewed(owner, request, spec=None):
    if spec is None:
        preview = owner.preview_action(request)
        if preview.status is not ActionStatus.PREVIEW:
            return preview
        return owner.apply_action(replace(request, preview_token=preview.preview_token))
    preview = owner.preview(request, spec)
    if preview.status is not ActionStatus.PREVIEW:
        return preview
    return owner.apply(replace(request, preview_token=preview.preview_token), spec)
