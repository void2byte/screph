"""Session-only trial drafts keyed to an exact Selector subject, never new ROIs."""
class FrameTrialDrafts:
    def __init__(self, owner):
        self.owner = owner
        self.active_target = None
        self._project = None
        self._drafts = {}
        self._current_target = None
        self.context_revision = 0

    def target(self):
        panel = self.owner.panel
        canvas = panel.mw.canvas_controller
        project = (getattr(canvas, "_project_generation", None),
                   getattr(getattr(panel.mw, "data_manager", None), "current_project_id", None))
        if project != self._project:
            self._drafts.clear()
            self._project = project
        subject = getattr(canvas, "selection_subject", None)
        identity = str(getattr(subject, "id", "") or "")
        manager = getattr(panel.mw, "selection_manager", None)
        getter = getattr(manager, "get_element_by_id", None)
        element = getter(identity) if identity and callable(getter) else None
        # UUID prevents a recreated element with a recycled display ID inheriting a trial.
        target = (*project, str(getattr(subject, "kind", "")), identity,
                  str(getattr(element, "uuid_val", "") or ""))
        if target != self._current_target:
            self._current_target = target
            self.context_revision += 1
        return target

    def begin(self):
        self.active_target = self.target()
        return self._drafts.get(self.active_target)

    def is_current(self):
        return self.active_target == self.target()

    def remember(self):
        owner, target = self.owner, self.active_target
        self.target()  # Drop old project drafts before considering this snapshot.
        if target is None or target[:2] != self._project or not owner.editable:
            return
        session = owner.pin_session
        self._drafts[target] = {
            "editor": owner.editor_scope.capture_trial(),
            "default_rect": session.default_rect,
            "rects": dict(session.rects), "frame_rects": dict(session.frame_rects),
            "automatic": session.automatic, "auto_scope": session.auto_scope,
            "comparison": owner.comparison.enabled,
        }

    def restore(self, state):
        owner, session = self.owner, self.owner.pin_session
        owner.editor_scope.restore_trial(state["editor"])
        session.default_rect = tuple(state["default_rect"])
        session.rects = dict(state["rects"])
        session.frame_rects = dict(state["frame_rects"])
        session.automatic = state["automatic"]
        session.auto_scope = state["auto_scope"]
        owner._draft_generation += 1

    def clear(self):
        self._drafts.clear()
        self.active_target = None
        self._current_target = None
        self.context_revision += 1
