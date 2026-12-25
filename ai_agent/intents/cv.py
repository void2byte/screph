"""Cv task parsing and response construction."""

from __future__ import annotations

from ai_agent.contracts import ActionResult
from typing import Any
from typing import Mapping
import json
import re
from ai_agent.intents.common import (
    _coerce_scalar_token,
    _extract_quoted_values,
    _normalize_task_text,
)
from screph_process.messages import translate


def _cv_method_suggestions_answer(result: ActionResult) -> str:
    payload = result.preview_payload or result.output_payload
    if not isinstance(payload, Mapping):
        return (
            result.message or result.error_code or "CV method suggestions unavailable."
        )
    context = (
        payload.get("context_summary")
        if isinstance(payload.get("context_summary"), Mapping)
        else {}
    )
    suggestions = [
        item
        for item in list(payload.get("suggestions") or [])
        if isinstance(item, Mapping)
    ]
    lines = [
        "CV method suggestions:",
        f"- returned: {int(context.get('returned_count') or 0)}",
        f"- candidates: {int(context.get('candidate_count') or 0)}",
    ]
    for item in suggestions[:8]:
        lines.append(
            "- "
            f"{item.get('step_type')}: {item.get('display_name') or item.get('name')} "
            f"[score={int(item.get('score') or 0)}; output={','.join(str(value) for value in list(item.get('output_kinds') or []))}]"
        )
    return "\n".join(lines)


def _looks_like_cv_result_artifacts_task(text: str) -> bool:
    normalized = _normalize_task_text(text)
    if not normalized:
        return False
    return any(
        marker in normalized
        for marker in ("artifact", "artifacts", "артефакт", "артефакты", "результ")
    ) and any(
        marker in normalized for marker in ("cv", "покажи", "show", "explain", "объяс")
    )


def _cv_snippets_answer(result: ActionResult) -> str:
    payload = result.preview_payload or result.output_payload
    if not isinstance(payload, Mapping):
        return result.message or result.error_code or "CV snippets unavailable."
    context = (
        payload.get("context_summary")
        if isinstance(payload.get("context_summary"), Mapping)
        else {}
    )
    snippets = [
        item
        for item in list(payload.get("snippets") or [])
        if isinstance(item, Mapping)
    ]
    lines = [
        "Processing graph snippets:",
        f"- matched: {int(context.get('matched_count') or 0)}",
        f"- total: {int(context.get('total_count') or 0)}",
    ]
    for item in snippets[:8]:
        lines.append(
            "- "
            f"{item.get('snippet_id')}: {item.get('title')} "
            f"[{item.get('category')}; output={item.get('output_kind')}]"
        )
    if len(snippets) > 8:
        lines.append(f"- more: {len(snippets) - 8}")
    return "\n".join(lines)


def _cv_method_answer(result: ActionResult) -> str:
    payload = result.preview_payload or result.output_payload
    summary = payload.get("method_summary") if isinstance(payload, dict) else {}
    if not isinstance(summary, dict):
        return result.message or "CV method snapshot is unavailable."
    return (
        translate(
            "AgentMessages",
            "Текущий CV метод:\n"
            "- method: {method}\n"
            "- ui_mode: {ui_mode}\n"
            "- params: {params_count}",
        ).format(
            method=summary.get('method') or 'unknown',
            ui_mode=summary.get('ui_mode') or summary.get('mode') or 'unknown',
            params_count=int(summary.get('params_count') or 0),
        )
    )


def _cv_result_artifacts_answer(result: ActionResult) -> str:
    payload = result.preview_payload or result.output_payload
    if not isinstance(payload, Mapping):
        return result.message or result.error_code or "CV result artifacts unavailable."
    outputs = (
        payload.get("outputs") if isinstance(payload.get("outputs"), Mapping) else {}
    )
    context = (
        payload.get("context_summary")
        if isinstance(payload.get("context_summary"), Mapping)
        else {}
    )
    lines = [
        "CV result artifacts:",
        f"- metrics: {int(context.get('metrics_count') or 0)}",
        f"- runtime_artifacts: {int(context.get('runtime_artifact_count') or 0)}",
        f"- mask: {str(bool(outputs.get('has_mask'))).lower()}",
        f"- contours: {int(outputs.get('contours_count') or 0)}",
        f"- detections: {int(outputs.get('detections_count') or 0)}",
        f"- text_length: {int(outputs.get('text_length') or 0)}",
    ]
    artifact_rows = [
        item
        for item in list(payload.get("runtime_artifacts") or [])
        if isinstance(item, Mapping)
    ]
    if artifact_rows:
        lines.append(
            "- artifact_keys: "
            + ", ".join(str(item.get("key") or "") for item in artifact_rows[:8])
        )
    return "\n".join(lines)


def _looks_like_cv_apply_param_patch_task(text: str) -> bool:
    normalized = _normalize_task_text(text)
    if not normalized:
        return False
    return any(
        marker in normalized
        for marker in (
            "patch",
            "param patch",
            "параметр",
            "params",
            "apply patch",
            "измени",
        )
    )


def _parse_cv_list_snippets_payload(text: str) -> dict[str, Any]:
    raw = str(text or "").strip()
    normalized = raw.lower()
    payload: dict[str, Any] = {}
    for marker in ("query=", "search=", "find="):
        index = normalized.find(marker)
        if index >= 0:
            payload["query"] = raw[index + len(marker) :].strip(" ,`\"'")
            return payload
    for marker in ("category=", "категория="):
        index = normalized.find(marker)
        if index >= 0:
            payload["category"] = raw[index + len(marker) :].strip(" ,`\"'")
            return payload
    for marker in ("output=", "output_kind=", "выход="):
        index = normalized.find(marker)
        if index >= 0:
            payload["output_kind"] = raw[index + len(marker) :].strip(" ,`\"'")
            return payload
    for marker in ("snippets for ", "snippet for ", "snippets ", "snippet "):
        index = normalized.find(marker)
        if index >= 0:
            tail = raw[index + len(marker) :].strip(" ,`\"'")
            if tail and tail.lower() not in {"list", "show", "search", "available"}:
                payload["query"] = tail
            break
    return payload


def _parse_cv_patch_pipeline_spec_payload(text: str) -> dict[str, Any] | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    normalized = raw.replace("=>", "->").replace("→", "->")
    lowered = normalized.lower()
    append_index = lowered.find(" append ")
    if append_index >= 0:
        tail = normalized[append_index + len(" append ") :].strip()
        draft = _parse_cv_pipeline_draft_payload(f"pipeline draft {tail}")
        if draft is not None:
            return {"operations": [{"op": "append", "steps": list(draft["steps"])}]}
        single = tail.strip(" ,")
        if not single:
            return None
        return {"operations": [{"op": "append", "steps": [single]}]}
    remove_index = lowered.find(" remove ")
    if remove_index >= 0:
        tail = normalized[remove_index + len(" remove ") :].strip(" ,")
        if not tail:
            return None
        return {"operations": [{"op": "remove_type", "step": tail}]}
    return None


def _parse_cv_pipeline_draft_payload(text: str) -> dict[str, Any] | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    normalized = raw.replace("=>", "->").replace("→", "->")
    if "->" not in normalized:
        return None
    steps = [
        segment.strip(" `\"'")
        for segment in normalized.split("->")
        if segment.strip(" `\"'")
    ]
    cleaned: list[str] = []
    for index, step in enumerate(steps):
        value = step
        if index == 0:
            for marker in (
                "create cv pipeline draft",
                "create cv pipeline",
                "create pipeline draft",
                "create pipeline",
                "cv pipeline draft",
                "pipeline draft",
                "создай cv pipeline draft",
                "создай cv pipeline",
                "создай pipeline draft",
                "создай pipeline",
                "черновик pipeline",
            ):
                lowered = value.lower()
                marker_index = lowered.find(marker)
                if marker_index >= 0:
                    value = value[marker_index + len(marker) :].strip()
                    break
        value = value.strip(" ,")
        if value:
            cleaned.append(value)
    if not cleaned:
        return None
    return {"steps": cleaned}


def _looks_like_cv_state_explain_task(text: str) -> bool:
    normalized = _normalize_task_text(text)
    if not normalized:
        return False
    return any(
        marker in normalized
        for marker in (
            "объяс",
            "поясн",
            "состоя",
            "статус",
            "что сейчас",
            "текущее cv",
            "current state",
            "explain",
            "status",
            "snapshot",
        )
    )


def _parse_cv_edge_payload_id(text: str) -> str:
    normalized = str(text or "").strip()
    lowered = normalized.lower()
    for marker in ("edge payload ", "payload edge "):
        index = lowered.find(marker)
        if index >= 0:
            return normalized[index + len(marker) :].strip(" ,`\"'")
    return ""


def _looks_like_cv_create_pipeline_draft_task(text: str) -> bool:
    normalized = _normalize_task_text(text)
    if not normalized:
        return False
    return any(marker in normalized for marker in ("pipeline", "пайп")) and any(
        marker in normalized
        for marker in ("draft", "чернов", "создай", "build", "compose", "create")
    )


def _looks_like_cv_compare_methods_task(text: str) -> bool:
    normalized = _normalize_task_text(text)
    if not normalized:
        return False
    return any(marker in normalized for marker in ("compare", "сравн")) and any(
        marker in normalized for marker in ("method", "cv", "метод")
    )


def _looks_like_cv_preview_auto_tune_task(text: str) -> bool:
    normalized = _normalize_task_text(text)
    if not normalized:
        return False
    explicit_auto_tune = any(
        marker in normalized
        for marker in (
            "auto tune",
            "autotune",
            "auto-tune",
            "автоподбор",
            "автонастрой",
        )
    )
    natural_tune = any(
        marker in normalized
        for marker in ("tune", "подбери", "настрой", "подстро", "подобрать")
    ) and any(
        marker in normalized
        for marker in ("param", "params", "параметр", "method", "метод")
    )
    return (explicit_auto_tune or natural_tune) and any(
        marker in normalized
        for marker in ("cv", "method", "метод", "параметр", "params")
    )


def _cv_method_comparison_answer(result: ActionResult) -> str:
    payload = result.preview_payload or result.output_payload
    if not isinstance(payload, Mapping):
        return (
            result.message or result.error_code or "CV method comparison unavailable."
        )
    methods = [
        item for item in list(payload.get("methods") or []) if isinstance(item, Mapping)
    ]
    context = (
        payload.get("context_summary")
        if isinstance(payload.get("context_summary"), Mapping)
        else {}
    )
    lines = [
        "CV method comparison:",
        f"- methods: {int(context.get('resolved_count') or 0)}",
        f"- shared_outputs: {', '.join(str(item) for item in list(context.get('shared_output_kinds') or [])) or 'none'}",
    ]
    for item in methods:
        lines.append(
            "- "
            f"{item.get('step_type')}: family={item.get('family')}; "
            f"inputs={','.join(str(value) for value in list(item.get('input_kinds') or [])) or 'none'}; "
            f"outputs={','.join(str(value) for value in list(item.get('output_kinds') or [])) or 'none'}"
        )
    return "\n".join(lines)


def _looks_like_cv_method_explain_task(text: str) -> bool:
    normalized = _normalize_task_text(text)
    if not normalized:
        return False
    return any(
        marker in normalized for marker in ("method", "метод", "algo", "алго")
    ) and any(
        marker in normalized
        for marker in ("объяс", "поясн", "состоя", "status", "current", "текущ")
    )


def _looks_like_cv_graph_validation_task(text: str) -> bool:
    normalized = _normalize_task_text(text)
    if not normalized:
        return False
    return any(
        marker in normalized for marker in ("graph", "node", "граф", "нод", "узл")
    ) and any(
        marker in normalized
        for marker in ("validate", "validation", "проверь", "валид", "ошиб", "issues")
    )


def _cv_runtime_trace_answer(result: ActionResult) -> str:
    payload = result.preview_payload or result.output_payload
    summary = payload.get("runtime_trace_summary") if isinstance(payload, dict) else {}
    if not isinstance(summary, dict):
        return result.message or "CV execution trace summary is unavailable."
    steps = list(summary.get("last_steps") or [])
    lines = [translate("AgentMessages", "Сводка трассы выполнения CV:")]
    lines.append(f"- runtime: {summary.get('runtime_kind') or 'unknown'}")
    lines.append(f"- trace_len: {int(summary.get('trace_len') or 0)}")
    lines.append(f"- warning_steps: {int(summary.get('warning_steps') or 0)}")
    lines.append(f"- issue_steps: {int(summary.get('issue_steps') or 0)}")
    lines.append(f"- total_ms: {summary.get('total_ms') or 0}")
    if steps:
        last = steps[-1] if isinstance(steps[-1], Mapping) else {}
        lines.append(
            f"- last_step: {last.get('title') or last.get('type') or 'unknown'} [{last.get('status') or 'unknown'}]"
        )
    return "\n".join(lines)


def _looks_like_cv_insert_snippet_task(text: str) -> bool:
    normalized = _normalize_task_text(text)
    if not normalized:
        return False
    return "snippet" in normalized and any(
        marker in normalized for marker in ("insert", "add", "paste", "встав", "добав")
    )


def _looks_like_cv_suggest_method_task(text: str) -> bool:
    normalized = _normalize_task_text(text)
    if not normalized:
        return False
    if any(
        marker in normalized for marker in ("param", "params", "параметр")
    ) and not any(marker in normalized for marker in ("method", "метод")):
        return False
    return any(
        marker in normalized
        for marker in ("suggest", "recommend", "подбери", "посовет", "предлож")
    ) and any(marker in normalized for marker in ("method", "метод"))


def _parse_cv_preview_auto_tune_payload(text: str) -> dict[str, Any]:
    raw = str(text or "").strip()
    normalized = _normalize_task_text(raw)
    payload: dict[str, Any] = {}
    if any(
        marker in normalized
        for marker in (
            "delegate",
            "choose algorithm",
            "select algorithm",
            "выбери алгоритм",
            "подбери алгоритм",
            "выбери метод",
            "подбери метод",
        )
    ):
        payload["delegate_algorithm"] = True
    for token in raw.replace(",", " ").split():
        if "=" not in token:
            continue
        key, value = token.split("=", 1)
        key = key.strip().strip("\"'`").lower()
        value = value.strip().strip("\"'`")
        if key == "mode" and value:
            payload["mode"] = value
        elif key in {"goal", "user_goal"} and value:
            payload["user_goal"] = value
        elif key in {"delegate", "delegate_algorithm"}:
            payload["delegate_algorithm"] = value.lower() in {"1", "true", "yes", "on"}
    quoted = _extract_quoted_values(raw)
    if quoted and "user_goal" not in payload:
        payload["user_goal"] = quoted[0]
    return payload


def _parse_cv_insert_snippet_payload(text: str) -> dict[str, Any] | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    normalized = raw.replace(":", " ")
    lowered = normalized.lower()
    markers = (
        "insert cv snippet",
        "insert snippet",
        "add cv snippet",
        "add snippet",
        "paste cv snippet",
        "paste snippet",
        "вставь cv snippet",
        "вставь snippet",
        "вставить cv snippet",
        "вставить snippet",
        "добавь cv snippet",
        "добавь snippet",
    )
    tail = ""
    for marker in markers:
        index = lowered.find(marker)
        if index >= 0:
            tail = normalized[index + len(marker) :].strip(" ,`\"'")
            break
    if not tail:
        return None
    snippet_id = tail.split()[0].strip(" ,`\"'")
    if not snippet_id:
        return None
    return {"snippet_id": snippet_id}


def _looks_like_cv_runtime_trace_task(text: str) -> bool:
    normalized = _normalize_task_text(text)
    if not normalized:
        return False
    return any(
        marker in normalized
        for marker in ("trace", "runtime", "трасс", "рантайм", "debug", "лог")
    ) and any(
        marker in normalized
        for marker in ("summar", "summary", "покажи", "свод", "объяс", "explain")
    )


def _looks_like_cv_list_snippets_task(text: str) -> bool:
    normalized = _normalize_task_text(text)
    if not normalized:
        return False
    if "snippet" not in normalized:
        return False
    if any(
        marker in normalized for marker in ("insert", "add", "paste", "встав", "добав")
    ):
        return False
    return any(
        marker in normalized
        for marker in (
            "list",
            "show",
            "search",
            "find",
            "available",
            "покажи",
            "найди",
            "список",
            "доступ",
        )
    )


def _cv_payload_answer(result: ActionResult) -> str:
    payload = result.preview_payload or result.output_payload
    if not isinstance(payload, Mapping):
        return result.message or result.error_code or "CV payload unavailable."
    text = str(payload.get("payload_text") or "").strip()
    if text:
        return text
    return result.message or result.error_code or "CV payload unavailable."


def _looks_like_cv_save_snippet_task(text: str) -> bool:
    normalized = _normalize_task_text(text)
    if not normalized or "snippet" not in normalized:
        return False
    if any(
        marker in normalized for marker in ("insert", "add", "paste", "встав", "добав")
    ):
        return False
    if any(
        marker in normalized
        for marker in ("list", "show", "search", "find", "покажи", "найди", "список")
    ):
        return False
    return any(
        marker in normalized
        for marker in ("save", "store", "export", "сохран", "запиши")
    )


def _is_cv_cross_mode_param_patch_payload(
    text: str,
    payload: Mapping[str, Any],
) -> bool:
    requested_mode = str(payload.get("mode") or "").strip()
    if not requested_mode:
        return False
    raw_text = str(text or "")
    normalized = _normalize_task_text(text)
    return bool(requested_mode) and (
        "mode=" in raw_text.lower()
        or any(
            marker in normalized
            for marker in ("cross mode", "switch mode", "переключ", "другой метод")
        )
    )


def _looks_like_cv_create_graph_draft_task(text: str) -> bool:
    normalized = _normalize_task_text(text)
    if not normalized:
        return False
    return any(marker in normalized for marker in ("graph", "граф")) and any(
        marker in normalized
        for marker in ("draft", "чернов", "создай", "build", "compose", "create")
    )


def _looks_like_cv_patch_pipeline_spec_task(text: str) -> bool:
    normalized = _normalize_task_text(text)
    if not normalized:
        return False
    return any(
        marker in normalized for marker in ("patch", "патч", "измени", "update")
    ) and any(marker in normalized for marker in ("pipeline", "пайп"))


def _cv_pipeline_validation_answer(result: ActionResult) -> str:
    payload = result.preview_payload or result.output_payload
    summary = payload.get("pipeline_validation") if isinstance(payload, dict) else {}
    if not isinstance(summary, dict):
        return result.message or "CV pipeline validation is unavailable."
    errors = list(summary.get("errors") or [])
    warnings = list(summary.get("warnings") or [])
    lines = [translate("AgentMessages", "Проверка CV pipeline:")]
    lines.append(f"- status: {summary.get('status') or 'unknown'}")
    lines.append(
        f"- steps: {int(summary.get('steps_enabled') or 0)}/{int(summary.get('steps_total') or 0)}"
    )
    lines.append(f"- invalid_steps: {int(summary.get('invalid_steps') or 0)}")
    lines.append(f"- warning_steps: {int(summary.get('warning_steps') or 0)}")
    if errors:
        lines.append(f"- first_error: {errors[0]}")
    if warnings:
        lines.append(f"- first_warning: {warnings[0]}")
    return "\n".join(lines)


def _looks_like_cv_pipeline_explain_task(text: str) -> bool:
    normalized = _normalize_task_text(text)
    if not normalized:
        return False
    return any(
        marker in normalized for marker in ("pipeline", "graph", "пайп", "граф")
    ) and any(
        marker in normalized
        for marker in ("объяс", "поясн", "состоя", "status", "current", "текущ")
    )


def _parse_cv_export_repro_bundle_root(text: str) -> str:
    quoted = _extract_quoted_values(str(text or ""))
    return str(quoted[0]).strip() if quoted else ""


def _parse_cv_graph_draft_payload(text: str) -> dict[str, Any] | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    normalized = raw.replace("=>", "->").replace("→", "->")
    if "->" not in normalized:
        return None
    nodes = [
        segment.strip(" `\"'")
        for segment in normalized.split("->")
        if segment.strip(" `\"'")
    ]
    cleaned: list[str] = []
    for index, node in enumerate(nodes):
        value = node
        if index == 0:
            for marker in (
                "create cv graph draft",
                "create graph draft",
                "cv graph draft",
                "graph draft",
                "создай cv graph draft",
                "создай graph draft",
                "черновик graph",
                "черновик граф",
            ):
                lowered = value.lower()
                marker_index = lowered.find(marker)
                if marker_index >= 0:
                    value = value[marker_index + len(marker) :].strip()
                    break
        value = value.strip(" ,")
        if value:
            cleaned.append(value)
    if not cleaned:
        return None
    return {"nodes": cleaned, "auto_connect": True}


def _parse_cv_param_patch_payload(text: str) -> dict[str, Any] | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    json_payload = _parse_cv_param_patch_json_payload(raw)
    if json_payload is not None:
        return json_payload
    patch: dict[str, Any] = {}
    mode = ""
    for token in raw.replace(",", " ").split():
        separator = "=" if "=" in token else ":" if ":" in token else ""
        if not separator:
            continue
        key, value = token.split(separator, 1)
        key = str(key or "").strip().strip("\"'`")
        value = str(value or "").strip().strip("\"'`")
        if not key or not value:
            continue
        if key.lower() == "mode":
            mode = value
            continue
        patch[key] = _coerce_scalar_token(value)
    if not patch:
        return None
    result = {"patch": patch}
    if mode:
        result["mode"] = mode
    return result


def _parse_cv_param_patch_json_payload(text: str) -> dict[str, Any] | None:
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    fragment = text[start : end + 1]
    try:
        payload = json.loads(fragment)
    except Exception:
        return None
    if isinstance(payload, Mapping):
        patch = payload.get("patch")
        if isinstance(patch, Mapping):
            result = {"patch": dict(patch)}
            mode = payload.get("mode")
            if isinstance(mode, str) and mode.strip():
                result["mode"] = mode.strip()
            return result
        return {"patch": dict(payload)}
    return None


def _parse_cv_node_payload_id(text: str) -> str:
    normalized = str(text or "").strip()
    lowered = normalized.lower()
    for marker in ("node payload ", "payload node "):
        index = lowered.find(marker)
        if index >= 0:
            return normalized[index + len(marker) :].strip(" ,`\"'")
    return ""


def _cv_auto_tune_preview_answer(result: ActionResult) -> str:
    payload = result.preview_payload or result.output_payload
    if not isinstance(payload, Mapping):
        return result.message or result.error_code or "CV AutoTune preview unavailable."
    context = (
        payload.get("context_summary")
        if isinstance(payload.get("context_summary"), Mapping)
        else {}
    )
    changed_keys = list(
        context.get("changed_keys") or payload.get("changed_keys") or []
    )
    lines = [
        "CV AutoTune preview:",
        f"- mode: {context.get('mode') or payload.get('mode') or 'unknown'}",
        f"- suggested_mode: {context.get('suggested_mode') or payload.get('suggested_mode') or 'unknown'}",
        f"- changed: {int(context.get('changed_count') or len(changed_keys))}",
        f"- confidence: {float(context.get('confidence') or payload.get('confidence') or 0.0):.2f}",
    ]
    if bool(context.get("delegate_algorithm")):
        lines.append("- delegate_algorithm: true")
    if changed_keys:
        lines.append(
            "- changed_keys: " + ", ".join(str(item) for item in changed_keys[:12])
        )
    explanation = str(payload.get("explanation") or "").strip()
    if explanation:
        lines.append(f"- explanation: {explanation}")
    return "\n".join(lines)


def _cv_pipeline_answer(result: ActionResult) -> str:
    payload = result.preview_payload or result.output_payload
    summary = payload.get("pipeline_summary") if isinstance(payload, dict) else {}
    if not isinstance(summary, dict):
        return result.message or "CV pipeline snapshot is unavailable."
    return (
        translate(
            "AgentMessages",
            "Текущий CV pipeline:\n"
            "- runtime_mode: {runtime_mode}\n"
            "- linear_steps: {linear_steps}\n"
            "- enabled_steps: {enabled_linear_steps}\n"
            "- graph_nodes: {graph_nodes}\n"
            "- graph_edges: {graph_edges}",
        ).format(
            runtime_mode=summary.get('runtime_mode') or 'unknown',
            linear_steps=int(summary.get('linear_steps') or 0),
            enabled_linear_steps=int(summary.get('enabled_linear_steps') or 0),
            graph_nodes=int(summary.get('graph_nodes') or 0),
            graph_edges=int(summary.get('graph_edges') or 0),
        )
    )


def _cv_graph_validation_answer(result: ActionResult) -> str:
    payload = result.preview_payload or result.output_payload
    summary = payload.get("graph_validation") if isinstance(payload, dict) else {}
    if not isinstance(summary, dict):
        return result.message or "CV graph validation is unavailable."
    counts = (
        summary.get("finding_counts")
        if isinstance(summary.get("finding_counts"), Mapping)
        else {}
    )
    findings = list(summary.get("findings") or [])
    lines = [translate("AgentMessages", "Проверка CV graph:")]
    lines.append(f"- compatible: {str(bool(summary.get('compatible'))).lower()}")
    lines.append(f"- blockers: {int(counts.get('blocker') or 0)}")
    lines.append(f"- warnings: {int(counts.get('warning') or 0)}")
    lines.append(f"- notes: {int(counts.get('note') or 0)}")
    if findings:
        first = findings[0] if isinstance(findings[0], Mapping) else {}
        lines.append(f"- first_finding: {first.get('message') or ''}")
    return "\n".join(lines)


def _looks_like_cv_repair_graph_task(text: str) -> bool:
    normalized = _normalize_task_text(text)
    if not normalized:
        return False
    return any(
        marker in normalized for marker in ("repair", "почин", "исправ", "recover")
    ) and any(marker in normalized for marker in ("graph", "граф"))


def _cv_state_answer(result: ActionResult) -> str:
    payload = result.preview_payload or result.output_payload
    state = payload.get("cv_state") if isinstance(payload, dict) else {}
    if not isinstance(state, dict):
        return result.message or "CV state snapshot is unavailable."
    mode = state.get("mode") if isinstance(state.get("mode"), dict) else {}
    params = (
        state.get("method_params")
        if isinstance(state.get("method_params"), dict)
        else {}
    )
    pipeline = state.get("pipeline") if isinstance(state.get("pipeline"), dict) else {}
    roi = state.get("roi") if isinstance(state.get("roi"), dict) else {}
    outputs = state.get("outputs") if isinstance(state.get("outputs"), dict) else {}
    metrics = state.get("metrics") if isinstance(state.get("metrics"), dict) else {}

    method = str(mode.get("method") or params.get("mode") or "unknown")
    param_count = int(params.get("count") or 0)
    roi_state = translate("AgentMessages", "доступна") if roi.get("available") else translate("AgentMessages", "не выбрана")
    shape = roi.get("shape") if isinstance(roi.get("shape"), list) else []
    shape_text = f" shape={shape}" if shape else ""
    pipeline_available = bool(pipeline.get("available"))
    pipeline_text = (
        (
            f"{pipeline.get('runtime_mode') or 'linear'}; "
            f"steps={int(pipeline.get('linear_steps') or 0)}; "
            f"graph_nodes={int(pipeline.get('graph_nodes') or 0)}"
        )
        if pipeline_available
        else translate("AgentMessages", "недоступен")
    )
    output_parts = []
    if outputs.get("mask"):
        output_parts.append("mask")
    contours = int(outputs.get("contours_count") or 0)
    if contours:
        output_parts.append(f"contours={contours}")
    detections = int(outputs.get("detections_count") or 0)
    if detections:
        output_parts.append(f"detections={detections}")
    if outputs.get("text"):
        output_parts.append("text")
    outputs_text = ", ".join(output_parts) if output_parts else translate(
        "AgentMessages",
        "нет готовых outputs",
    )
    metric_keys = ", ".join(str(key) for key in list(metrics)[:6]) or translate(
        "AgentMessages",
        "нет",
    )
    return (
        translate(
            "AgentMessages",
            "Текущее состояние CV:\n"
            "- метод: {method}; параметров: {param_count}\n"
            "- ROI: {roi_state}{shape_text}\n"
            "- pipeline: {pipeline_text}\n"
            "- outputs: {outputs_text}\n"
            "- metrics keys: {metric_keys}",
        ).format(
            method=method,
            param_count=param_count,
            roi_state=roi_state,
            shape_text=shape_text,
            pipeline_text=pipeline_text,
            outputs_text=outputs_text,
            metric_keys=metric_keys,
        )
    )


def _parse_cv_compare_methods_payload(text: str) -> dict[str, Any] | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    normalized = (
        raw.replace(" vs ", " ")
        .replace(" versus ", " ")
        .replace(",", " ")
        .replace(" и ", " ")
        .replace(" с ", " ")
    )
    lowered = normalized.lower()
    for marker in (
        "compare cv methods",
        "compare methods",
        "compare cv method",
        "сравни cv методы",
        "сравни методы",
    ):
        index = lowered.find(marker)
        if index >= 0:
            normalized = normalized[index + len(marker) :]
            break
    methods = [
        token.strip(" ,`\"'")
        for token in normalized.split()
        if token.strip(" ,`\"'")
        and token.strip(" ,`\"'").lower()
        not in {"cv", "method", "methods", "методы", "метод"}
    ]
    if len(methods) < 2:
        return None
    return {"methods": methods[:6]}


def _looks_like_cv_export_repro_bundle_task(text: str) -> bool:
    normalized = _normalize_task_text(text)
    if not normalized:
        return False
    return (
        any(marker in normalized for marker in ("cv", "computer vision"))
        and any(
            marker in normalized for marker in ("repro", "bundle", "бандл", "репро")
        )
        and any(
            marker in normalized
            for marker in ("export", "экспорт", "подготов", "собер")
        )
    )


def _looks_like_cv_apply_auto_tune_task(text: str) -> bool:
    normalized = _normalize_task_text(text)
    if not normalized:
        return False
    apply_marker = any(
        marker in normalized
        for marker in ("apply", "примени", "применить", "выполни", "запусти")
    )
    auto_tune_marker = any(
        marker in normalized
        for marker in (
            "auto tune",
            "autotune",
            "auto-tune",
            "автоподбор",
            "автонастрой",
        )
    )
    return apply_marker and auto_tune_marker and "cv" in normalized


def _parse_cv_save_snippet_payload(text: str) -> dict[str, Any] | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    start = raw.find("{")
    end = raw.rfind("}")
    if start >= 0 and end > start:
        try:
            payload = json.loads(raw[start : end + 1])
        except Exception:
            payload = None
        if isinstance(payload, Mapping):
            result = {
                key: value
                for key, value in dict(payload).items()
                if key
                in {
                    "snippet_id",
                    "id",
                    "title",
                    "description",
                    "keywords",
                    "snippets_dir",
                    "overwrite",
                    "node_ids",
                    "frame_ids",
                }
            }
            return (
                result
                if result.get("snippet_id") and result.get("snippets_dir")
                else None
            )

    def extract(*keys: str) -> str:
        for key in keys:
            pattern = re.compile(
                rf"(?:^|\s){re.escape(key)}=(?:\"([^\"]+)\"|'([^']+)'|(\S+))",
                re.IGNORECASE,
            )
            match = pattern.search(raw)
            if not match:
                continue
            for group in match.groups():
                if group:
                    return group.strip()
        return ""

    snippet_id = extract("snippet_id", "id")
    snippets_dir = extract("snippets_dir", "dir")
    if not snippet_id or not snippets_dir:
        return None
    title = extract("title")
    description = extract("description")
    overwrite_raw = extract("overwrite")
    keywords_raw = extract("keywords")
    payload: dict[str, Any] = {
        "snippet_id": snippet_id,
        "snippets_dir": snippets_dir,
    }
    if title:
        payload["title"] = title
    if description:
        payload["description"] = description
    if keywords_raw:
        payload["keywords"] = [
            item.strip() for item in keywords_raw.split(",") if item.strip()
        ]
    if overwrite_raw:
        payload["overwrite"] = _coerce_scalar_token(overwrite_raw) is True
    return payload


def _parse_cv_suggest_method_payload(text: str) -> dict[str, Any]:
    raw = str(text or "").strip()
    normalized = raw.lower()
    payload: dict[str, Any] = {}
    for key, aliases in {
        "query": ("query=", "search=", "for=", "задача="),
        "output_kind": ("output=", "output_kind=", "выход="),
        "family": ("family=", "семейство="),
        "previous_step_type": ("after=", "previous=", "после="),
    }.items():
        for marker in aliases:
            index = normalized.find(marker)
            if index >= 0:
                payload[key] = raw[index + len(marker) :].split()[0].strip(" ,`\"'")
                break
        if key in payload:
            continue
    if "query" not in payload:
        for marker in ("method for ", "cv method for ", "метод для "):
            index = normalized.find(marker)
            if index >= 0:
                tail = raw[index + len(marker) :].strip(" ,`\"'")
                if tail:
                    payload["query"] = tail
                break
    return payload


def _parse_cv_patch_graph_spec_payload(text: str) -> dict[str, Any] | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    if ";" in raw:
        operations: list[dict[str, Any]] = []
        for index, segment in enumerate(raw.split(";")):
            part = segment.strip()
            if not part:
                return None
            if index > 0 and "graph" not in part.lower():
                part = f"patch cv graph {part}"
            parsed = _parse_cv_patch_graph_spec_payload(part)
            if parsed is None:
                return None
            segment_operations = parsed.get("operations")
            if not isinstance(segment_operations, list) or len(segment_operations) != 1:
                return None
            operation = segment_operations[0]
            if not isinstance(operation, Mapping):
                return None
            operations.append(dict(operation))
        return {"operations": operations}
    normalized = raw.replace("=>", "->").replace("→", "->")
    lowered = normalized.lower()
    if " auto layout" in lowered or " autolayout" in lowered:
        return {"operations": [{"op": "auto_layout"}]}
    insert_index = lowered.find(" insert ")
    if insert_index >= 0:
        tail = normalized[insert_index + len(" insert ") :].strip(" ,")
        insert_payload = _parse_cv_graph_insert_operation(tail)
        if insert_payload is None:
            return None
        return {"operations": [insert_payload]}
    disconnect_index = lowered.find(" disconnect ")
    if disconnect_index >= 0:
        tail = normalized[disconnect_index + len(" disconnect ") :].strip(" ,")
        if not tail:
            return None
        if "->" in tail:
            disconnect_payload = _parse_cv_graph_disconnect_operation(tail)
            if disconnect_payload is None:
                return None
            return {"operations": [disconnect_payload]}
        edge_id = tail
        for prefix in ("edge ", "edge_id ", "edge_id=", "id ", "id="):
            if edge_id.lower().startswith(prefix):
                edge_id = edge_id[len(prefix) :].strip(" ,")
                break
        if not edge_id:
            return None
        return {"operations": [{"op": "disconnect_edge", "edge_id": edge_id}]}
    connect_index = lowered.find(" connect ")
    if connect_index >= 0:
        tail = normalized[connect_index + len(" connect ") :].strip(" ,")
        connect_payload = _parse_cv_graph_connect_operation(tail)
        if connect_payload is None:
            return None
        return {"operations": [connect_payload]}
    move_index = lowered.find(" move ")
    if move_index >= 0:
        tail = normalized[move_index + len(" move ") :].strip(" ,")
        move_payload = _parse_cv_graph_move_operation(tail)
        if move_payload is None:
            return None
        return {"operations": [move_payload]}
    update_index = lowered.find(" update ")
    if update_index >= 0:
        tail = normalized[update_index + len(" update ") :].strip(" ,")
        update_payload = _parse_cv_graph_update_operation(tail)
        if update_payload is None:
            return None
        return {"operations": [update_payload]}
    add_index = lowered.find(" add ")
    if add_index < 0:
        add_index = lowered.find(" append ")
    if add_index >= 0:
        marker = " add " if lowered.find(" add ") >= 0 else " append "
        tail = normalized[add_index + len(marker) :].strip(" ,")
        if not tail:
            return None
        alias = ""
        alias_index = tail.lower().rfind(" as ")
        if alias_index >= 0:
            alias = tail[alias_index + len(" as ") :].strip(" ,`\"'")
            tail = tail[:alias_index].strip(" ,`\"'")
            if not alias or not tail:
                return None
        operation = {"op": "add_node", "node_type": tail}
        if alias:
            operation["as"] = alias
        return {"operations": [operation]}
    remove_index = lowered.find(" remove ")
    if remove_index >= 0:
        tail = normalized[remove_index + len(" remove ") :].strip(" ,")
        if not tail:
            return None
        if tail.lower().startswith("node "):
            node_tail = tail[len("node ") :].strip()
            reconnect = False
            if node_tail.lower().endswith(" reconnect"):
                node_tail = node_tail[: -len(" reconnect")].strip()
                reconnect = True
            if not node_tail:
                return None
            return {
                "operations": [
                    {
                        "op": "remove_node",
                        "node_id": node_tail.strip(" ,`\"'"),
                        "reconnect": reconnect,
                    }
                ]
            }
        return {"operations": [{"op": "remove_type", "node_type": tail}]}
    return None


def _parse_cv_graph_move_operation(text: str) -> dict[str, Any] | None:
    raw = str(text or "").strip()
    lowered = raw.lower()
    to_index = lowered.rfind(" to ")
    if to_index < 0:
        return None
    node_reference = raw[:to_index].strip(" ,`\"'")
    coordinates = raw[to_index + len(" to ") :].strip(" ()[]")
    parts = [
        part.strip() for part in coordinates.replace(",", " ").split() if part.strip()
    ]
    if not node_reference or len(parts) != 2:
        return None
    try:
        x = float(parts[0])
        y = float(parts[1])
    except Exception:
        return None
    return {
        "op": "move_node",
        "node_id": node_reference,
        "position": [x, y],
    }


def _parse_cv_graph_disconnect_operation(text: str) -> dict[str, Any] | None:
    connect_payload = _parse_cv_graph_connect_operation(text)
    if connect_payload is None:
        return None
    return {
        "op": "disconnect_edge",
        "source_node_id": connect_payload["source_node_id"],
        "source_port_key": connect_payload["source_port_key"],
        "target_node_id": connect_payload["target_node_id"],
        "target_port_key": connect_payload["target_port_key"],
    }


def _parse_cv_graph_connect_operation(text: str) -> dict[str, Any] | None:
    raw = str(text or "").strip()
    if not raw or "->" not in raw:
        return None
    left, right = raw.split("->", 1)
    source = _parse_cv_graph_endpoint(left)
    target = _parse_cv_graph_endpoint(right)
    if source is None or target is None:
        return None
    return {
        "op": "connect",
        "source_node_id": source[0],
        "source_port_key": source[1],
        "target_node_id": target[0],
        "target_port_key": target[1],
    }


def _parse_cv_graph_endpoint(text: str) -> tuple[str, str] | None:
    raw = str(text or "").strip(" ,`\"'")
    if not raw:
        return None
    separator = ":" if ":" in raw else "." if "." in raw else ""
    if not separator:
        return None
    node_id, port_key = raw.split(separator, 1)
    node_id = node_id.strip(" ,`\"'")
    port_key = port_key.strip(" ,`\"'")
    if not node_id or not port_key:
        return None
    return node_id, port_key


def _parse_cv_graph_update_operation(text: str) -> dict[str, Any] | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    lowered = raw.lower()
    title_index = lowered.find(" title ")
    enabled_index = lowered.find(" enabled ")
    params_index = lowered.find(" params ")
    marker_indexes = [
        index for index in (title_index, enabled_index, params_index) if index >= 0
    ]
    if not marker_indexes:
        return None
    marker_index = min(marker_indexes)
    node_id = raw[:marker_index].strip(" ,`\"'")
    if not node_id:
        return None
    if marker_index == title_index:
        title = raw[title_index + len(" title ") :].strip(" ,`\"'")
        if not title:
            return None
        return {"op": "update_node", "node_id": node_id, "title": title}
    if marker_index == params_index:
        params_text = raw[params_index + len(" params ") :].strip()
        parsed = _parse_cv_param_patch_payload(params_text)
        if parsed is None:
            return None
        return {"op": "update_node", "node_id": node_id, "params": parsed["patch"]}
    value = raw[enabled_index + len(" enabled ") :].strip(" ,`\"'").lower()
    if value in {"true", "yes", "on", "1"}:
        return {"op": "update_node", "node_id": node_id, "enabled": True}
    if value in {"false", "no", "off", "0"}:
        return {"op": "update_node", "node_id": node_id, "enabled": False}
    return None


def _parse_cv_graph_insert_operation(text: str) -> dict[str, Any] | None:
    raw = str(text or "").strip()
    lowered = raw.lower()
    between_index = lowered.find(" between ")
    if between_index < 0:
        return None
    node_type = raw[:between_index].strip(" ,`\"'")
    alias = ""
    alias_index = node_type.lower().rfind(" as ")
    if alias_index >= 0:
        alias = node_type[alias_index + len(" as ") :].strip(" ,`\"'")
        node_type = node_type[:alias_index].strip(" ,`\"'")
    endpoints = raw[between_index + len(" between ") :].strip()
    edge_payload = _parse_cv_graph_connect_operation(endpoints)
    if not node_type or edge_payload is None:
        return None
    operation = {
        "op": "insert_node",
        "node_type": node_type,
        "source_node_id": edge_payload["source_node_id"],
        "source_port_key": edge_payload["source_port_key"],
        "target_node_id": edge_payload["target_node_id"],
        "target_port_key": edge_payload["target_port_key"],
    }
    if alias:
        operation["as"] = alias
    return operation


def _looks_like_cv_patch_graph_spec_task(text: str) -> bool:
    normalized = _normalize_task_text(text)
    if not normalized:
        return False
    return any(
        marker in normalized for marker in ("patch", "патч", "измени", "update")
    ) and any(marker in normalized for marker in ("graph", "граф"))


def _looks_like_cv_pipeline_validate_task(text: str) -> bool:
    normalized = _normalize_task_text(text)
    if not normalized:
        return False
    return any(marker in normalized for marker in ("pipeline", "пайп")) and any(
        marker in normalized
        for marker in ("validate", "validation", "проверь", "валид", "ошиб", "issues")
    )
