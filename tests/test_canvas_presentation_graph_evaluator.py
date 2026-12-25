import pytest

from screen_selector.selector.application.canvas.presentations.cache import (CanvasPresentationCache)
from screen_selector.selector.application.canvas.presentations.graph_evaluator import (CanvasPresentationGraphEvaluator)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationFrame,
    CanvasPresentationKind,
    CanvasPresentationSpec,
)


class _Resolver:
    def __init__(self, *, fail_on=""):
        self.fail_on = fail_on
        self.calls = []

    def resolve(self, spec, *, frame_lookup):
        self.calls.append(spec.presentation_id)
        if spec.presentation_id == self.fail_on:
            raise RuntimeError("resolver failure")
        for upstream_id in spec.upstream_presentation_ids:
            assert frame_lookup(upstream_id) is not None
        return CanvasPresentationFrame(
            presentation_id=spec.presentation_id,
            kind=spec.kind,
            source_revision=spec.source_revision,
            context_revision=spec.context_revision,
            content_revision=spec.content_revision,
        )


def _graph_specs():
    source = CanvasPresentationSpec(
        presentation_id="source",
        kind=CanvasPresentationKind.SOURCE,
        label="Source",
        source_revision=3,
        context_revision=2,
    )
    derived = CanvasPresentationSpec(
        presentation_id="derived",
        kind=CanvasPresentationKind.DISPLAY_TRANSFORM,
        label="Derived",
        source_revision=3,
        context_revision=2,
        upstream_presentation_ids=("source",),
    )
    return {spec.presentation_id: spec for spec in (source, derived)}


def test_graph_evaluator_returns_topological_package_without_cache_writes():
    cache = CanvasPresentationCache()
    resolver = _Resolver()
    specs = _graph_specs()
    evaluator = CanvasPresentationGraphEvaluator(resolver=resolver, cache=cache)

    evaluation = evaluator.evaluate(
        "derived",
        specs=specs,
        request_revision=10,
    )

    assert evaluation.order == ("source", "derived")
    assert resolver.calls == ["source", "derived"]
    assert evaluation.request_revision == 12
    assert cache.get(specs["source"]) is None
    assert cache.get(specs["derived"]) is None


def test_graph_evaluator_failure_leaves_cache_unmodified():
    cache = CanvasPresentationCache()
    specs = _graph_specs()
    evaluator = CanvasPresentationGraphEvaluator(
        resolver=_Resolver(fail_on="derived"),
        cache=cache,
    )

    with pytest.raises(RuntimeError, match="resolver failure"):
        evaluator.evaluate(
            "derived",
            specs=specs,
            request_revision=0,
        )

    assert cache.get(specs["source"]) is None
    assert cache.get(specs["derived"]) is None
