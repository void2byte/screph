"""Resolve a temporary editor owner without coupling it to a trial runtime."""


def active_authoring_scope(panel):
    trials = getattr(panel, "frame_trials", None)
    scope = getattr(trials, "editor_scope", None)
    if scope is not None and scope.active:
        return scope
    from ..variant_lab.editor_scope import active_scope
    return active_scope(panel)


def active_trial_scope(panel):
    scope = getattr(getattr(panel, "frame_trials", None), "editor_scope", None)
    return scope if scope is not None and scope.active else None
