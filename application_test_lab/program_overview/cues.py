"""Narration-time attention script for the first, general demonstration."""

from PySide6.QtCore import QCoreApplication

from ..demo_script_runtime import active_hold
from ..demo_timing import emit_timing


# Positions are proportions of the current clip, not wall-clock sleeps. This
# keeps the tour usable with another language, edited speech and user pauses.
# Lighting has its own illustrated, interactive script in LightingWalkthrough.
CUES = {
    "workspace": ((0, "image"), (.12, "search_region"), (.24, "sample_region"),
                  (.38, "saved_assets")),
    "capture": ((0, "capture_source"), (.31, "capture_timeline"),
                (.51, "capture_scope"), (.72, "processing_scope")),
    "canvas": ((0, "search_region"), (.18, "sample_region"),
               (.35, "creation_intent"), (.56, "creation_shape")),
    "relations": ((0, "object_tree"), (.13, "object_graph"),
                  (.35, "relation_tool"), (.57, "object_tree"), (.76, "selection_tool")),
    "processing": ((0, "processing_scope"), (.19, "processing_mode"),
                   (.35, "explicit_run"), (.56, "processing_preview"), (.76, "saved_assets")),
    "features": ((0, "feature_assets"), (.29, "feature_preview"),
                 (.49, "feature_owner"), (.70, "feature_source")),
    "inspector": ((0, "inspector_source"), (.26, "histogram"), (.70, "inspector_tabs")),
    "sequences": ((0, "sequence_timeline"), (.24, "capture_source"),
                  (.43, "capture_timeline"), (.61, "sequence_scope"), (.79, "sequence_methods")),
    "datasets": ((0, "new_dataset"), (.17, "dataset_selector"), (.32, "dataset_import"),
                 (.45, "dataset_classes"), (.62, "dataset_samples")),
    "training": ((0, "dataset_selector"), (.24, "training_model"),
                 (.38, "training_parameters"), (.49, "training_device"), (.65, "training_results")),
    "agent": ((0, "agent_model"), (.17, "agent_context"), (.32, "agent_image"),
              (.61, "agent_task")),
    "code": ((0, "code_file"), (.16, "code_editor"), (.37, "code_project"), (.61, "code_task")),
    "runtime": ((0, "runtime_target"), (.17, "runtime_source"),
                (.32, "runtime_status"), (.66, "runtime_viewport")),
    "voice": ((0, "voice_annotation"), (.24, "voice_task"),
              (.53, "voice_annotation"), (.69, "voice_task")),
    "help": ((0, "help_topics"), (.23, "help_article"), (.43, "help_demonstrations")),
    "conclusion": ((0, "search_region"), (.25, "sample_region"),
                   (.40, "processing_mode"), (.73, "saved_assets")),
}


def wait_for_cue(ex, fraction):
    """Keep the preceding highlight until the next spoken part starts.

    QMediaPlayer position stops on pause and includes delayed audio startup.
    Silent/reordered scripts use the shared presentation dwell instead. These
    are editorial cue positions, not a claim of word-level speech alignment.
    """
    voice = getattr(ex, "demo_narration", None)
    if voice is None or not voice.busy:
        if fraction:
            yield from active_hold(ex, ex.presentation.timing.feedback)
        return
    if not fraction:
        return

    def ready():
        if voice.error:
            raise RuntimeError(voice.error)
        player = voice.audio.player
        # Begin travel a little before the phrase, using the selected pace.
        lead_ms = ex.presentation.timing.pointer_move * 1000
        return not voice.busy or (player.duration() > 0 and
                                 player.position() >= max(0, player.duration() * fraction - lead_ms))

    yield ex.wait(ready, QCoreApplication.translate(
        "ApplicationTestLabCatalog", "Ожидание фрагмента озвучки обзора"), 240)


def present_cues(navigation, surface):
    evidence = []
    if surface == "capture":
        try:
            return (yield from _present_cues(navigation, surface, evidence))
        finally:
            navigation.restore_capture_source()
    return (yield from _present_cues(navigation, surface, evidence))


def _present_cues(navigation, surface, evidence):
    from .targets import resolve_target

    ex = navigation.ex
    for index, (fraction, key) in enumerate(CUES[surface]):
        yield from wait_for_cue(ex, fraction)
        if key == "agent_context":
            from .agent_context import present_agent_context
            evidence.extend((yield from present_agent_context(navigation)))
            continue
        if key == "agent_image":
            evidence.extend((yield from navigation._present_agent()))
            continue
        target = yield from resolve_target(navigation, key)
        if target is None:
            raise RuntimeError(QCoreApplication.translate(
                "ApplicationTestLabCatalog", "Элемент обзора недоступен: {target}").format(target=key))
        # Disabled controls still explain where a feature lives. Never replace
        # them with an enabled ancestor: that highlights the wrong component.
        yield from ex.presentation.point(target, allow_disabled=True)
        row = {"target": key, "object_name": target.objectName(), "cue_fraction": fraction,
               "action": "point", "enabled": target.isEnabled()}
        voice = getattr(ex, "demo_narration", None)
        if voice is not None:
            row["audio_position_ms"] = voice.audio.player.position()
            row["audio_duration_ms"] = voice.audio.player.duration()
        if ex.parameters.get("screenshots", False):
            row["screenshot"] = ex.screenshot(f"focus-{surface}-{index + 1:02d}-{key}")
        evidence.append(row)
        emit_timing(ex, "overview_focus", surface=surface, **row)
    yield from active_hold(ex, ex.presentation.timing.region_dwell)
    return evidence
