"""Resolve the skill project scope from the captured host context."""


def skill_project_path(request, context):
    # The host-captured context is authoritative for local filesystem scope.
    if context is not None:
        return str(getattr(context, "project_path", "") or "")
    return str(request.context_snapshot.get("payload", {}).get("project_path") or "")
