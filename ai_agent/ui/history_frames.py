"""Local navigation from a history entry to an exact Capture placement."""

from ai_agent.chat.history_frame_link import frame_url

from PySide6.QtCore import QCoreApplication

from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.selector.application.authoring.frame_scope import parse_source_frame_ref


def _capture(runtime):
    router = getattr(runtime, "action_router", None)
    return getattr(getattr(router, "adapters", {}).get("capture"), "capture_widget", None)


def turn_frames(runtime, request):
    """Bind the pixels shown at dispatch, before the user or agent moves on."""
    capture = _capture(runtime)
    manager = getattr(getattr(getattr(capture, "controller", None), "model", None), "frame_manager", None)
    if manager is None or not manager.get_frame_count():
        return {}
    try:
        mapping = manager.timeline_mapping_service()
    except (LookupError, ValueError):
        return {}
    current = manager.get_current_frame_number()
    canvas = getattr(runtime.action_router.adapters.get("selector_commands"), "canvas", None)
    source = getattr(canvas, "image_source", None)
    refs = {"": getattr(source, "frame_ref", "")}
    frames = {}
    for image in request.transient_images:
        if image.source.get("kind") == "sequence_frame":
            placement = image.reference()["source"].get("timeline_placement")
            if placement and placement["timeline_id"] == mapping.timeline_id:
                frames[image.image_id] = placement
        elif image.source.get("kind") == "canvas":
            refs[image.image_id] = image.source.get("pixel_input", {}).get("frame_ref")
    for key, token in refs.items():
        ref = parse_source_frame_ref(token)
        if ref is None:
            continue
        try:
            placements = mapping.project_source_ref(ref)
        except (LookupError, ValueError):
            continue
        match = next((p for p in placements if p.timeline_frame_index == current), None)
        if match is None and len(placements) == 1:
            match = placements[0]
        if match is not None:
            frames[key] = match.to_dict()
    return frames


def placed_history_frame(runtime, receipt):
    ref = parse_source_frame_ref(receipt.get("frame_ref"))
    if ref is None:
        return None
    capture = _capture(runtime)
    if capture is not None:
        manager = capture.controller.model.frame_manager
        try:
            placements = manager.timeline_mapping_service().project_source_ref(ref)
        except (ValueError, LookupError):
            placements = ()
        for placement in placements:
            if receipt.get("clip_id") == placement.clip_id or (
                    not receipt.get("clip_id") and receipt.get("frame_index") == placement.timeline_frame_index):
                return placement.to_dict()
    return {"source_frame_ref": ref.to_dict()} if not receipt.get("clip_id") else None


def action_frame(runtime, action, frames):
    if action.kind == "capture.seek_frame":
        capture = _capture(runtime)
        preview = action.preview_payload
        service = getattr(capture, "temporal_source_service", None)
        if (service and type(preview.get("frame_index")) is int
                and preview.get("source") == service.revision_snapshot()):
            manager = capture.controller.model.frame_manager
            try:
                return manager.timeline_mapping_service().resolve_placement(preview["frame_index"]).to_dict()
            except (LookupError, ValueError):
                return None
    image_id = action.input_payload.get("image_id") or action.input_payload.get("seed_image_id")
    if image_id and action.kind.startswith(("canvas.", "cv.")):
        return frames.get(image_id)
    if action.kind.startswith("canvas."):
        return frames.get("")
    return None


def open_history_frame(runtime, frame):
    capture = _capture(runtime)
    if capture is None or not frame_url(frame):
        return QCoreApplication.translate("AgentHistoryFrame", "Таймлайн этого действия недоступен.")
    manager = capture.controller.model.frame_manager
    try:
        mapping = manager.timeline_mapping_service()
    except (LookupError, ValueError):
        return QCoreApplication.translate("AgentHistoryFrame", "Таймлайн этого действия недоступен.")
    if "timeline_id" in frame and mapping.timeline_id != frame["timeline_id"]:
        return QCoreApplication.translate("AgentHistoryFrame", "Сейчас открыт другой таймлайн. Откройте проект этого действия.")
    source = frame["source_frame_ref"]
    ref = SourceFrameRef(source["asset_id"], source["asset_revision_id"], source["source_frame_ordinal"])
    try:
        placements = mapping.project_source_ref(ref)
    except (LookupError, ValueError):
        return QCoreApplication.translate("AgentHistoryFrame", "Исходный кадр недоступен в текущем таймлайне.")
    if "timeline_id" in frame:
        placements = [p for p in placements if p.clip_id == frame["clip_id"]]
    if not placements:
        if "timeline_id" not in frame:
            return QCoreApplication.translate("AgentHistoryFrame", "В текущем таймлайне нет этого исходного кадра.")
        return QCoreApplication.translate("AgentHistoryFrame", "Кадр удалён из клипа или исходное изображение заменено.")
    if len(placements) != 1:
        return QCoreApplication.translate("AgentHistoryFrame", "Исходный кадр встречается в нескольких клипах. В записи не указан однозначный переход.")
    placement = placements[0]
    try:
        capture.controller.seek_frame(placement.timeline_frame_index,
                                     expected_source=capture.temporal_source_service.revision_snapshot())
    except (ValueError, RuntimeError) as error:
        if str(error) == "capture_timeline_busy":
            return QCoreApplication.translate("AgentHistoryFrame", "Таймлайн занят. Повторите переход после остановки записи, импорта или воспроизведения.")
        return QCoreApplication.translate("AgentHistoryFrame", "Не удалось перейти к кадру. Обновите состояние таймлайна.")
    return QCoreApplication.translate("AgentHistoryFrame", "На таймлайне выбран кадр {index}.").format(
        index=placement.timeline_frame_index + 1)
