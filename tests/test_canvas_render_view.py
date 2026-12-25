from __future__ import annotations

from threading import Thread
from types import SimpleNamespace

import pytest

from screen_selector.selector.domain.canvas_render_snapshot import (
    BorrowedCanvasRenderView,
    CanvasRenderSnapshot,
)


def test_borrowed_render_view_freezes_containers_but_exposes_later_domain_mutation() -> None:
    element = SimpleNamespace(x=4, properties={"labels": ["before"]})
    render_view = BorrowedCanvasRenderView(
        source_revision=1,
        context_revision=2,
        render_revision=3,
        elements={"element-a": element},
        view_options={"guides": ["center"]},
    )

    with pytest.raises(TypeError):
        render_view.elements["element-b"] = object()
    with pytest.raises(TypeError):
        render_view.view_options["guides"].append("edge")

    element.x = 12
    element.properties["labels"].append("after")
    assert render_view.elements["element-a"].x == 12
    assert render_view.elements["element-a"].properties["labels"] == [
        "before",
        "after",
    ]
    assert CanvasRenderSnapshot is BorrowedCanvasRenderView


def test_borrowed_render_view_rejects_worker_thread_access() -> None:
    render_view = BorrowedCanvasRenderView(
        source_revision=1,
        context_revision=1,
        render_revision=1,
    )
    errors = []

    def access_from_worker() -> None:
        try:
            render_view.render_kwargs()
        except Exception as exc:
            errors.append(exc)

    worker = Thread(target=access_from_worker)
    worker.start()
    worker.join(timeout=5)

    assert not worker.is_alive()
    assert len(errors) == 1
    assert isinstance(errors[0], RuntimeError)
    assert "thread boundary" in str(errors[0])
