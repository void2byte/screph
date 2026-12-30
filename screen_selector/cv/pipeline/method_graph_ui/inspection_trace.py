"""Bounded table projections of recorded nested execution; no runtime actions."""
from __future__ import annotations

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QImage


def _text(value: object) -> str:
    text = str(value) if value is not None else ""
    return text[:2000] + ("…" if len(text) > 2000 else "")


def _records(value: object, limit: int) -> list[dict]:
    return [item for item in value[:limit] if isinstance(item, dict)] if isinstance(value, list) else []


def _step_details(entry: dict, path: str) -> str:
    lines = [QCoreApplication.translate("CVGraphInspectionTrace", "Просмотр записанного запуска — выбор шага не запускает обработку."), path]
    for key in ("id", "type", "runtime_state", "status", "runtime_summary", "state_reason", "error", "ms"):
        if entry.get(key) not in (None, ""):
            lines.append(f"{key}: {_text(entry[key])}")
    for group, title in (("input_payloads", QCoreApplication.translate("CVGraphInspectionTrace", "Входы")), ("output_payloads", QCoreApplication.translate("CVGraphInspectionTrace", "Выходы"))):
        payloads = entry.get(group)
        if not isinstance(payloads, list):
            continue
        lines.append(title + ":")
        for payload in payloads[:32]:
            if isinstance(payload, dict):
                lines.append(f"  {_text(payload.get('port_key'))} [{_text(payload.get('kind'))}]: {_text(payload.get('summary'))}")
    warnings = entry.get("warnings")
    if isinstance(warnings, list):
        lines.extend(_text(warning) for warning in warnings[:20])
    return "\n".join(lines)


def is_error_entry(entry: dict) -> bool:
    state = str(entry.get("runtime_state") or entry.get("status") or "").lower()
    return bool(entry.get("error")) or state in {"error", "failed", "failure", "user_config_error", "runtime_error"}


def nested_run_payload_tables(entry: dict) -> list[dict]:
    """Return payload-shaped tables, preserving nested path and row identity."""
    result: list[dict] = []

    def visit(parent: dict, parent_path: str, depth: int, parent_key: str = "") -> None:
        runs = parent.get("nested_runs")
        if not isinstance(runs, list) or depth > 6 or len(result) >= 256:
            return
        for ordinal, run in enumerate(runs[:64], 1):
            if not isinstance(run, dict) or len(result) >= 256:
                continue
            label = _text(run.get("label") or run.get("index", ordinal))
            path = f"{parent_path} / {label}" if parent_path else label
            key = f"{parent_key}/nested:{ordinal}"
            raw_trace = run.get("trace")
            trace = _records(raw_trace, 200)
            rows, previews, details, errors = [], [], [], []
            for step_index, step in enumerate(trace):
                rows.append({"index": step_index + 1, "title": _text(step.get("title") or step.get("type") or step.get("id")),
                             "status": _text(step.get("runtime_state") or step.get("status")),
                             "summary": _text(step.get("runtime_summary")), "error": _text(step.get("error") or (step.get("state_reason") if is_error_entry(step) else ""))})
                image = step.get("qimg")
                if not isinstance(image, QImage) or image.isNull():
                    image = next((p.get("preview_qimg") for p in _records(step.get("output_payloads"), 32)
                                  if isinstance(p.get("preview_qimg"), QImage)
                                  and not p["preview_qimg"].isNull()), None)
                previews.append(image)
                details.append(_step_details(step, path))
                if is_error_entry(step):
                    errors.append(step_index)
            if not rows:
                rows = [{"index": run.get("index", ordinal), "title": label, "status": _text(run.get("status")),
                         "summary": QCoreApplication.translate("CVGraphInspectionTrace", "Трасса шагов отсутствует"), "error": _text(run.get("error"))}]
                details = [_step_details(run, path)]
                if is_error_entry(run):
                    errors = [0]
            omitted = parent.get("nested_runs_omitted", 0)
            if len(runs) > 64:
                omitted = (omitted if isinstance(omitted, int) else 0) + len(runs) - 64
            summary = QCoreApplication.translate("CVGraphInspectionTrace", "Записанный вложенный запуск: {status}").format(status=_text(run.get("status")))
            if omitted:
                summary += " · " + QCoreApplication.translate("CVGraphInspectionTrace", "Не показано запусков: {count}").format(count=_text(omitted))
            result.append({"kind": "runtime_trace", "port_key": key, "summary": summary,
                           "table": {"title": QCoreApplication.translate("CVGraphInspectionTrace", "Вложенный запуск: {path}").format(path=path),
                                     "columns": ["index", "title", "status", "summary", "error"],
                                     "rows": rows, "total_rows": max(len(raw_trace) if isinstance(raw_trace, list) else 0, len(rows)), "row_details": details,
                                     "row_previews": previews, "error_rows": errors}})
            for step_index, step in enumerate(trace):
                for group in ("input_payloads", "output_payloads"):
                    for payload in _records(step.get(group), 32):
                        if not isinstance(payload, dict) or not isinstance(payload.get("table"), dict) or len(result) >= 256:
                            continue
                        copied = dict(payload)
                        copied["port_key"] = f"{key}:{step_index}:{group}:{payload.get('port_key', '')}"
                        copied["table"] = dict(payload["table"])
                        copied["table"]["title"] = f"{path} / {step_index + 1} / {payload['table'].get('title') or payload.get('port_key')}"
                        result.append(copied)
                visit(step, path, depth + 1, f"{key}/step:{step_index}")
            for edge in _records(run.get("edge_payloads"), 200):
                if isinstance(edge, dict) and isinstance(edge.get("table"), dict) and len(result) < 256:
                    copied = dict(edge)
                    copied["port_key"] = f"{key}:edge:{edge.get('id', '')}"
                    copied["table"] = dict(edge["table"])
                    copied["table"]["title"] = f"{path} / {edge.get('source_port_key', '')} → {edge.get('target_port_key', '')}"
                    result.append(copied)

    visit(entry, "", 0)
    if len(result) >= 256:
        result[0]["summary"] += " · " + QCoreApplication.translate("CVGraphInspectionTrace", "Достигнут предел просмотра вложенных таблиц (256); часть данных не показана")
    return result
