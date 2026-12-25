"""Resolve once at each transport boundary and enforce prepared connection identity."""

from .errors import LLMError


def resolve_request_profile(profile_service, request):
    profile, model = profile_service.resolve_profile_and_model(
        profile_id=request.profile_id,
        feature=request.feature,
        model_id=request.model_id,
    )
    if request.expected_profile is not None and profile != request.expected_profile:
        raise LLMError(
            "The prepared model connection changed before dispatch",
            code="profile_changed",
        )
    return profile, model
