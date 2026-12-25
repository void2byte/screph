"""Capture task parsing and response construction."""

from __future__ import annotations
from .common import _safe_int

from ai_agent.contracts import ActionResult
from typing import Any
import re
from ai_agent.intents.common import (
    _extract_quoted_values,
)
from screph_process.messages import translate


def _looks_like_capture_open_automation_context_folder_task(text: str) -> bool:
    if not text:
        return False
    return (
        any(marker in text for marker in ("automation", "автомат"))
        and any(marker in text for marker in ("context", "контекст"))
        and any(marker in text for marker in ("папк", "folder", "открой", "open"))
    )


def _looks_like_capture_create_action_cv_request_task(text: str) -> bool:
    if not text:
        return False
    return ("action cv" in text or "action_cv" in text) and any(
        marker in text for marker in ("request", "запрос", "rerun", "consumer")
    )


def _looks_like_capture_clear_frames_task(text: str) -> bool:
    if not text:
        return False
    return ("очист" in text or "удали" in text or "clear" in text) and (
        "кадр" in text or "frames" in text or "таймлайн" in text
    )


def _looks_like_capture_export_frames_png_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text for marker in ("capture", "захват", "frame", "кадр", "frames")
    ) and any(
        marker in text
        for marker in (
            "png",
            "export png",
            "экспорт png",
            "export frames",
            "экспорт кадров",
        )
    )


def _looks_like_capture_open_source_manager_task(text: str) -> bool:
    if not text:
        return False
    return any(marker in text for marker in ("source", "источ")) and any(
        marker in text for marker in ("manager", "менедж")
    )


def _looks_like_capture_automation_context_task(text: str) -> bool:
    if not text:
        return False
    return any(marker in text for marker in ("automation", "автомат")) and any(
        marker in text for marker in ("context", "контекст", "объяс", "поясн")
    )


def _looks_like_capture_send_to_cv_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text for marker in ("capture", "захват", "frame", "кадр", "frames")
    ) and any(marker in text for marker in ("cv", "в cv", "to cv", "отправ", "передай"))


def _parse_capture_source_draft_payload(text: str) -> dict[str, object]:
    if not text:
        return {}
    payload: dict[str, object] = {}
    if any(
        marker in text for marker in ("stream", "rtsp", "m3u8", "http://", "https://")
    ):
        payload["source_type"] = "stream"
    elif any(
        marker in text
        for marker in (
            "image sequence",
            "image_sequence",
            "frames",
            "кадры",
            "sequence",
        )
    ):
        payload["source_type"] = "image_sequence"
    elif any(marker in text for marker in ("video", ".mp4", ".avi", ".mov", ".mkv")):
        payload["source_type"] = "video_file"
    elif any(marker in text for marker in ("media files", "media", "файлы")):
        payload["source_type"] = "media_files"
    elif "screen" in text or "экран" in text:
        payload["source_type"] = "screen"
    elif "camera" in text or "камера" in text:
        payload["source_type"] = "camera"
    url = _extract_first_url(text)
    if url:
        payload["stream_url"] = url
        payload.setdefault("source_type", "stream")
    quoted_values = _extract_quoted_values(text)
    if quoted_values and "stream_url" not in payload:
        payload["source_path"] = quoted_values[0]
    return payload


def _extract_first_url(text: str) -> str:
    if not text:
        return ""
    for prefix in ("https://", "http://", "rtsp://"):
        index = text.find(prefix)
        if index < 0:
            continue
        end = len(text)
        for separator in (" ", "\n", "\t", '"', "'"):
            separator_index = text.find(separator, index)
            if separator_index >= 0:
                end = min(end, separator_index)
        return text[index:end].strip()
    return ""


def _looks_like_capture_open_action_cv_exports_folder_task(text: str) -> bool:
    if not text:
        return False
    return (
        ("action cv" in text or "action_cv" in text)
        and any(marker in text for marker in ("export", "экспорт"))
        and any(marker in text for marker in ("папк", "folder", "открой", "open"))
    )


def _capture_timeline_mutation_from_context(
    text: str,
    context: object | None,
) -> tuple[str, dict[str, Any]] | None:
    if not any(
        marker in text for marker in ("selection", "выдел", "интервал", "диапазон")
    ):
        return None
    metadata = dict(getattr(context, "metadata", {}) or {})
    selection_id = str(metadata.get("selection_id") or "").strip()
    if not selection_id:
        return None
    payload: dict[str, Any] = {"selection_id": selection_id}
    if any(marker in text for marker in ("удал", "remove", "delete")):
        return "capture.remove_timeline_selection", payload
    if any(marker in text for marker in ("focus", "фокус", "актив")):
        return "capture.focus_timeline_selection", payload
    if any(marker in text for marker in ("edit", "измен", "редакт")):
        for key in ("start_frame", "end_frame", "label", "tags", "note"):
            if key in metadata:
                payload[key] = metadata[key]
        return "capture.edit_timeline_selection", payload
    return None


def _capture_state_answer(result: ActionResult) -> str:
    payload = result.preview_payload or result.output_payload
    state = payload.get("capture_state") if isinstance(payload, dict) else {}
    if not isinstance(state, dict):
        return result.message or "Capture state snapshot is unavailable."
    return (
        translate(
            "AgentMessages",
            "Текущее состояние capture:\n"
            "- source: {source_type}\n"
            "- frames: {frame_count}; current: {current_frame}\n"
            "- fps: {fps}; storage: {storage_mode}\n"
            "- recording: {recording_state}; playback: {playback_state}",
        ).format(
            source_type=state.get('source_type') or 'unknown',
            frame_count=int(state.get('frame_count') or 0),
            current_frame=int(state.get('current_frame') or 0),
            fps=int(state.get('fps') or 0),
            storage_mode=state.get('storage_mode') or 'unknown',
            recording_state=state.get('recording_state') or 'unknown',
            playback_state=state.get('playback_state') or 'unknown',
        )
    )


def _parse_capture_export_png_directory(text: str) -> str:
    if not text:
        return ""
    quoted_values = _extract_quoted_values(text)
    if quoted_values:
        return quoted_values[0]
    return ""


def _looks_like_capture_repair_source_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text for marker in ("capture", "захват", "source", "источ")
    ) and any(
        marker in text
        for marker in ("repair", "почин", "исправ", "restart", "перезапусти")
    )


def _parse_capture_fps_target(text: str) -> int | None:
    if "fps" not in text.lower():
        return None
    # Keep signs and fractional parts so invalid values cannot become a valid
    # integer suffix. Numbers elsewhere (camera IDs, durations) are unrelated.
    number = (
        r"(?<![\w.,+\-])[+\-]?[0-9]+(?:[.,][0-9]+)?(?=fps\b|[^\w.,]|[.,](?![0-9])|$)"
    )
    target = rf"(?P<target>{number})"
    transition = r"(?:to|на|до|->|→)"
    patterns = (
        rf"\bfps\s+(?:from|с)\s+{number}\s*{transition}\s*{target}(?:\s*fps\b)?",
        rf"{number}\s*fps\s*{transition}\s*{target}(?:\s*fps\b)?",
        rf"(?:from|с)\s+{number}\s*{transition}\s*{target}\s*fps\b",
        rf"\bfps\s*{number}\s*(?:->|→)\s*{target}(?:\s*fps\b)?",
    )
    candidates: list[str] = []
    remaining = text
    for pattern in patterns:

        def consume(match: re.Match[str]) -> str:
            candidates.append(match.group("target"))
            return " " * len(match.group(0))

        remaining = re.sub(pattern, consume, remaining, flags=re.IGNORECASE)

    # A range or list is not an instruction to pick one of its endpoints.
    alternatives = rf"{number}\s*(?:or|или|/|[-–—])\s*{number}"
    if re.search(
        rf"\bfps\s*{alternatives}|{alternatives}\s*fps\b", remaining, re.IGNORECASE
    ):
        return None
    for pattern in (
        rf"\bfps\s*(?:(?:to|на|до)\s+|[:=]\s*)?{target}",
        rf"{target}\s*fps\b",
    ):
        candidates.extend(
            match.group("target")
            for match in re.finditer(pattern, remaining, re.IGNORECASE)
        )
    if not candidates or any(
        not re.fullmatch(r"[0-9]+", value) for value in candidates
    ):
        return None
    normalized = {value.lstrip("0") or "0" for value in candidates}
    if len(normalized) != 1:
        return None
    value = normalized.pop()
    if len(value) > 2:
        return None
    target_fps = int(value)
    return target_fps if 1 <= target_fps <= 60 else None


def _looks_like_capture_open_action_cv_llm_settings_task(text: str) -> bool:
    if not text:
        return False
    return (
        ("action cv" in text or "action_cv" in text)
        and ("llm" in text)
        and any(marker in text for marker in ("settings", "настрой"))
    )


def _looks_like_capture_open_action_cv_llm_diagnostics_folder_task(text: str) -> bool:
    if not text:
        return False
    return (
        ("action cv" in text or "action_cv" in text)
        and ("llm" in text)
        and any(marker in text for marker in ("diagnostic", "диагност"))
        and any(marker in text for marker in ("папк", "folder", "открой", "open"))
    )


def _looks_like_capture_source_error_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text for marker in ("capture", "захват", "source", "источ")
    ) and any(
        marker in text
        for marker in ("ошиб", "error", "problem", "проблем", "не работает")
    )


def _parse_capture_settings_page(text: str) -> str:
    if not text:
        return ""
    if "export" in text or "экспорт" in text:
        return "export"
    if "source" in text or "источ" in text:
        return "source"
    return ""


def _parse_capture_selection_target(text: str) -> dict[str, object] | None:
    selection_markers = ("выдел", "selection", "интервал", "диапазон")
    if not any(marker in text for marker in selection_markers):
        return None
    numbers = []
    current = ""
    for char in text:
        if char.isdigit():
            current += char
        else:
            if current:
                numbers.append(_safe_int(current, default=-1))
                current = ""
    if current:
        numbers.append(_safe_int(current, default=-1))
    if len(numbers) < 2:
        return None
    start_frame, end_frame = numbers[0], numbers[1]
    if start_frame < 0 or end_frame < start_frame:
        return None
    return {"start_frame": start_frame, "end_frame": end_frame}


def _looks_like_capture_action_cv_review_task(text: str) -> bool:
    if not text:
        return False
    return ("action cv" in text or "action_cv" in text) and any(
        marker in text for marker in ("review", "ревью")
    )


def _looks_like_capture_action_cv_artifacts_task(text: str) -> bool:
    if not text:
        return False
    return ("action cv" in text or "action_cv" in text) and any(
        marker in text for marker in ("artifact", "артеф", "объяс", "поясн")
    )


def _looks_like_capture_frame_statistics_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text for marker in ("capture", "захват", "frame", "кадр", "fps")
    ) and any(marker in text for marker in ("стат", "statistics", "memory", "памят"))


def _looks_like_capture_select_source_draft_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text for marker in ("capture", "захват", "source", "источ")
    ) and any(
        marker in text
        for marker in ("draft", "чернов", "select", "выбери", "смени", "update")
    )


def _looks_like_capture_open_action_cv_review_task(text: str) -> bool:
    if not text:
        return False
    return (
        ("action cv" in text or "action_cv" in text)
        and any(marker in text for marker in ("review", "ревью"))
        and any(marker in text for marker in ("открой", "open", "покажи"))
    )


def _looks_like_capture_open_action_cv_llm_responses_folder_task(text: str) -> bool:
    if not text:
        return False
    return (
        ("action cv" in text or "action_cv" in text)
        and ("llm" in text)
        and any(marker in text for marker in ("response", "ответ"))
        and any(marker in text for marker in ("папк", "folder", "открой", "open"))
    )


def _looks_like_capture_open_settings_task(text: str) -> bool:
    if not text:
        return False
    return any(marker in text for marker in ("capture", "захват")) and any(
        marker in text for marker in ("настрой", "settings")
    )


def _looks_like_capture_open_action_cv_artifacts_folder_task(text: str) -> bool:
    if not text:
        return False
    return (
        ("action cv" in text or "action_cv" in text)
        and any(marker in text for marker in ("artifact", "артеф"))
        and any(marker in text for marker in ("папк", "folder", "открой", "open"))
    )


def _looks_like_capture_selection_explain_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text for marker in ("selection", "выделен", "интервал", "диапазон")
    ) and any(
        marker in text for marker in ("объяс", "поясн", "сумм", "какие", "покажи")
    )


def _looks_like_capture_import_action_cv_graph_task(text: str) -> bool:
    if not text:
        return False
    return (
        ("action cv" in text or "action_cv" in text)
        and any(marker in text for marker in ("import", "импорт"))
        and any(marker in text for marker in ("graph", "граф", "project"))
    )


def _looks_like_capture_state_explain_task(text: str) -> bool:
    if not text:
        return False
    return ("capture" in text or "захват" in text or "таймлайн" in text) and any(
        marker in text
        for marker in ("объяс", "поясн", "состоя", "статус", "что сейчас", "summary")
    )


def _looks_like_capture_open_action_cv_llm_requests_folder_task(text: str) -> bool:
    if not text:
        return False
    return (
        ("action cv" in text or "action_cv" in text)
        and ("llm" in text)
        and any(marker in text for marker in ("request", "запрос"))
        and any(marker in text for marker in ("папк", "folder", "открой", "open"))
    )


def _looks_like_capture_open_export_folder_task(text: str) -> bool:
    if not text:
        return False
    return any(marker in text for marker in ("экспорт", "export")) and any(
        marker in text for marker in ("папк", "folder", "директор")
    )


def _looks_like_capture_prepare_automation_replay_task(text: str) -> bool:
    if not text:
        return False
    return (
        any(marker in text for marker in ("capture", "захват", "recording", "запис"))
        and any(marker in text for marker in ("automation", "автомат"))
        and any(marker in text for marker in ("replay", "повтор", "воспроизвед"))
        and any(
            marker in text for marker in ("подготов", "prepare", "передай", "handoff")
        )
    )


def _looks_like_capture_export_options_task(text: str) -> bool:
    if not text:
        return False
    return any(marker in text for marker in ("экспорт", "export")) and any(
        marker in text for marker in ("объяс", "поясн", "option", "настрой", "парамет")
    )


def _looks_like_capture_action_cv_llm_task(text: str) -> bool:
    if not text:
        return False
    return (
        ("action cv" in text or "action_cv" in text)
        and ("llm" in text)
        and any(
            marker in text
            for marker in (
                "artifact",
                "артеф",
                "объяс",
                "поясн",
                "request",
                "response",
                "diagnostic",
            )
        )
    )


def _looks_like_capture_export_repro_bundle_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text for marker in ("repro", "bundle", "бандл", "репро")
    ) and any(marker in text for marker in ("export", "экспорт", "подготов", "собер"))


def _looks_like_capture_open_preview_task(text: str) -> bool:
    if not text:
        return False
    return any(marker in text for marker in ("preview", "превью")) and any(
        marker in text for marker in ("открой", "open", "покажи")
    )
