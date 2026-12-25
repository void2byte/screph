from __future__ import annotations

from typing import Any, Dict

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

from screen_selector.selector.persistence.diagnostic_reports import (
    DiagnosticsSummary,
    report_issue_count as _report_issue_count,
    report_status as _report_status,
)


_TEXTS = (
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "Диагностика сохранения\nНет данных."),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "Диагностика сохранения"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "Диагностика загрузки\nНет данных."),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "Диагностика загрузки"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "Диагностика сохранения проекта"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "Диагностика: {status}"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "{status}, issues={count}"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "{label}: empty"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "{label}: {status}, issues={count}"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "    - ... еще {count}"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "Source images"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "Domain"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "Features"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "Artifacts"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "Domain load"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "Saved summary"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "warnings"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "errors"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "missing"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "hash mismatches"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "read errors"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "absolute paths"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "schema errors"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "consistency errors"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "coordinate errors"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "asset state errors"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "feature issues"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "partial"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "warning"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "ok"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "passed"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "failed"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "error"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "empty"),
    QT_TRANSLATE_NOOP("ProjectDiagnostics", "unknown"),
)


def _text(source: str) -> str:
    return QCoreApplication.translate("ProjectDiagnostics", source) if source in _TEXTS else source


_SAVE_REPORT_BLOCKS = (
    ("Source images", "source_images_write_report"),
    ("Domain", "domain_write_report"),
    ("Features", "feature_validation_report"),
    ("Artifacts", "artifact_validation_report"),
)


def report_status(report: Dict[str, Any] | None) -> str:
    return _report_status(report)


def report_issue_count(report: Dict[str, Any] | None) -> int:
    return _report_issue_count(report)


def build_save_diagnostics_text(diagnostics: Dict[str, Any] | None) -> str:
    payload = dict(diagnostics or {})
    if not payload:
        return _text("Диагностика сохранения\nНет данных.")
    lines = [_text("Диагностика сохранения")]
    _extend_save_report_blocks(lines, payload)
    return "\n".join(lines)


def build_save_diagnostics_summary(
    diagnostics: Dict[str, Any] | None,
) -> Dict[str, Any]:
    payload = dict(diagnostics or {})
    existing_summary = payload.get("save_diagnostics_summary")
    has_report_blocks = any(
        isinstance(payload.get(key), dict) for _label, key in _SAVE_REPORT_BLOCKS
    )
    if (
        not has_report_blocks
        and isinstance(existing_summary, dict)
        and existing_summary.get("status")
    ):
        return dict(existing_summary)
    return build_compact_summary(
        [
            payload.get("source_images_write_report"),
            payload.get("domain_write_report"),
            payload.get("feature_validation_report"),
            payload.get("artifact_validation_report"),
        ]
    )


def build_load_diagnostics_text(load_report: Dict[str, Any] | None) -> str:
    payload = dict(load_report or {})
    if not payload:
        return _text("Диагностика загрузки\nНет данных.")
    lines = [_text("Диагностика загрузки")]
    lines.extend(_format_report_block("Domain load", payload))
    return "\n".join(lines)


def build_project_open_diagnostics_text(
    load_report: Dict[str, Any] | None,
    saved_diagnostics: Dict[str, Any] | None,
) -> str:
    lines = [build_load_diagnostics_text(load_report)]
    payload = dict(saved_diagnostics or {})
    if not has_save_diagnostics(payload):
        return "\n".join(lines)
    lines.extend(["", _text("Диагностика сохранения проекта")])
    lines.extend(
        _format_report_block(
            "Saved summary",
            build_save_diagnostics_summary(payload),
        )
    )
    _extend_save_report_blocks(lines, payload)
    return "\n".join(lines)


def build_load_diagnostics_summary(
    load_report: Dict[str, Any] | None,
) -> Dict[str, Any]:
    return build_compact_summary([load_report])


def build_project_open_diagnostics_summary(
    load_report: Dict[str, Any] | None,
    saved_diagnostics: Dict[str, Any] | None,
) -> Dict[str, Any]:
    reports: list[Dict[str, Any] | None] = [build_load_diagnostics_summary(load_report)]
    payload = dict(saved_diagnostics or {})
    if has_save_diagnostics(payload):
        reports.append(build_save_diagnostics_summary(payload))
    return build_compact_summary(reports)


def has_save_diagnostics(diagnostics: Dict[str, Any] | None) -> bool:
    payload = dict(diagnostics or {})
    if isinstance(payload.get("save_diagnostics_summary"), dict):
        return True
    return any(isinstance(payload.get(key), dict) for _label, key in _SAVE_REPORT_BLOCKS)


def build_compact_summary(reports: list[Dict[str, Any] | None]) -> Dict[str, Any]:
    return DiagnosticsSummary.from_reports(reports).to_dict()


def build_status_message(base_message: str, report: Dict[str, Any] | None) -> str:
    status = report_status(report)
    issue_count = report_issue_count(report)
    if status in {"", "empty", "unknown"}:
        return str(base_message or "")
    suffix = _text("Диагностика: {status}").format(status=_text(status))
    if issue_count:
        suffix = _text("{status}, issues={count}").format(status=suffix, count=issue_count)
    return f"{base_message} · {suffix}" if base_message else suffix


def update_info_panel_diagnostics(
    main_window: Any,
    text: str,
    *,
    summary: Dict[str, Any] | None = None,
    show: bool = False,
) -> None:
    controller = getattr(main_window, "info_panel_controller", None)
    updater = getattr(controller, "update_project_diagnostics", None)
    if callable(updater):
        summary_payload = dict(summary or {})
        try:
            updater(
                str(text or ""),
                status=str(summary_payload.get("status") or "empty"),
                issue_count=int(summary_payload.get("issue_count") or 0),
                show=show,
            )
        except TypeError:
            updater(str(text or ""))


def _format_report_block(
    label: str,
    report: Dict[str, Any] | None,
) -> list[str]:
    if not isinstance(report, dict) or not report:
        return ["", _text("{label}: empty").format(label=_text(label))]
    status = report_status(report)
    issue_count = report_issue_count(report)
    lines = ["", _text("{label}: {status}, issues={count}").format(label=_text(label), status=_text(status), count=issue_count)]
    lines.extend(_format_entries("warnings", report.get("warnings")))
    lines.extend(_format_entries("errors", report.get("errors")))
    lines.extend(_format_entries("missing", report.get("missing_artifacts")))
    lines.extend(_format_entries("hash mismatches", report.get("hash_mismatches")))
    lines.extend(_format_entries("read errors", report.get("read_errors")))
    lines.extend(_format_entries("absolute paths", report.get("absolute_paths")))
    lines.extend(_format_entries("schema errors", report.get("schema_errors")))
    lines.extend(
        _format_entries("consistency errors", report.get("consistency_errors"))
    )
    lines.extend(_format_entries("coordinate errors", report.get("coordinate_errors")))
    lines.extend(
        _format_entries("asset state errors", report.get("asset_state_errors"))
    )
    lines.extend(_format_entries("feature issues", report.get("feature_issues")))
    return lines


def _extend_save_report_blocks(
    lines: list[str],
    payload: Dict[str, Any],
) -> None:
    for label, key in _SAVE_REPORT_BLOCKS:
        lines.extend(_format_report_block(label, payload.get(key)))


def _format_entries(label: str, raw_entries: Any, limit: int = 6) -> list[str]:
    entries = raw_entries if isinstance(raw_entries, list) else []
    if not entries:
        return []
    lines = [f"  {_text(label)}:"]
    for entry in entries[:limit]:
        if isinstance(entry, dict):
            message = (
                entry.get("message")
                or entry.get("code")
                or entry.get("owner")
                or entry.get("ref")
                or entry.get("path")
                or entry.get("error")
                or "item"
            )
            context = _compact_context(entry)
            lines.append(f"    - {message}{context}")
        else:
            lines.append(f"    - {entry}")
    if len(entries) > limit:
        lines.append(_text("    - ... еще {count}").format(count=len(entries) - limit))
    return lines


def _compact_context(entry: Dict[str, Any]) -> str:
    parts = []
    for key in (
        "owner",
        "kind",
        "feature_id",
        "related_subject_kind",
        "related_subject_id",
        "ref",
        "path",
        "error",
    ):
        value = entry.get(key)
        if value in ("", None):
            continue
        text = str(value)
        if len(text) > 90:
            text = f"{text[:87]}..."
        parts.append(f"{key}={text}")
    return f" ({', '.join(parts)})" if parts else ""
