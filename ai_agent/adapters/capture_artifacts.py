"""Filesystem inspection and safe local repro-bundle publication for Capture."""

from __future__ import annotations

import json
import logging
import os
import shutil
import stat
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping

from screen_selector.cv.action_consumer import ActionCvArtifactLayout, build_action_cv_status
from screph_process.messages import translate

logger = logging.getLogger(__name__)


_REPRO_ARTIFACT_SPECS = (
    ("manifest", "manifest.json", "file"),
    ("action_events", "action_events.jsonl", "file"),
    ("action_frame_index", "action_frame_index.jsonl", "file"),
    ("automation_context", "automation_context", "dir"),
    ("action_cv", "action_cv", "dir"),
)
_REPRO_ARTIFACT_SPEC_BY_KEY = {
    key: (relative_path, artifact_type)
    for key, relative_path, artifact_type in _REPRO_ARTIFACT_SPECS
}


def choose_existing_recording_dir(candidates: Iterable[str | Path]) -> Path | None:
    """Prefer an existing session directory, retaining the first path as missing-session diagnostic context."""
    fallback: Path | None = None
    for candidate in candidates:
        text = str(candidate or "").strip()
        if not text:
            continue
        path = Path(text).expanduser()
        fallback = fallback or path
        try:
            if path.is_dir():
                return path
        except OSError:
            logger.exception("agent.capture.recording_dir_check_failed path=%s", path)
    return fallback


def repro_bundle_payload(
    recording_dir: Path | None,
    capture_state: Mapping[str, Any],
) -> dict[str, Any]:
    if recording_dir is None:
        return _unavailable(
            "agent.capture.repro_bundle_recording_dir_missing",
            translate(
                "AgentMessages",
                "У capture нет текущей recording session для подготовки repro bundle.",
            ),
        )
    recording_path = Path(recording_dir)
    try:
        recording_exists = recording_path.is_dir()
    except OSError:
        recording_exists = False
    if not recording_exists:
        return _unavailable(
            "agent.capture.repro_bundle_recording_dir_missing",
            translate(
                "AgentMessages",
                "Recording dir для repro bundle не найден: {recording_path}",
            ).format(recording_path=recording_path),
            recording_dir=str(recording_path),
        )
    artifacts = _available_repro_artifacts(recording_path)
    if not artifacts:
        return _unavailable(
            "agent.capture.repro_bundle_artifacts_missing",
            translate(
                "AgentMessages",
                "В текущей recording session нет manifest/action "
                "files/automation_context/action_cv для подготовки repro bundle.",
            ),
            recording_dir=str(recording_path),
        )
    return {
        "available": True,
        "recording_dir": str(recording_path),
        "artifacts": artifacts,
        "artifact_count": len(artifacts),
        "action_cv_present": any(item["key"] == "action_cv" for item in artifacts),
        "automation_context_present": any(
            item["key"] == "automation_context" for item in artifacts
        ),
        "message": (
            translate(
                "AgentMessages",
                "Будет подготовлен локальный repro bundle из {recording_path} ({count} "
                "artifacts).",
            ).format(recording_path=recording_path, count=len(artifacts))
        ),
        "source_type": str(capture_state.get("source_type") or ""),
    }


def automation_context_payload(recording_dir: Path | None) -> dict[str, Any]:
    if recording_dir is None:
        return _unavailable(
            "agent.capture.automation_context_recording_dir_missing",
            translate("AgentMessages", "У capture нет recording session для automation_context."),
        )
    root = Path(recording_dir) / "automation_context"
    manifest_path = root / "manifest.json"
    diagnostics_path = root / "diagnostics.json"
    if not root.is_dir() or not manifest_path.is_file():
        return _unavailable(
            "agent.capture.automation_context_missing",
            translate("AgentMessages", "Automation context не найден в {root}.").format(root=root),
            path=str(root),
        )
    manifest, error = _read_json_mapping(manifest_path)
    if error is not None:
        return _unavailable(
            "agent.capture.automation_context_manifest_invalid",
            translate(
                "AgentMessages",
                "Automation context manifest поврежден: {manifest_path}.",
            ).format(manifest_path=manifest_path),
            path=str(root),
            manifest_path=str(manifest_path),
        )
    assert manifest is not None
    diagnostics: dict[str, Any] = {}
    if diagnostics_path.is_file():
        diagnostics, error = _read_json_mapping(diagnostics_path)
        if error is not None:
            return _unavailable(
                "agent.capture.automation_context_diagnostics_invalid",
                translate(
                    "AgentMessages",
                    "Automation context diagnostics поврежден: {diagnostics_path}.",
                ).format(diagnostics_path=diagnostics_path),
                path=str(root),
                manifest_path=str(manifest_path),
                diagnostics_path=str(diagnostics_path),
            )
        assert diagnostics is not None
    redaction = _mapping_value(manifest, "redaction")
    event_stream = _mapping_value(manifest, "event_stream")
    artifacts = _mapping_value(manifest, "artifacts")
    if redaction is None or event_stream is None or artifacts is None:
        return _unavailable(
            "agent.capture.automation_context_manifest_invalid",
            translate(
                "AgentMessages",
                "Automation context manifest содержит неверные вложенные значения: "
                "{manifest_path}.",
            ).format(manifest_path=manifest_path),
            path=str(root),
            manifest_path=str(manifest_path),
        )
    event_count = _nonnegative_int(diagnostics.get("event_count", 0))
    step_count = _nonnegative_int(diagnostics.get("step_count", 0))
    if event_count is None or step_count is None:
        return _unavailable(
            "agent.capture.automation_context_diagnostics_invalid",
            translate(
                "AgentMessages",
                "Automation context diagnostics содержит неверные counts: "
                "{diagnostics_path}.",
            ).format(diagnostics_path=diagnostics_path),
            path=str(root),
            manifest_path=str(manifest_path),
            diagnostics_path=str(diagnostics_path) if diagnostics_path.is_file() else "",
        )
    return {
        "available": True,
        "path": str(root),
        "manifest_path": str(manifest_path),
        "diagnostics_path": str(diagnostics_path) if diagnostics_path.is_file() else "",
        "recording_strategy": str(manifest.get("recording_strategy") or ""),
        "storage_mode": str(manifest.get("storage_mode") or ""),
        "raw_events_exported": bool(manifest.get("raw_events_exported")),
        "agent_context_exported": bool(manifest.get("agent_context_exported")),
        "redaction_state": str(redaction.get("state") or ""),
        "redaction_enabled": bool(redaction.get("enabled")),
        "event_stream_provider": str(event_stream.get("provider") or ""),
        "event_count": event_count,
        "step_count": step_count,
        "artifacts": artifacts,
        "message": (
            "Automation context: "
            f"steps={step_count} | "
            f"events={event_count} | "
            f"redaction={str(redaction.get('state') or 'unknown')}"
        ),
    }


def action_cv_artifacts_payload(recording_dir: Path | None) -> dict[str, Any]:
    if recording_dir is None:
        return _unavailable(
            "agent.capture.action_cv_recording_dir_missing",
            translate("AgentMessages", "У capture нет recording session для Action CV artifacts."),
        )
    root = Path(recording_dir) / "action_cv"
    manifest_path = root / "manifest.json"
    if not root.is_dir() or not manifest_path.is_file():
        return _unavailable(
            "agent.capture.action_cv_artifacts_missing",
            translate("AgentMessages", "Action CV artifacts не найдены в {root}.").format(root=root),
            path=str(root),
        )
    manifest, error = _read_json_mapping(manifest_path)
    if error is not None:
        return _unavailable(
            "agent.capture.action_cv_artifacts_manifest_invalid",
            translate(
                "AgentMessages",
                "Action CV manifest поврежден: {manifest_path}.",
            ).format(manifest_path=manifest_path),
            path=str(root),
            manifest_path=str(manifest_path),
        )
    assert manifest is not None
    artifacts = _mapping_value(manifest, "artifacts")
    stats = _mapping_value(manifest, "stats")
    diagnostics_raw = manifest.get("diagnostics", [])
    if diagnostics_raw is None:
        diagnostics_raw = []
    if artifacts is None or stats is None or not isinstance(diagnostics_raw, list):
        return _unavailable(
            "agent.capture.action_cv_artifacts_manifest_invalid",
            translate(
                "AgentMessages",
                "Action CV manifest содержит неверные вложенные значения: {manifest_path}.",
            ).format(manifest_path=manifest_path),
            path=str(root),
            manifest_path=str(manifest_path),
        )
    review_dir = root / "review"
    exports_dir = root / "exports"
    diagnostics_dir = root / "diagnostics"
    return {
        "available": True,
        "path": str(root),
        "manifest_path": str(manifest_path),
        "session_id": str(manifest.get("session_id") or ""),
        "artifact_keys": sorted(str(key) for key in artifacts.keys()),
        "stats": stats,
        "diagnostic_count": len(diagnostics_raw),
        "review_dir_present": review_dir.is_dir(),
        "exports_dir_present": exports_dir.is_dir(),
        "diagnostics_dir_present": diagnostics_dir.is_dir(),
        "message": (
            "Action CV artifacts: "
            f"session={str(manifest.get('session_id') or 'unknown')} | "
            f"review={'yes' if review_dir.is_dir() else 'no'} | "
            f"exports={'yes' if exports_dir.is_dir() else 'no'} | "
            f"diagnostics={len(diagnostics_raw)}"
        ),
    }


def action_cv_review_state_payload(
    recording_dir: Path | None,
    capture_state: Mapping[str, Any],
) -> dict[str, Any]:
    artifacts = action_cv_artifacts_payload(recording_dir)
    if not bool(artifacts.get("available")):
        return dict(artifacts)
    assert recording_dir is not None
    try:
        session_status = build_action_cv_status(str(recording_dir), write_projection=False)
    except Exception as exc:
        logger.exception("agent.capture.action_cv_review_state_build_failed")
        return _unavailable(
            "agent.capture.action_cv_review_state_build_failed",
            translate(
                "AgentMessages",
                "Не удалось построить Action CV review state: {exc}",
            ).format(exc=exc),
            recording_dir=str(recording_dir),
            path=str(artifacts.get("path") or ""),
        )
    session_payload = session_status.to_dict()
    selected_action_id = selected_action_id_from_capture_state(capture_state)
    selected_action_payload: dict[str, Any] = {}
    items_payload = list(session_payload.get("items") or [])
    if selected_action_id:
        for item in items_payload:
            if isinstance(item, Mapping) and str(item.get("action_id") or "").strip() == selected_action_id:
                selected_action_payload = dict(item)
                break
    layout = ActionCvArtifactLayout.for_recording(str(recording_dir))
    message_parts = [
        "Action CV review state:",
        f"session={str(session_payload.get('label') or session_payload.get('status') or 'unknown')}",
        f"actions={int(session_payload.get('actions_total') or 0)}",
        f"review={int(session_payload.get('review_total') or 0)}",
        f"accepted={int(session_payload.get('accepted_total') or 0)}",
        f"failed={int(session_payload.get('failed_total') or 0)}",
    ]
    if selected_action_payload:
        message_parts.append(
            "selected="
            f"{str(selected_action_payload.get('action_id') or '')}:"
            f"{str(selected_action_payload.get('status') or '')}"
        )
    return {
        "available": True,
        "recording_dir": str(recording_dir),
        "path": str(artifacts.get("path") or ""),
        "review_dir_path": str(layout.review_dir),
        "exports_dir_path": str(layout.exports_dir),
        "selected_action_id": selected_action_id,
        "session": session_payload,
        "selected_action": selected_action_payload,
        "message": " | ".join(message_parts),
    }


def action_cv_exports_folder_payload(recording_dir: Path | None) -> dict[str, Any]:
    review_state = action_cv_review_state_payload(recording_dir, {})
    if not bool(review_state.get("available")):
        return review_state
    target_path = str(review_state.get("exports_dir_path") or "").strip()
    target_dir = Path(target_path) if target_path else None
    if target_dir is None or not target_dir.is_dir():
        return _unavailable(
            "agent.capture.action_cv_exports_folder_missing",
            translate(
                "AgentMessages",
                "Папка Action CV exports не найдена: {target_dir}.",
            ).format(target_dir=target_dir or ''),
            recording_dir=str(review_state.get("recording_dir") or ""),
            path=str(target_dir) if target_dir is not None else "",
        )
    return {
        "available": True,
        "path": str(target_dir),
        "recording_dir": str(review_state.get("recording_dir") or ""),
        "session_status": dict(review_state.get("session") or {}),
        "selected_action": dict(review_state.get("selected_action") or {}),
        "message": translate(
            "AgentMessages",
            "Action CV exports готовы для просмотра: {target_dir}",
        ).format(target_dir=target_dir),
    }


def action_cv_llm_artifacts_payload(
    recording_dir: Path | None,
    capture_state: Mapping[str, Any],
) -> dict[str, Any]:
    artifacts = action_cv_artifacts_payload(recording_dir)
    if not bool(artifacts.get("available")):
        return dict(artifacts)
    assert recording_dir is not None
    layout = ActionCvArtifactLayout.for_recording(str(recording_dir))
    diagnostics_dir = layout.diagnostics_dir
    requests_dir = layout.llm_requests_dir
    responses_dir = layout.llm_responses_dir
    images_dir = layout.llm_images_dir
    if not diagnostics_dir.is_dir() and not requests_dir.is_dir() and not responses_dir.is_dir():
        return _unavailable(
            "agent.capture.action_cv_llm_artifacts_missing",
            translate(
                "AgentMessages",
                "Action CV LLM artifacts не найдены в {root}.",
            ).format(root=layout.root),
            recording_dir=str(recording_dir),
            path=str(layout.root),
        )
    queue_path = diagnostics_dir / "llm_planning_queue.json"
    queue_payload: dict[str, Any] = {}
    if queue_path.is_file():
        queue_payload, error = _read_json_mapping(queue_path)
        if error is not None or queue_payload is None:
            return _unavailable(
                "agent.capture.action_cv_llm_queue_invalid",
                translate(
                    "AgentMessages",
                    "Action CV LLM queue повреждена: {queue_path}.",
                ).format(queue_path=queue_path),
                recording_dir=str(recording_dir),
                path=str(layout.root),
                queue_path=str(queue_path),
            )
    queue_items = queue_items_from_payload(queue_payload)
    if queue_items is None:
        return _unavailable(
            "agent.capture.action_cv_llm_queue_invalid",
            translate(
                "AgentMessages",
                "Action CV LLM queue содержит неверные items: {queue_path}.",
            ).format(queue_path=queue_path),
            recording_dir=str(recording_dir),
            path=str(layout.root),
            queue_path=str(queue_path),
        )
    try:
        request_files = json_files(requests_dir)
        response_files = json_files(responses_dir)
        diagnostics_files = json_files(diagnostics_dir)
        cache_files = json_files(responses_dir / "cache")
        image_count = count_files(images_dir, suffixes=(".png", ".jpg", ".jpeg", ".webp", ".bmp"))
    except OSError as exc:
        logger.exception("agent.capture.action_cv_artifact_scan_failed")
        return _unavailable(
            "agent.capture.action_cv_artifact_scan_failed",
            translate(
                "AgentMessages",
                "Не удалось прочитать Action CV artifacts: {exc}",
            ).format(exc=exc),
            recording_dir=str(recording_dir),
            path=str(layout.root),
        )
    queue_status_counts = queue_status_counts_for_items(queue_items)
    selected_action_id = selected_action_id_from_capture_state(capture_state)
    selected_queue_item = selected_queue_item_for_action(queue_items, selected_action_id)
    message = (
        "Action CV LLM artifacts: "
        f"requests={len(request_files)} | responses={len(response_files)} | "
        f"queue={len(queue_items)} | diagnostics={len(diagnostics_files)}"
    )
    selected_status = ""
    if selected_queue_item:
        selected_status = str(selected_queue_item.get("status") or "").strip()
        if selected_action_id:
            message += f" | selected={selected_action_id}:{selected_status or 'unknown'}"
    return {
        "available": True,
        "recording_dir": str(recording_dir),
        "path": str(layout.root),
        "diagnostics_dir_path": str(diagnostics_dir),
        "llm_requests_dir_path": str(requests_dir),
        "llm_responses_dir_path": str(responses_dir),
        "llm_images_dir_path": str(images_dir),
        "diagnostics_dir_present": diagnostics_dir.is_dir(),
        "llm_requests_dir_present": requests_dir.is_dir(),
        "llm_responses_dir_present": responses_dir.is_dir(),
        "llm_images_dir_present": images_dir.is_dir(),
        "queue_path": str(queue_path) if queue_path.is_file() else "",
        "queue_present": queue_path.is_file(),
        "queue_cancelled": bool(queue_payload.get("cancelled")),
        "queue_item_count": len(queue_items),
        "queue_status_counts": queue_status_counts,
        "request_count": len(request_files),
        "response_count": len(response_files),
        "response_cache_count": len(cache_files),
        "diagnostics_file_count": len(diagnostics_files),
        "llm_image_count": image_count,
        "request_files": [path.name for path in request_files[:20]],
        "response_files": [path.name for path in response_files[:20]],
        "diagnostics_files": [path.name for path in diagnostics_files[:20]],
        "selected_action_id": selected_action_id,
        "selected_action_queue_status": selected_status,
        "selected_action_queue_item": selected_queue_item,
        "message": message,
    }


def action_cv_artifact_subfolder_payload(
    recording_dir: Path | None,
    *,
    target_key: str,
) -> dict[str, Any]:
    llm_payload = action_cv_llm_artifacts_payload(recording_dir, {})
    if not bool(llm_payload.get("available")):
        return llm_payload
    path_key_by_target = {
        "action_cv_diagnostics": "diagnostics_dir_path",
        "action_cv_llm_requests": "llm_requests_dir_path",
        "action_cv_llm_responses": "llm_responses_dir_path",
    }
    count_key_by_target = {
        "action_cv_diagnostics": "diagnostics_file_count",
        "action_cv_llm_requests": "request_count",
        "action_cv_llm_responses": "response_count",
    }
    error_code_by_target = {
        "action_cv_diagnostics": "agent.capture.action_cv_diagnostics_folder_missing",
        "action_cv_llm_requests": "agent.capture.action_cv_llm_requests_folder_missing",
        "action_cv_llm_responses": "agent.capture.action_cv_llm_responses_folder_missing",
    }
    target_path = str(llm_payload.get(path_key_by_target[target_key]) or "").strip()
    target_dir = Path(target_path) if target_path else None
    if target_dir is None or not target_dir.is_dir():
        return _unavailable(
            error_code_by_target[target_key],
            translate(
                "AgentMessages",
                "Папка {target_key} не найдена: {target_dir}.",
            ).format(target_key=target_key, target_dir=target_dir or ''),
            recording_dir=str(llm_payload.get("recording_dir") or ""),
            path=str(target_dir) if target_dir is not None else "",
        )
    return {
        "available": True,
        "path": str(target_dir),
        "target": target_key,
        "recording_dir": str(llm_payload.get("recording_dir") or ""),
        "file_count": int(llm_payload.get(count_key_by_target[target_key]) or 0),
        "message": translate(
            "AgentMessages",
            "Action CV {target_key} готова для просмотра: {target_dir}",
        ).format(target_key=target_key, target_dir=target_dir),
    }


def materialize_repro_bundle(
    *,
    recording_dir: Path,
    bundle_payload: Mapping[str, Any],
    capture_state: Mapping[str, Any],
) -> dict[str, Any]:
    root = Path(recording_dir).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("recording_dir is not a directory")
    root_identity = _directory_identity(root)
    final_dir = _allocate_bundle_dir(root)
    staging_dir = Path(tempfile.mkdtemp(prefix=f".{final_dir.name}.staging-", dir=root))
    staging_identity = _directory_identity(staging_dir)
    try:
        _assert_owned_staging_dir(root, staging_dir)
        copied_artifacts: list[dict[str, Any]] = []
        created_paths: list[str] = []
        for artifact in list(bundle_payload.get("artifacts") or []):
            source, target, key, artifact_type = _validated_copy_paths(root, staging_dir, artifact)
            if artifact_type == "dir":
                _copy_tree_without_links(source, target)
            else:
                shutil.copy2(source, target, follow_symlinks=False)
            created_paths.append(str(target))
            copied_artifacts.append(
                {
                    "key": key,
                    "source": str(source),
                    "target": str(target.relative_to(staging_dir)),
                    "type": artifact_type,
                }
            )
        manifest_path = staging_dir / "agent_repro_bundle_manifest.json"
        _write_repro_manifest(manifest_path, root, capture_state, copied_artifacts)
        created_paths.append(str(manifest_path))
        summary_path = staging_dir / "README.md"
        _write_repro_summary(summary_path, root, capture_state, copied_artifacts)
        created_paths.append(str(summary_path))
        _publish_repro_staging(root, staging_dir, final_dir, root_identity, staging_identity)
    except Exception as original_error:
        try:
            _remove_owned_staging_dir(root, staging_dir, root_identity, staging_identity)
        except Exception as cleanup_error:
            raise RuntimeError(
                f"repro bundle failed ({original_error}); staging cleanup failed: {cleanup_error}"
            ) from cleanup_error
        raise
    return {
        "bundle_dir": str(final_dir),
        "created_paths": [
            str(final_dir / Path(path).relative_to(staging_dir))
            for path in created_paths
        ],
    }


def _assert_owned_staging_dir(root: Path, staging_dir: Path) -> None:
    if (
        staging_dir.parent.resolve(strict=True) != root
        or not staging_dir.name.startswith(".agent_repro_bundle_")
        or ".staging-" not in staging_dir.name
        or _is_link_or_junction(staging_dir)
    ):
        raise ValueError(f"unsafe repro staging directory: {staging_dir}")


def _directory_identity(path: Path) -> tuple[int, int]:
    metadata = path.stat(follow_symlinks=False)
    return metadata.st_dev, metadata.st_ino


def _require_original_staging(root, staging_dir, root_identity, staging_identity):
    _assert_owned_staging_dir(root, staging_dir)
    if (_directory_identity(root) != root_identity
            or _directory_identity(staging_dir) != staging_identity):
        raise ValueError("repro staging directory changed before publication")


def _publish_repro_staging(root, staging_dir, final_dir, root_identity, staging_identity):
    # Windows readers can briefly deny delete sharing after the copied files
    # close. Retry the same atomic publication with at most 200 ms of delays, preserving
    # directory identity and refusing an occupied destination on every attempt.
    for attempt in range(11):
        _require_original_staging(root, staging_dir, root_identity, staging_identity)
        if final_dir.exists() or final_dir.is_symlink():
            raise FileExistsError(f"repro bundle destination already exists: {final_dir}")
        try:
            staging_dir.rename(final_dir)
            return
        except PermissionError as error:
            if getattr(error, "winerror", None) not in (5, 32) or attempt == 10:
                raise
            time.sleep(0.02)


def _remove_owned_staging_dir(root: Path, staging_dir: Path,
                             root_identity: tuple[int, int], staging_identity: tuple[int, int]) -> None:
    if not staging_dir.exists():
        return
    _require_original_staging(root, staging_dir, root_identity, staging_identity)

    def clear_readonly_and_retry(function, path, _exc_info):
        os.chmod(path, stat.S_IWRITE)
        function(path)

    shutil.rmtree(staging_dir, onerror=clear_readonly_and_retry)


def _available_repro_artifacts(recording_dir: Path) -> list[dict[str, str]]:
    artifacts: list[dict[str, str]] = []
    for key, relative_path, artifact_type in _REPRO_ARTIFACT_SPECS:
        path = recording_dir / relative_path
        try:
            is_expected_type = path.is_dir() if artifact_type == "dir" else path.is_file()
        except OSError:
            logger.exception("agent.capture.repro_bundle_artifact_check_failed path=%s", path)
            continue
        if is_expected_type and not _is_link_or_junction(path):
            artifacts.append({"key": key, "path": str(path), "type": artifact_type})
    return artifacts


def _validated_copy_paths(
    root: Path,
    staging_dir: Path,
    artifact: object,
) -> tuple[Path, Path, str, str]:
    if not isinstance(artifact, Mapping):
        raise ValueError("invalid repro artifact")
    key = str(artifact.get("key") or "").strip()
    source = Path(str(artifact.get("path") or ""))
    artifact_type = str(artifact.get("type") or "").strip()
    spec = _REPRO_ARTIFACT_SPEC_BY_KEY.get(key)
    if spec is None or artifact_type != spec[1]:
        raise ValueError("unknown or mismatched repro artifact")
    expected_source = (root / spec[0]).resolve(strict=False)
    if source.resolve(strict=True) != expected_source:
        raise ValueError("repro artifact path does not match its planned key")
    if _is_link_or_junction(source):
        raise ValueError(f"repro artifact is a link: {source}")
    resolved_source = source.resolve(strict=True)
    if resolved_source == root or not resolved_source.is_relative_to(root):
        raise ValueError(f"repro artifact is outside recording_dir: {source}")
    if artifact_type == "file" and not resolved_source.is_file():
        raise ValueError(f"repro artifact is not a file: {source}")
    if artifact_type == "dir" and not resolved_source.is_dir():
        raise ValueError(f"repro artifact is not a directory: {source}")
    target = staging_dir / resolved_source.name
    if target.exists() or target.is_symlink():
        raise ValueError(f"duplicate repro artifact target: {target.name}")
    return resolved_source, target, key, artifact_type


def _copy_tree_without_links(source: Path, target: Path) -> None:
    target.mkdir()
    with os.scandir(source) as entries:
        for entry in entries:
            entry_path = Path(entry.path)
            if _is_link_or_junction(entry_path):
                raise ValueError(f"repro artifact tree contains a link: {entry_path}")
            target_path = target / entry.name
            if entry.is_dir(follow_symlinks=False):
                _copy_tree_without_links(entry_path, target_path)
            elif entry.is_file(follow_symlinks=False):
                shutil.copy2(entry_path, target_path, follow_symlinks=False)
            else:
                raise ValueError(f"unsupported repro artifact entry: {entry_path}")


def _is_link_or_junction(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        attributes = path.stat(follow_symlinks=False).st_file_attributes
    except (AttributeError, OSError):
        return False
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def _allocate_bundle_dir(root: Path) -> Path:
    base_name = "agent_repro_bundle_" + datetime.now().strftime("%Y%m%d_%H%M%S")
    candidate = root / base_name
    suffix = 2
    while candidate.exists():
        candidate = root / f"{base_name}_{suffix}"
        suffix += 1
    return candidate


def _write_repro_manifest(
    path: Path,
    recording_dir: Path,
    capture_state: Mapping[str, Any],
    copied_artifacts: list[dict[str, Any]],
) -> None:
    payload = {
        "json_role": "agent_capture_repro_bundle",
        "schema_version": 1,
        "created_at": datetime.now().isoformat(),
        "source_recording_dir": str(recording_dir),
        "source_type": str(capture_state.get("source_type") or ""),
        "frame_count": int(capture_state.get("frame_count") or 0),
        "current_frame": int(capture_state.get("current_frame") or 0),
        "artifacts": copied_artifacts,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _write_repro_summary(
    path: Path,
    recording_dir: Path,
    capture_state: Mapping[str, Any],
    copied_artifacts: list[dict[str, Any]],
) -> None:
    lines = [
        "# Capture Repro Bundle",
        "",
        f"- source_recording_dir: {recording_dir}",
        f"- source_type: {capture_state.get('source_type') or ''}",
        f"- frame_count: {int(capture_state.get('frame_count') or 0)}",
        f"- current_frame: {int(capture_state.get('current_frame') or 0)}",
        "",
        "## Included Artifacts",
        "",
    ]
    lines.extend(f"- {item['key']}: {item['target']}" for item in copied_artifacts)
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def _read_json_mapping(path: Path) -> tuple[dict[str, Any] | None, Exception | None]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        logger.exception("agent.capture.json_read_failed path=%s", path)
        return None, exc
    if not isinstance(data, Mapping):
        return None, ValueError("JSON root is not an object")
    return dict(data), None


def _nonnegative_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _mapping_value(payload: Mapping[str, Any], key: str) -> dict[str, Any] | None:
    value = payload.get(key, {})
    if value is None:
        return {}
    return dict(value) if isinstance(value, Mapping) else None


def json_files(path: Path) -> list[Path]:
    if not path.is_dir():
        return []
    return sorted(
        item for item in path.iterdir() if item.is_file() and item.suffix.lower() in {".json", ".jsonl"}
    )


def count_files(path: Path, *, suffixes: tuple[str, ...]) -> int:
    if not path.is_dir():
        return 0
    normalized = tuple(suffix.lower() for suffix in suffixes)
    return sum(1 for item in path.rglob("*") if item.is_file() and item.suffix.lower() in normalized)


def queue_items_from_payload(payload: Mapping[str, Any]) -> list[dict[str, Any]] | None:
    items = payload.get("items", [])
    if items is None:
        return []
    if not isinstance(items, list) or not all(isinstance(item, Mapping) for item in items):
        return None
    return [dict(item) for item in items]


def queue_status_counts_for_items(items: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items:
        status = str(item.get("status") or "unknown").strip() or "unknown"
        counts[status] = counts.get(status, 0) + 1
    return counts


def selected_action_id_from_capture_state(capture_state: Mapping[str, Any]) -> str:
    selected = capture_state.get("selected_track_item")
    if not isinstance(selected, Mapping):
        return ""
    payload = selected.get("payload")
    if not isinstance(payload, Mapping):
        return ""
    return str(payload.get("action_id") or "").strip()


def selected_queue_item_for_action(
    items: list[dict[str, Any]], selected_action_id: str
) -> dict[str, Any]:
    if not selected_action_id:
        return {}
    for item in items:
        if str(item.get("action_id") or "").strip() == selected_action_id:
            return dict(item)
    return {}


def _unavailable(code: str, message: str, **details: Any) -> dict[str, Any]:
    return {"available": False, "error_code": code, "message": message, **details}
