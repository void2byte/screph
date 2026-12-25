from __future__ import annotations

from pathlib import Path
from typing import Any

from .contracts import (
    CodegenAttachmentContext,
    CodegenDiagnosticsBundleContext,
    CodegenCurrentFileContext,
    CodegenRuntimeDebugContext,
    CodegenSelection,
    CodegenUnsavedBufferContext,
)

_LOG_TAIL_LIMIT = 5000
_SUMMARY_TEXT_LIMIT = 5000
_ATTACHMENT_PREVIEW_LIMIT = 2000
_TEXT_ATTACHMENT_EXTENSIONS = {
    ".py",
    ".txt",
    ".md",
    ".json",
    ".yaml",
    ".yml",
    ".ini",
    ".toml",
    ".csv",
    ".log",
    ".xml",
    ".html",
    ".htm",
    ".css",
    ".js",
    ".ts",
    ".tsx",
    ".jsx",
    ".sql",
    ".sh",
    ".bat",
    ".ps1",
}


def _clip_text(text: str, *, limit: int) -> str:
    value = str(text or "")
    if len(value) <= int(limit):
        return value
    return value[: int(limit)] + "\n..."


def _is_probably_text_path(path: Path) -> bool:
    suffix = str(path.suffix or "").lower()
    if suffix in _TEXT_ATTACHMENT_EXTENSIONS:
        return True
    if suffix == "":
        return True
    return False


def build_current_file_context(
    *,
    active_snapshot: Any | None,
    fallback_file_path: str | None,
) -> CodegenCurrentFileContext | None:
    file_path = str(getattr(active_snapshot, "file_path", "") or fallback_file_path or "").strip() or None
    uri = str(getattr(active_snapshot, "uri", "") or "").strip() or None
    language = str(getattr(active_snapshot, "language", "") or "").strip() or None
    if not file_path and not uri and not language:
        return None
    exists_on_disk = None
    if file_path:
        try:
            exists_on_disk = Path(file_path).exists()
        except Exception:
            exists_on_disk = None
    return CodegenCurrentFileContext(
        file_path=file_path,
        uri=uri,
        language=language,
        exists_on_disk=exists_on_disk,
    )


def build_selection_context(
    *,
    active_snapshot: Any | None,
    selected_code: str,
) -> CodegenSelection | None:
    active_selection = getattr(active_snapshot, "selection", None)
    start = getattr(active_selection, "start", None)
    end = getattr(active_selection, "end", None)
    text = str(getattr(active_selection, "selected_text", "") or selected_code or "")
    if start is None and end is None and not text.strip():
        return None
    return CodegenSelection(
        start=start,
        end=end,
        selected_text=text,
    )


def build_unsaved_buffer_context(
    *,
    active_snapshot: Any | None,
    fallback_file_path: str | None,
    current_code: str,
) -> CodegenUnsavedBufferContext | None:
    current_text = str(getattr(active_snapshot, "current_text", "") or current_code or "")
    saved_text = str(getattr(active_snapshot, "saved_text", "") or "")
    dirty = bool(getattr(active_snapshot, "dirty", False))
    file_path = str(getattr(active_snapshot, "file_path", "") or fallback_file_path or "").strip() or None
    document_id = str(getattr(active_snapshot, "document_id", "") or "").strip() or None
    if not current_text and not saved_text and not dirty:
        return None
    return CodegenUnsavedBufferContext(
        document_id=document_id,
        file_path=file_path,
        dirty=dirty,
        current_text=current_text,
        saved_text=saved_text,
    )


def build_runtime_debug_context(
    *,
    manager: Any | None,
    summary: dict[str, object] | None,
    max_log_chars: int = _LOG_TAIL_LIMIT,
) -> CodegenRuntimeDebugContext | None:
    if manager is None:
        return None
    try:
        debug = manager.collect_active_debug_context(max_log_chars=max_log_chars)
    except Exception:
        debug = {}
    runtime_summary = dict(summary or {})
    runner_id = str(debug.get("runner_id") or "").strip() or None
    display_name = str(debug.get("display_name") or "").strip() or None
    script_path = str(debug.get("path") or "").strip() or None
    log_path = str(debug.get("log_path") or "").strip() or None
    state = str(runtime_summary.get("state") or "").strip() or None
    current_step = str(runtime_summary.get("current_step") or "").strip() or None
    last_warning = str(runtime_summary.get("last_warning") or "").strip() or None
    last_error = str(runtime_summary.get("last_error") or "").strip() or None
    try:
        error_count = int(runtime_summary.get("error_count") or 0)
    except Exception:
        error_count = 0
    try:
        duration_s = float(runtime_summary.get("duration_s") or 0.0)
    except Exception:
        duration_s = 0.0
    log_tail = _clip_text(str(debug.get("log_tail") or ""), limit=max_log_chars).strip()
    is_running = debug.get("is_running")
    if not any(
        (
            runner_id,
            display_name,
            script_path,
            log_path,
            state,
            current_step,
            last_warning,
            last_error,
            error_count,
            duration_s,
            log_tail,
            is_running is not None,
        )
    ):
        return None
    return CodegenRuntimeDebugContext(
        runner_id=runner_id,
        display_name=display_name,
        script_path=script_path,
        log_path=log_path,
        is_running=(bool(is_running) if is_running is not None else None),
        state=state,
        current_step=current_step,
        last_warning=last_warning,
        last_error=last_error,
        error_count=error_count,
        duration_s=duration_s,
        log_tail=log_tail,
    )


def build_diagnostics_bundle_context(
    *,
    manager: Any | None,
    bundle_path: Path | str | None,
    max_summary_chars: int = _SUMMARY_TEXT_LIMIT,
) -> CodegenDiagnosticsBundleContext | None:
    if manager is None or not bundle_path:
        return None
    try:
        payload = manager.load_diagnostics_bundle(bundle_path)
    except Exception:
        payload = {}
    if not isinstance(payload, dict) or not payload:
        return None
    report = payload.get("report")
    report = report if isinstance(report, dict) else {}
    summary = report.get("summary")
    summary = summary if isinstance(summary, dict) else {}
    files = tuple(
        str(item)
        for item in list(payload.get("files") or ())
        if str(item or "").strip()
    )
    bundle_dir = str(payload.get("bundle_dir") or bundle_path or "").strip() or None
    bundle_name = str(payload.get("bundle_name") or "").strip() or None
    created_at = str(report.get("created_at") or "").strip() or None
    script_path = str(report.get("script_path") or "").strip() or None
    log_path = str(report.get("log_path") or "").strip() or None
    state = str(summary.get("state") or "").strip() or None
    current_step = str(summary.get("current_step") or "").strip() or None
    last_error = str(summary.get("last_error") or "").strip() or None
    summary_text = _clip_text(
        str(payload.get("summary_text") or ""),
        limit=max_summary_chars,
    ).strip()
    if not any(
        (
            bundle_dir,
            bundle_name,
            created_at,
            script_path,
            log_path,
            state,
            current_step,
            last_error,
            summary_text,
            files,
        )
    ):
        return None
    return CodegenDiagnosticsBundleContext(
        bundle_dir=bundle_dir,
        bundle_name=bundle_name,
        created_at=created_at,
        script_path=script_path,
        log_path=log_path,
        state=state,
        current_step=current_step,
        last_error=last_error,
        summary_text=summary_text,
        files=files,
    )


def build_attachment_contexts(
    *,
    attachment_paths: tuple[Path, ...] | list[Path] | None,
    workspace_root: Path | None,
    stale_paths: tuple[Path, ...] | list[Path] | None = None,
    max_preview_chars: int = _ATTACHMENT_PREVIEW_LIMIT,
    expected_sha256: dict[str, str] | None = None,
) -> tuple[CodegenAttachmentContext, ...]:
    items = list(attachment_paths or ())
    if not items:
        return ()
    stale_keys: set[str] = set()
    for stale_item in list(stale_paths or ()):
        try:
            stale_keys.add(str(Path(stale_item).resolve()).lower())
        except Exception:
            stale_keys.add(str(stale_item).lower())
    contexts: list[CodegenAttachmentContext] = []
    for raw_path in items:
        try:
            path = Path(raw_path)
        except Exception:
            continue
        path_text = str(path)
        expected = (expected_sha256 or {}).get(path_text)
        exists_on_disk = None
        is_text = None
        size_bytes = None
        preview_text = ""
        relative_path = None
        try:
            exists_on_disk = path.exists()
        except Exception:
            exists_on_disk = None
        if exists_on_disk:
            try:
                size_bytes = int(path.stat().st_size)
            except Exception:
                size_bytes = None
            is_text = _is_probably_text_path(path)
            if is_text and expected is None:
                try:
                    raw_preview = path.read_text(encoding="utf-8")
                except Exception:
                    try:
                        raw_preview = path.read_text(encoding="utf-8", errors="replace")
                    except Exception:
                        raw_preview = ""
                preview_text = _clip_text(raw_preview, limit=max_preview_chars).strip()
        try:
            if workspace_root is not None:
                relative_path = Path(path).resolve().relative_to(workspace_root.resolve()).as_posix()
        except Exception:
            relative_path = None
        try:
            stale = str(path.resolve()).lower() in stale_keys
        except Exception:
            stale = path_text.lower() in stale_keys
        contexts.append(
            CodegenAttachmentContext(
                path=path_text,
                name=str(path.name or ""),
                relative_path=relative_path,
                exists_on_disk=exists_on_disk,
                is_text=is_text,
                size_bytes=size_bytes,
                stale=stale,
                preview_text=preview_text,
                expected_sha256=expected,
            )
        )
    return tuple(contexts)


def verify_reviewed_attachment(path, expected_sha256):
    """Worker/request guard over exact approved bytes; never decode an image."""
    from hashlib import sha256
    import re
    import stat
    if not isinstance(expected_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
        raise ValueError("code_reviewed_attachment_digest_invalid")
    path = Path(path).absolute()
    for item in (path, *path.parents):
        info = item.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("code_reviewed_attachment_links_rejected")
    with path.open("rb") as stream:
        raw = stream.read(25 * 1024 * 1024 + 1)
    if len(raw) > 25 * 1024 * 1024 or sha256(raw).hexdigest() != expected_sha256:
        raise ValueError("code_reviewed_attachment_changed")
    return raw
