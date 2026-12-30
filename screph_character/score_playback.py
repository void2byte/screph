"""Finite speech marks sampled on the existing demonstration frame clock."""
from dataclasses import dataclass

from PySide6.QtCore import QCoreApplication


@dataclass
class ScoreContext:
    token: int
    scene: str
    clock: object
    started: float
    rows: list


class ScorePlayback:
    """A marked step owns its quiet intervals as well as its gestures.

    Nothing here yields, blocks a source action, owns a timer or reads UI trees.
    A competing presentation wins; a missed beat expires at its authored end.
    """

    def __init__(self, director):
        self.director = director
        self.contexts = []
        self.records = []
        self._serial = 0
        self._active = None

    def has_scene(self, scene):
        return any(context.scene == scene for context in self.contexts)

    def owns(self, actor):
        return (self._active is not None and self._active[0] is actor
                and actor.editor_action.run_id == self._active[1])

    def begin(self, scene, cues, *, clock, started):
        if not cues:
            return None
        if len(self.contexts) >= 8:
            raise ValueError(QCoreApplication.translate(
                "CharacterMessages",
                "Слишком много вложенных шагов партитуры",
            ))
        self.release_actor("nested_scene")
        self._serial += 1
        rows = [dict(token=self._serial, scene=scene, at_seconds=cue.at_seconds,
                     action=cue.action, seconds=cue.seconds, status="pending") for cue in cues]
        self.contexts.append(ScoreContext(self._serial, scene, clock, started, rows))
        self.records.extend(rows)
        del self.records[:-256]
        return self._serial

    def _collect(self):
        if self._active is None:
            return
        actor, run, row = self._active
        if not self.director._live() or self.director.actor is not actor:
            row.update(status="interrupted", reason="owner_unavailable")
        elif actor.editor_action.run_id != run:
            row.update(status="interrupted", reason="other_pose_owner")
        elif actor.editor_action.busy:
            return
        else:
            receipt = actor.editor_action.records[-1]
            row.update(status="completed" if receipt["reason"] == "completed" else "interrupted",
                       reason=receipt["reason"], actual_seconds=receipt["actual_seconds"])
        self._active = None

    def advance(self):
        if getattr(getattr(self.director.execution, "clock", None), "paused", False):
            return
        self._collect()
        if not self.contexts:
            return
        attention = getattr(self.director, "cursor_attention", None)
        policy = getattr(attention, "policy", None)
        notice = getattr(policy, "active", None)
        input_active = notice is not None and notice.kind in policy.ACTIONS
        if input_active:
            self.release_actor("semantic_action")
        context = self.contexts[-1]
        elapsed = max(0., float(context.clock())-context.started)
        for row in context.rows:
            if row["status"] != "pending" or elapsed < row["at_seconds"]:
                continue
            remaining = row["at_seconds"]+row["seconds"]-elapsed
            if remaining < .25:
                row.update(status="skipped", reason="cue_deadline")
                continue
            director, actor = self.director, self.director.actor
            if (input_active or not director._live() or not actor.isVisible() or not actor.power.powered
                    or actor.power.busy or actor.busy or actor.editor_position_owned
                    or director.active is not None or self._active is not None):
                continue
            if actor.play_editor_action(row["action"], seconds=remaining,
                    reduced_motion=director.execution.parameters.get("reduced_motion", False)):
                row.update(status="running", started_seconds=elapsed,
                           lateness_seconds=max(0., elapsed-row["at_seconds"]),
                           played_seconds=remaining)
                self._active = actor, actor.editor_action.run_id, row

    def release_actor(self, reason):
        self._collect()
        if self._active is None:
            return
        actor, run, row = self._active
        if (self.director._live() and self.director.actor is actor
                and actor.editor_action.run_id == run and actor.editor_action.busy):
            row["actual_seconds"] = actor.editor_action._elapsed
            actor.cancel_editor_action()
        row.update(status="interrupted", reason=reason)
        self._active = None

    def end(self, token, reason="scene_ended"):
        context = next((context for context in self.contexts if context.token == token), None)
        if context is None:
            return
        if self._active is not None and self._active[2]["token"] == token:
            self.release_actor(reason)
        for row in context.rows:
            if row["status"] == "pending":
                row.update(status="skipped", reason=reason)
        self.contexts.remove(context)

    def close(self, reason="closed"):
        self.release_actor(reason)
        for context in tuple(self.contexts):
            self.end(context.token, reason)
