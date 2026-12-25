"""The revision journey must publish its source before assigning any CV intent."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from application_test_lab.journeys import delivery
from screen_selector.selector.application.deferred_cv_binding import DeferredCVBindingController
from screen_selector.shared.selection_context import SelectionContextToken


def test_revision_journey_publishes_source_then_uses_fresh_cv_context(tmp_path, qtbot, monkeypatch):
    from test_cv_automatic_compute import AutoPanel
    from test_selector_source_publication import _Canvas

    canvas = _Canvas()
    canvas.image_source = canvas.image_source.with_context(replace(canvas.image_source.context, source_image_ref=""))
    # with_context preserves a previous nonempty reference; this is a new unsaved source.
    canvas.image_source = replace(canvas.image_source, source_ref="")
    panel = AutoPanel(qtbot, monkeypatch)
    calls = []
    subject = SimpleNamespace(id="one")

    def set_source(source):
        capture = canvas.manager.build_capture_context(base_image=source.image)
        source = source.with_context(replace(source.context, source_image_sha256=capture["source_image_hash"]))
        canvas.image_source = source
        canvas.canvas_view.base_pixmap = source.image
        canvas.manager.set_current_capture_context(capture)

    canvas.set_image_source = set_source

    def add(*_args, **_kwargs):
        canvas.element("one", source="")
        return subject

    def context():
        return SelectionContextToken(element_id="one", source_ref=canvas.image_source.source_ref,
                                     source_revision=canvas.source_revision)

    panel.current_selection_context_token = context
    owner = SimpleNamespace(selection_manager=SimpleNamespace(get_element_by_id=canvas.elements_map.get),
                            canvas_controller=canvas)
    binding = DeferredCVBindingController(owner, panel)
    ex = SimpleNamespace(canvas=canvas, panel=panel, selector=owner, output=tmp_path, final_evidence={},
                         scene=SimpleNamespace(add=add, frame=lambda selected: canvas.elements_map[selected.id],
                                               click=lambda x, y: calls.append(("click", x, y))),
                         settle=lambda: "settled")

    def check(_label, _expected, _actual, *, matches):
        assert matches

    ex.check = check

    def configure(_ex):
        if False:
            yield

    def save(_ex, folder, name="revision"):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{name}.json"
        assert canvas.manager.save_annotations(str(path), project_name=name), canvas.manager.current_save_diagnostics
        calls.append(("save", str(path)))
        return path

    def request(token):
        return SimpleNamespace(
            context_revision=token.stable_key, mode="Edges", ui_mode="single_method", cv_app_mode="general",
            params_json='{"threshold1": 5, "threshold2": 15}', pipeline_json="{}", method_flow_json="{}",
            is_full_image=False,
            roi_input_token=lambda: {"canonical_source_sha256": canvas.image_source.context.source_image_sha256},
            execution_recipe=lambda: SimpleNamespace(lineage=SimpleNamespace(
                canonical_source_ref=token.source_ref or "selector:canonical-source")),
        )

    class ReachedCvDispatch(Exception):
        pass

    def apply(_ex, selected):
        # This production guard is the boundary that rejected the old journey.
        current = context()
        stored = binding.validate_assignment(request(current), element_id=selected.id)
        assert stored["source_ref"] == canvas.elements_map[selected.id].properties["geometry_source_ref"]
        assert stored["source_sha256"] == canvas.elements_map[selected.id].properties["geometry_source_sha256"]
        calls.append(("cv", stored))
        raise ReachedCvDispatch
        yield  # Keep the same cooperative generator contract as cv.apply.

    monkeypatch.setattr(delivery.cv, "configure", configure)
    monkeypatch.setattr(delivery.cv, "source", lambda _ex: canvas.image_source.image.copy())
    monkeypatch.setattr(delivery.cv, "set_thresholds", lambda *_args: None)
    monkeypatch.setattr(delivery.cv, "apply", apply)
    monkeypatch.setattr(delivery, "save_delivery", save)
    # Explicitly prove that assigning the unsaved source remains forbidden.
    add()
    before = context()
    with pytest.raises(ValueError, match="no saved source reference"):
        binding.validate_assignment(request(before), element_id="one")
    canvas.elements_map.clear()
    with pytest.raises(ReachedCvDispatch):
        list(delivery.revision_runtime(ex))
    save_index = next(index for index, call in enumerate(calls) if call[0] == "save")
    cv_index = next(index for index, call in enumerate(calls) if call[0] == "cv")
    assert calls[save_index + 1:cv_index] == [("click", 635, 350), ("click", 300, 170)]
    assert ex.final_evidence["source_publication"]["source_ref"] == context().source_ref
    assert ex.final_evidence["source_publication"]["source_sha256"] == canvas.image_source.context.source_image_sha256
    # An old request cannot be carried across the successful publication.
    with pytest.raises(ValueError, match="selection changed"):
        binding.validate_assignment(request(before), element_id="one")
