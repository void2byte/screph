"""Renderer backpressure tests without starting QtWebEngine or a shell."""

from __future__ import annotations

from collections import deque

import pytest
from PySide6.QtWidgets import QApplication, QWidget

from ide_interaction.codegen.terminal.view import TerminalView


_APP = QApplication.instance() or QApplication([])


class _Signal:
    def __init__(self):
        self.values = []

    def emit(self, *args):
        self.values.append(args)


class _Bridge:
    def __init__(self):
        self.output_chunk = _Signal()
        self.clear_requested = _Signal()


def _renderer_without_webengine(ready=False):
    view = TerminalView.__new__(TerminalView)
    QWidget.__init__(view)
    view._closed = False
    view._ready = ready
    view._pending = deque()
    view._pending_bytes = 0
    view._inflight = None
    view._discarded_bytes = 0
    view._clear_pending = False
    view._bridge = _Bridge()
    return view


def test_pre_ready_output_bound_is_atomic_in_utf8_bytes():
    view = _renderer_without_webengine()
    view.write_output("é" * (256 * 1024 // 2))
    assert view._pending_bytes == 256 * 1024
    before = len(view._pending)

    with pytest.raises(BufferError):
        view.write_output("é")

    assert view._pending_bytes == 256 * 1024
    assert len(view._pending) == before


def test_output_is_serialized_and_acknowledged_only_after_renderer_callback():
    view = _renderer_without_webengine(ready=True)
    consumed = []
    view.output_consumed.connect(consumed.append)
    view.write_output("é" * 9000)

    first_text, first_bytes = view._bridge.output_chunk.values[0]
    assert len(first_text.encode("utf-8")) == first_bytes == 16 * 1024
    assert len(view._bridge.output_chunk.values) == 1
    assert consumed == []

    view._on_output_consumed(first_bytes - 1)
    assert consumed == []
    view._on_output_consumed(first_bytes)
    assert consumed == [first_bytes]
    assert len(view._bridge.output_chunk.values) == 2

    _, last_bytes = view._bridge.output_chunk.values[1]
    view._on_output_consumed(last_bytes)
    assert consumed == [first_bytes, last_bytes]


def test_clear_acknowledges_discarded_queue_after_inflight_write():
    view = _renderer_without_webengine(ready=True)
    consumed = []
    view.output_consumed.connect(consumed.append)
    view.write_output("a" * 17000)
    assert len(view._bridge.output_chunk.values) == 1

    view.clear()
    assert consumed == []
    assert len(view._pending) == 0
    assert view._bridge.clear_requested.values == []

    view._on_output_consumed(16 * 1024)
    assert consumed == [16 * 1024, 17000 - 16 * 1024]
    assert view._bridge.clear_requested.values == [()]
    assert len(view._bridge.output_chunk.values) == 1
