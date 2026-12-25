import logging
from types import SimpleNamespace

from screen_selector.cv.pipeline.method_graph_ui.host_widget_parts import runtime_tools
from screen_selector.cv.pipeline.method_graph_ui.host_widget_parts.runtime_tools import MethodFlowRuntimeMethods


class _ButtonStub:
    def __init__(self) -> None:
        self.enabled = None

    def setEnabled(self, value: bool) -> None:
        self.enabled = bool(value)


class _LabelStub:
    def __init__(self) -> None:
        self.text = ""

    def setText(self, value: str) -> None:
        self.text = str(value)


def test_refresh_runtime_step_controls_ignores_missing_pinned_jump_index(caplog, monkeypatch):
    host = SimpleNamespace(
        _panel=object(),
        _runtime_step_index=None,
        _pinned_runtime_step={"step_index": None},
        _runtime_snapshot=lambda: SimpleNamespace(trace=[{"title": "step one"}]),
        _normalize_runtime_step_index=lambda snapshot, step_index: None
        if step_index is None
        else max(0, min(int(step_index), len(list(snapshot.trace or [])) - 1)),
        _refresh_runtime_scrubber=lambda trace, normalized: None,
        runtime_step_first_btn=_ButtonStub(),
        runtime_step_prev_btn=_ButtonStub(),
        runtime_step_next_btn=_ButtonStub(),
        runtime_step_method_btn=_ButtonStub(),
        runtime_step_control_btn=_ButtonStub(),
        runtime_step_warn_btn=_ButtonStub(),
        runtime_step_error_btn=_ButtonStub(),
        runtime_step_full_btn=_ButtonStub(),
        runtime_step_pin_btn=_ButtonStub(),
        runtime_step_clear_pin_btn=_ButtonStub(),
        runtime_step_jump_btn=_ButtonStub(),
        runtime_step_label=_LabelStub(),
        tr=lambda text: text,
    )
    monkeypatch.setattr(
        runtime_tools,
        "find_next_runtime_trace_step",
        lambda *_args, **_kwargs: None,
    )

    with caplog.at_level(logging.DEBUG, logger=runtime_tools.logger.name):
        MethodFlowRuntimeMethods._refresh_runtime_step_controls(host)

    assert host.runtime_step_jump_btn.enabled is False
    assert "failed to normalize jump target index" not in caplog.text

