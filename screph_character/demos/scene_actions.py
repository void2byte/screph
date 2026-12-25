"""Optional authored accents; source actions and exact input always take priority."""
from ..action_catalog import ACTION_BY_NAME
from shiboken6 import isValid


class SceneActions:
    MAX_ROWS = 128

    def __init__(self, companion):
        self.companion = companion
        self.scene = ""
        self.pending = None
        self.active = None
        self.records = []
        self._seen = set()

    def owns(self, actor):
        return (self.active is not None and self.active[0] is actor and isValid(actor)
                and isValid(actor.editor_action) and actor.editor_action.run_id == self.active[1])

    def enter(self, scene):
        if scene != self.scene:
            self.cancel("scene_changed")
            self.scene = scene
            self._seen.clear()

    def queue(self, scene, phase, name, *, seconds=None, source="scene", expires=None,
              audio_position_s=None, speech_kind=None):
        self.enter(scene)
        occupied = self.pending[0] if self.pending is not None else self.active[2] if self.active is not None else None
        if source == "speech" and occupied is not None and occupied.get("source") != "speech":
            return False
        key = phase, name
        if key in self._seen:
            return False
        self._seen.add(key)
        self.cancel("replaced")
        row = dict(scene=scene, boundary=phase, action=name, status="queued",
                   expected_seconds=ACTION_BY_NAME[name].seconds if seconds is None else seconds,
                   actual_seconds=0., source=source, expires=expires,
                   audio_position_s=audio_position_s, speech_kind=speech_kind)
        self.records.append(row)
        del self.records[:-self.MAX_ROWS]
        self.pending = row, self.companion._elapsed
        return True

    def advance(self):
        companion, actor = self.companion, self.companion.director.actor
        if self.active is not None:
            owner, token, row = self.active
            if not isValid(owner) or not isValid(owner.editor_action):
                row.update(status="interrupted", reason="owner_unavailable")
                self.active = None
            elif owner.editor_action.run_id != token:
                row.update(status="interrupted", reason="other_pose_owner")
                self.active = None
            elif not owner.editor_action.busy:
                receipt = owner.editor_action.records[-1]
                row.update(actual_seconds=receipt["actual_seconds"], reason=receipt["reason"],
                           duration_matches=receipt["duration_matches"],
                           status="completed" if receipt["reason"] == "completed" else "interrupted")
                self.active = None
        if self.pending is None:
            return
        row, queued = self.pending
        if row["expires"] is not None and companion._elapsed >= row["expires"]-.6:
            row.update(status="skipped", reason="audio_finished")
            self.pending = None
            return
        if companion._elapsed-queued > 3.:
            row.update(status="skipped", reason="source_action_has_priority")
            self.pending = None
            return
        if companion._scope is not None:
            if row["boundary"] != "wait" and row["source"] != "speech":
                return
            # A computation scope may outlive its input. Waiting gestures can
            # use that idle interval; current input still owns the performer.
            attention = companion.director.cursor_attention.policy
            notice = attention.active
            if notice is not None and notice.kind in attention.ACTIONS:
                return
        if row["source"] == "speech":
            attention = companion.director.cursor_attention.policy
            if attention.active is not None and attention.active.kind in attention.ACTIONS:
                return
        if (actor is None or not isValid(actor) or not actor.power.powered or actor.power.busy or actor.busy
                or actor.editor_position_owned
                or companion.director.active is not None):
            return
        if row["expires"] is not None:
            row["expected_seconds"] = min(row["expected_seconds"], row["expires"]-companion._elapsed)
        if actor.play_editor_action(row["action"], seconds=row["expected_seconds"],
                                    reduced_motion=companion.execution.parameters.get("reduced_motion", False)):
            row["status"] = "running"
            self.active = actor, actor.editor_action.run_id, row
            self.pending = None
            if row["source"] == "speech":
                from application_test_lab.demo_timing import emit_timing
                emit_timing(companion.execution, "character_speech_started", action=row["action"],
                            kind=row["speech_kind"], position_s=round(companion.speech_actions.position_s, 3),
                            scene=row["scene"], expected_seconds=row["expected_seconds"])

    def cancel_speech(self, reason):
        if self.pending is not None and self.pending[0].get("source") == "speech":
            self.pending[0].update(status="skipped", reason=reason)
            self.pending = None
        if self.active is not None and self.active[2].get("source") == "speech":
            self.cancel(reason)

    def cancel(self, reason):
        if self.pending is not None:
            self.pending[0].update(status="skipped", reason=reason)
            self.pending = None
        if self.active is not None:
            actor, token, row = self.active
            if not isValid(actor) or not isValid(actor.editor_action):
                row.update(status="interrupted", reason="owner_unavailable")
            elif actor.editor_action.run_id == token and actor.editor_action.busy:
                actual = actor.editor_action._elapsed
                actor.cancel_editor_action()
                row.update(status="interrupted", reason=reason, actual_seconds=actual)
            elif actor.editor_action.run_id == token:
                receipt = actor.editor_action.records[-1]
                row.update(status="completed" if receipt["reason"] == "completed" else "interrupted",
                           reason=receipt["reason"], actual_seconds=receipt["actual_seconds"],
                           duration_matches=receipt["duration_matches"])
            else:
                row.update(status="interrupted", reason="other_pose_owner")
            self.active = None
