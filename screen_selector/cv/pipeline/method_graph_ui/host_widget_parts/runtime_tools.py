from __future__ import annotations

import logging


from ..runtime_debug import (
    build_runtime_step_summary_text,
    build_runtime_summary_text,
    get_last_method_flow_runtime_snapshot,
    get_runtime_step_bundle,
)
from ..runtime_diff import build_runtime_step_diff_text, find_next_runtime_trace_step
from PySide6.QtCore import QCoreApplication, QSignalBlocker

logger = logging.getLogger(__name__)


def _coerce_optional_int(
    value: object,
    *,
    log_label: str,
    fallback: int | None = None,
) -> int | None:
    if value is None or value == "":
        return fallback
    try:
        return int(value)
    except Exception as exc:
        logger.debug(
            "Method-flow runtime tools: failed to normalize %s",
            log_label,
            exc_info=exc,
        )
        return fallback


class MethodFlowRuntimeMethods:
    """Methods composed explicitly into the processing-graph host."""
    def _runtime_snapshot(self):
        return get_last_method_flow_runtime_snapshot(self._panel)


    def _schedule_runtime_ui_refresh(self, *, immediate: bool = False) -> None:
        self._runtime_refresh_pending = True
        timer = getattr(self, "_runtime_ui_refresh_timer", None)
        if immediate:
            if timer is not None and timer.isActive():
                timer.stop()
            self._flush_runtime_ui_refresh()
            return
        if timer is None:
            self._flush_runtime_ui_refresh()
            return
        if self.isVisible() and not timer.isActive():
            timer.start()


    def _flush_runtime_ui_refresh(self) -> None:
        if not bool(getattr(self, "_runtime_refresh_pending", False)):
            return
        if not self.isVisible():
            return
        graph_view = getattr(self, "graph_view", None)
        has_active_interaction = getattr(graph_view, "has_active_interaction", None)
        if callable(has_active_interaction) and bool(has_active_interaction()):
            timer = getattr(self, "_runtime_ui_refresh_timer", None)
            if timer is not None and not timer.isActive():
                timer.start()
            return
        self._runtime_refresh_pending = False
        refresh_results = bool(getattr(self, "_runtime_result_refresh_pending", False))
        self._runtime_result_refresh_pending = False
        self._refresh_result_previews_from_snapshot(force=refresh_results)
        self._refresh_runtime_debug()
        self._refresh_selected_node_details()
        self._refresh_pinned_inspector()
        self._refresh_pinned_actions()
        self._refresh_state_label()


    def _refresh_result_previews_from_snapshot(self, *, force: bool = False) -> None:
        """Publish a newly selected graph execution trace without replacing a stale view."""

        previews = getattr(self, "result_previews", None)
        if previews is None:
            return
        snapshot = self._runtime_snapshot()
        trace = list(getattr(snapshot, "trace", []) or []) if snapshot is not None else []
        token = (
            id(getattr(snapshot, "frame", None)),
            tuple(id(entry) for entry in trace),
        ) if snapshot is not None else None
        if not force and token == getattr(self, "_result_previews_runtime_token", None):
            return
        self._result_previews_runtime_token = token
        if not trace:
            previews.clear()
            return
        previews.set_trace(trace, publication=snapshot.result_publication)
        previews.mark_stale(False)
        for browser in (self.payload_browser, self.pinned_payload_browser):
            browser.mark_stale(False)
        self._sync_result_preview_selection()


    def _mark_result_previews_stale(self, stale: bool = True) -> None:
        previews = getattr(self, "result_previews", None)
        if previews is not None:
            previews.mark_stale(bool(stale))
        for name in ("payload_browser", "pinned_payload_browser"):
            browser = getattr(self, name, None)
            if browser is not None:
                browser.mark_stale(bool(stale))


    def _refresh_runtime_scrubber(self, trace: list[dict], normalized_index: int | None) -> None:
        has_trace = bool(trace)
        with QSignalBlocker(self.runtime_step_scrubber):
            if not has_trace:
                self.runtime_step_scrubber.setEnabled(False)
                self.runtime_step_scrubber.setRange(0, 0)
                self.runtime_step_scrubber.setValue(0)
                self.runtime_step_scrubber.setTickInterval(1)
                self.runtime_scrubber_value.setText(QCoreApplication.translate('MethodFlowRuntimeTools', "Полностью"))
                self.runtime_step_scrubber.setToolTip(
                    QCoreApplication.translate('MethodFlowRuntimeTools', "Сначала запустите граф обработки, чтобы прокручивать шаг выполненияи.")
                )
                return
            self.runtime_step_scrubber.setEnabled(True)
            self.runtime_step_scrubber.setRange(0, len(trace))
            slider_value = 0 if normalized_index is None else int(normalized_index) + 1
            self.runtime_step_scrubber.setValue(slider_value)
            tick_interval = 1 if len(trace) <= 12 else max(1, len(trace) // 10)
            self.runtime_step_scrubber.setTickInterval(tick_interval)

        pinned = dict(self._pinned_runtime_step or {})
        pinned_bits: list[str] = []
        pinned_index = _coerce_optional_int(
            pinned.get("step_index"),
            log_label="pinned runtime index",
        )
        pinned_trace_len = _coerce_optional_int(
            pinned.get("trace_len"),
            log_label="pinned trace length",
            fallback=len(trace),
        )
        if pinned_index is not None:
            pinned_bits.append(QCoreApplication.translate('MethodFlowRuntimeTools', "закреплён {index}/{total}").format(index=pinned_index + 1, total=pinned_trace_len))

        if normalized_index is None:
            label = QCoreApplication.translate('MethodFlowRuntimeTools', "Полностью")
        else:
            label = QCoreApplication.translate('MethodFlowRuntimeTools', "{index}/{total}").format(index=int(normalized_index) + 1, total=len(trace))
        if pinned_bits:
            label = f"{label} | {' | '.join(pinned_bits)}"
        self.runtime_scrubber_value.setText(label)
        self.runtime_step_scrubber.setToolTip(
            QCoreApplication.translate('MethodFlowRuntimeTools', "Прокручивайте трассу выполнения. 0 = полный вид, 1..{count} = конкретные шаг выполненияи.").format(
                count=len(trace)
            )
        )

    def _normalize_runtime_step_index(self, snapshot, step_index: int | None) -> int | None:
        if snapshot is None or not list(getattr(snapshot, "trace", []) or []):
            return None
        if step_index is None:
            return None
        trace_len = len(list(snapshot.trace or []))
        return max(0, min(int(step_index), trace_len - 1))


    def _visible_runtime_bundle(self) -> tuple[list[dict], list[dict], dict | None, int | None]:
        return get_runtime_step_bundle(self._runtime_snapshot(), self._runtime_step_index)


    def _refresh_runtime_step_controls(self) -> None:
        snapshot = self._runtime_snapshot()
        trace = list(getattr(snapshot, "trace", []) or []) if snapshot is not None else []
        normalized = self._normalize_runtime_step_index(snapshot, self._runtime_step_index)
        self._runtime_step_index = normalized
        pinned = dict(self._pinned_runtime_step or {})
        self._refresh_runtime_scrubber(trace, normalized)
        has_trace = bool(trace)
        self.runtime_step_first_btn.setEnabled(has_trace and normalized != 0)
        self.runtime_step_prev_btn.setEnabled(has_trace and normalized is not None and normalized > 0)
        self.runtime_step_next_btn.setEnabled(has_trace and normalized is not None and normalized < (len(trace) - 1))
        self.runtime_step_method_btn.setEnabled(
            find_next_runtime_trace_step(self._panel, current_index=normalized, target="method") is not None
        )
        self.runtime_step_control_btn.setEnabled(
            find_next_runtime_trace_step(self._panel, current_index=normalized, target="control") is not None
        )
        self.runtime_step_warn_btn.setEnabled(
            find_next_runtime_trace_step(self._panel, current_index=normalized, target="warning") is not None
        )
        self.runtime_step_error_btn.setEnabled(
            find_next_runtime_trace_step(self._panel, current_index=normalized, target="error") is not None
        )
        self.runtime_step_full_btn.setEnabled(has_trace and normalized is not None)
        self.runtime_step_pin_btn.setEnabled(has_trace and normalized is not None)
        self.runtime_step_clear_pin_btn.setEnabled(bool(pinned))
        jump_index = _coerce_optional_int(
            pinned.get("step_index"),
            log_label="jump target index",
        )
        self.runtime_step_jump_btn.setEnabled(bool(pinned) and has_trace and jump_index is not None and 0 <= jump_index < len(trace))
        if not has_trace:
            self.runtime_step_label.setText(QCoreApplication.translate('MethodFlowRuntimeTools', "Полная трасса выполнения"))
            return
        if normalized is None:
            self.runtime_step_label.setText(QCoreApplication.translate('MethodFlowRuntimeTools', "Полная трасса выполнения ({count} шагов)").format(count=len(trace)))
            return
        current = dict(trace[normalized] or {})
        title = str(current.get("title") or current.get("type") or "step")
        self.runtime_step_label.setText(QCoreApplication.translate('MethodFlowRuntimeTools', "Шаг {index}/{total}: {title}").format(index=normalized + 1, total=len(trace), title=title))

    def _set_runtime_step_index(self, step_index: int | None) -> None:
        snapshot = self._runtime_snapshot()
        self._runtime_step_index = self._normalize_runtime_step_index(snapshot, step_index)
        self._refresh_runtime_debug()
        self._refresh_runtime_step_controls()
        self._refresh_pinned_runtime_step_widgets()
        self._refresh_selected_node_details()
        self._refresh_pinned_inspector()


    def _on_runtime_scrubber_changed(self, value: int) -> None:
        snapshot = self._runtime_snapshot()
        trace = list(getattr(snapshot, "trace", []) or []) if snapshot is not None else []
        if not trace:
            return
        if int(value) <= 0:
            if self._runtime_step_index is not None:
                self._set_runtime_step_index(None)
            return
        target_index = max(0, min(int(value) - 1, len(trace) - 1))
        if self._runtime_step_index == target_index:
            return
        self._set_runtime_step_index(target_index)


    def _runtime_step_to_first(self) -> None:
        snapshot = self._runtime_snapshot()
        if snapshot is None or not list(getattr(snapshot, "trace", []) or []):
            return
        self._set_runtime_step_index(0)


    def _runtime_step_previous(self) -> None:
        snapshot = self._runtime_snapshot()
        if snapshot is None or not list(getattr(snapshot, "trace", []) or []):
            return
        current = self._normalize_runtime_step_index(snapshot, self._runtime_step_index)
        if current is None:
            current = len(list(snapshot.trace or [])) - 1
        self._set_runtime_step_index(max(current - 1, 0))


    def _runtime_step_next(self) -> None:
        snapshot = self._runtime_snapshot()
        trace = list(getattr(snapshot, "trace", []) or []) if snapshot is not None else []
        if not trace:
            return
        current = self._normalize_runtime_step_index(snapshot, self._runtime_step_index)
        if current is None:
            return
        next_index = current + 1
        if next_index >= len(trace):
            self._set_runtime_step_index(None)
            return
        self._set_runtime_step_index(next_index)


    def _runtime_step_next_method(self) -> None:
        target = find_next_runtime_trace_step(self._panel, current_index=self._runtime_step_index, target="method")
        if target is None:
            self.set_status_message(QCoreApplication.translate('MethodFlowRuntimeTools', "Нет более позднего шага схемы"))
            return
        self._set_runtime_step_index(target)


    def _runtime_step_next_control(self) -> None:
        target = find_next_runtime_trace_step(self._panel, current_index=self._runtime_step_index, target="control")
        if target is None:
            self.set_status_message(QCoreApplication.translate('MethodFlowRuntimeTools', "Нет более позднего контрольного шага"))
            return
        self._set_runtime_step_index(target)


    def _runtime_step_next_warning(self) -> None:
        target = find_next_runtime_trace_step(self._panel, current_index=self._runtime_step_index, target="warning")
        if target is None:
            self.set_status_message(QCoreApplication.translate('MethodFlowRuntimeTools', "Нет более позднего шага выполнения предупреждения"))
            return
        self._set_runtime_step_index(target)


    def _runtime_step_next_error(self) -> None:
        target = find_next_runtime_trace_step(self._panel, current_index=self._runtime_step_index, target="error")
        if target is None:
            self.set_status_message(QCoreApplication.translate('MethodFlowRuntimeTools', "Нет более позднего шага выполнения ошибки"))
            return
        self._set_runtime_step_index(target)


    def _runtime_step_full(self) -> None:
        self._set_runtime_step_index(None)

    def _refresh_runtime_debug(self) -> None:
        snapshot = get_last_method_flow_runtime_snapshot(self._panel)
        trace, edge_payloads, _current_entry, normalized_index = get_runtime_step_bundle(
            snapshot,
            self._runtime_step_index,
        )
        self._runtime_step_index = normalized_index if self._runtime_step_index is not None else None
        if self._runtime_step_index is None:
            self.runtime_debug.setPlainText(build_runtime_summary_text(self._panel))
        else:
            self.runtime_debug.setPlainText(build_runtime_step_summary_text(self._panel, self._runtime_step_index))
        self.runtime_diff.setPlainText(build_runtime_step_diff_text(self._panel, self._runtime_step_index))
        set_runtime_trace = getattr(self.graph_view, "set_runtime_trace", None)
        if callable(set_runtime_trace):
            set_runtime_trace(trace, edge_payloads)
        self._refresh_runtime_step_controls()
        self._refresh_recommended_actions()
        self._refresh_pinned_runtime_step_widgets()
        self._refresh_runtime_point_prompt_widgets()
        self._refresh_runtime_preview_widgets()
