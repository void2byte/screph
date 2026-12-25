"""Finite element accents over the existing record/replay owner and narration."""
from types import SimpleNamespace
from time import monotonic
from uuid import uuid4

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

from .demo_timing import emit_timing


def _record(execution, row):
    evidence = getattr(execution, "final_evidence", None)
    if evidence is None:
        evidence = execution.final_evidence = {}
    rows = evidence.setdefault("demo_visual_accents", [])
    rows.append(row)
    del rows[:-128]
    emit_timing(execution, "demo_visual_accent", **row)


def _geometry_key(target, host):
    if not isinstance(target, QWidget) or not isValid(target) or not isValid(host):
        return None
    geometry = []
    parent = target
    while parent is not None:
        geometry.append((id(parent), parent.geometry().getRect()))
        if parent is host:
            return (tuple(geometry), target.visibleRegion().boundingRect().getRect())
        parent = parent.parentWidget()
    return None


def _stable_visual_target(execution, cue, host):
    """Allow queued source/ancestor reflow to finish before taking a snapshot."""
    from .demo_script_runtime import _wait
    from .demo_visual_targets import resolve_visual_target
    last = None
    quiet_since = monotonic()

    def ready():
        nonlocal last, quiet_since
        key = _geometry_key(resolve_visual_target(execution, cue), host)
        if key is None:
            return True
        now = monotonic()
        if key != last:
            last, quiet_since = key, now
        return now-quiet_since >= .25

    yield _wait(execution, ready,
                QCoreApplication.translate("DemoVisualAccents", "Стабилизация элемента перед увеличением"), 5.)
    return resolve_visual_target(execution, cue)


def run_visual_cues(execution, scene, phase):
    """Enlarge the result of a completed action while existing speech continues.

    Source input waits for the finite return. User-authored gestures replace
    these defaults. There is no camera transform or navigation in this helper.
    """
    if phase != "after":
        raise ValueError("Element accents run only after the demonstrated action")
    from .demo_visual_cues import SCENE_VISUAL_CUES
    cues = [cue for cue in SCENE_VISUAL_CUES.get(getattr(execution, "scenario_id", ""), ())
            if cue.scene == scene and cue.phase == phase]
    if not cues:
        return
    from .demo_authoring import scene_edit
    edit = scene_edit(execution, scene)
    if edit is not None and edit.get("gestures"):
        for cue in cues:
            _record(execution, dict(scene=scene, phase=phase, target=cue.target,
                                    status="skipped", reason="authored_choreography"))
        return
    from .demo_choreography import widget_identity, widget_target
    from .demo_editor import editor_session
    from .demo_script_runtime import _wait
    from .demo_visual_targets import resolve_visual_target
    session = None
    owned_scene = None
    try:
        for cue in cues:
            target = resolve_visual_target(execution, cue)
            if target is None:
                _record(execution, dict(scene=scene, phase=phase, target=cue.target,
                                        status="skipped", reason="target_unavailable"))
                continue
            companion = getattr(execution, "demonstration_character", None)
            if companion is not None:
                companion._sync_host()
            session = editor_session(execution)
            if session.scene is None or session.scene.key != scene:
                owned_scene = SimpleNamespace(key=scene, values={"gestures": []})
                session.enter_scene(owned_scene)
            if not session._sync_host():
                _record(execution, dict(scene=scene, phase=phase, target=cue.target,
                                        status="skipped", reason="host_unavailable"))
                continue
            host = session.host
            if not isinstance(host, QWidget) or not isValid(host):
                raise RuntimeError("Окно увеличения элемента недоступно")
            if session.actor is not None and not session._character_ready():
                yield _wait(execution, session._character_ready,
                            QCoreApplication.translate("DemoVisualAccents", "Подготовка персонажа"), 15.)
            target = yield from _stable_visual_target(execution, cue, host)
            if target is None:
                _record(execution, dict(scene=scene, phase=phase, target=cue.target,
                                        status="skipped", reason="target_unavailable"))
                continue
            # Large panels would be cropped at the centre; accent a compact
            # widget only, preserving the requested scale when it fits.
            rect = target.visibleRegion().boundingRect()
            scale = min(cue.scale, host.width()*.8/max(1, rect.width()),
                        host.height()*.75/max(1, rect.height()))
            if scale < 1.15:
                _record(execution, dict(scene=scene, phase=phase, target=cue.target,
                                        status="skipped", reason="insufficient_zoom_space"))
                continue
            gesture = dict(id=uuid4().hex, kind="zoom", at_seconds=0., seconds=cue.seconds,
                           hold_seconds=cue.hold_seconds, scale=scale,
                           host=widget_identity(host), target=widget_target(host, target))
            try:
                emit_timing(execution, "demo_visual_accent_started", scene=scene, phase=phase,
                            target=cue.target, gesture_id=gesture["id"])
                session._start_replay(gesture)
                session._replay["source"] = "scene_visual_accent"
                session.timer.start()
                yield _wait(execution, lambda: not session.blocking(),
                            QCoreApplication.translate("DemoVisualAccents", "Увеличение элемента"),
                            session._replay["expected_seconds"]+15.)
            except Exception as error:
                _record(execution, dict(scene=scene, phase=phase, target=cue.target,
                                        status="failed", error=str(error)))
                raise
            receipt = next(row for row in reversed(execution.final_evidence["demo_gestures"])
                           if row["id"] == gesture["id"])
            _record(execution, dict(scene=scene, phase=phase, target=cue.target, scale=round(scale, 3),
                                    character=session.actor is not None,
                                    **{key: receipt[key] for key in ("status", "expected_seconds",
                                                                   "actual_seconds", "duration_matches")}))
    finally:
        if session is not None and owned_scene is not None:
            session.leave_scene(owned_scene)
