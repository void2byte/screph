from __future__ import annotations

FRAME_BOUND_DELETE_POLICY_ASK = "ask"
FRAME_BOUND_DELETE_POLICY_DELETE = "delete"
FRAME_BOUND_DELETE_POLICY_DETACH = "detach"
FRAME_BOUND_DELETE_POLICY_KEEP_INVALID = "keep_invalid"

FRAME_BOUND_DELETE_POLICIES = (
    FRAME_BOUND_DELETE_POLICY_ASK,
    FRAME_BOUND_DELETE_POLICY_DELETE,
    FRAME_BOUND_DELETE_POLICY_DETACH,
    FRAME_BOUND_DELETE_POLICY_KEEP_INVALID,
)


def normalize_frame_bound_delete_policy(value: object) -> str:
    normalized = str(value or "").strip().lower()
    if normalized in FRAME_BOUND_DELETE_POLICIES:
        return normalized
    return FRAME_BOUND_DELETE_POLICY_ASK
