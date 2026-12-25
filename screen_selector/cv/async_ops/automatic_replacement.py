"""Admission rule for replacing obsolete automatic saved processing."""

from .processing import CVApplyRequest


def replaces_automatic_commit(incoming: CVApplyRequest, existing: CVApplyRequest) -> bool:
    return bool(
        incoming.owner_id == existing.owner_id
        and incoming.automatic and existing.automatic
        and not incoming.live_preview and not existing.live_preview
        and incoming.automatic_revision >= 0
        and existing.automatic_revision >= 0
        and incoming.automatic_revision > existing.automatic_revision
    )
