"""Exercise Capture's published preview/apply contract in owner route tests."""
from dataclasses import replace

from ai_agent.contracts import ActionRiskLevel, ActionStatus


def apply_previewed_capture(runtime, request):
    spec = runtime.action_router.registry.get(request.kind)
    if spec.risk_level is ActionRiskLevel.READ_ONLY:
        return runtime.apply_action(request)
    preview = runtime.preview_action(request)
    if preview.status is not ActionStatus.PREVIEW:
        return preview
    return runtime.apply_action(replace(request, preview_token=preview.preview_token))
