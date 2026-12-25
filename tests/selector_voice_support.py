"""Finite Selector test hosts using the production voice authority contracts."""
from types import SimpleNamespace

from screen_selector.selector.integrations.voice.target_authority import (
    VoiceAnnotationSessionKind, VoiceAnnotationTarget, VoiceDelivery, VoiceRequest,
)


def install_voice_project(window, *, project_id="project-A", generation=1):
    canvas = getattr(window, "canvas_controller", None)
    if canvas is None:
        canvas = window.canvas_controller = SimpleNamespace()
    canvas.data_manager = SimpleNamespace(
        current_project_id=project_id, require_project_mutation_allowed=lambda: None,
    )
    canvas._project_generation = generation
    for name in ("elements_map", "features_map", "feature_matches_map", "edges_map"):
        if not hasattr(canvas, name):
            setattr(canvas, name, {})
    return window


def add_voice_target(window, identifier, *, kind="element", description=None):
    canvas = window.canvas_controller
    identifier = str(identifier)
    description = f"desc {identifier}" if description is None else description
    target = SimpleNamespace(id=identifier, description_human=description,
                             description=description, image_series=[])
    if kind == "image_series_entry":
        entry = SimpleNamespace(annotation_target_id=identifier, annotation=description,
                                cv_run_id="")
        target.id = f"owner-{identifier}"
        target.image_series.append(entry)
        canvas.elements_map[target.id] = target
    else:
        name = {"element": "elements_map", "feature": "features_map",
                "feature_match": "feature_matches_map", "edge": "edges_map"}[kind]
        getattr(canvas, name)[identifier] = target
    return VoiceAnnotationTarget.capture(window, kind, identifier)


def annotation_delivery(window, identifier, text, *, kind="element"):
    target = VoiceAnnotationTarget.capture(window, kind, str(identifier))
    request = VoiceRequest.create(window, VoiceAnnotationSessionKind.ANNOTATION, target=target)
    return VoiceDelivery(request, text)
