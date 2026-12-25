from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from screen_selector.selector.application.cv_saved_input import prepare_saved_cv_input
from test_cv_automatic_compute import AutoPanel


def _install_preparation(panel, saver):
    host = SimpleNamespace(canvas_controller=SimpleNamespace(data_manager=SimpleNamespace(
        save_auto_save_now=saver,
        current_save_diagnostics={"error": "storage unavailable"},
    )), update_status_bar=Mock())
    panel.context_ports.prepare_saved_input = lambda current: prepare_saved_cv_input(host, current)
    panel.request_auto_recalculate_result = lambda *_args: panel.automatic_compute.request(force_save=True)
    panel.context_ports.settings.parameter_store.set_setting("general.simplified_mode", True)
    return host


def test_published_source_defers_first_apply_and_recaptures_fresh_context_once(qtbot, monkeypatch):
    panel = AutoPanel(qtbot, monkeypatch)
    panel.context = replace(panel.context, source_ref="")
    captured = []
    original_capture = panel.context_ports.input.capture_selected_roi

    def capture(current):
        captured.append(current.context)
        return replace(original_capture(current), canonical_source_ref=current.context.source_ref,
                       source_revision=current.context.source_revision)

    panel.context_ports.input.capture_selected_roi = capture

    def save():
        panel.context = replace(panel.context, source_ref="sources/published.png", source_revision=5)
        panel.automatic_compute.invalidate()
        return True, "autosave.json"

    saver = Mock(side_effect=save)
    _install_preparation(panel, saver)

    panel.apply(force_save=True, automatic=True)
    assert not captured and not panel.submitted
    qtbot.waitUntil(lambda: bool(panel.submitted))
    assert saver.call_count == 1
    assert len(captured) == len(panel.submitted) == 1
    assert captured[0].source_ref == "sources/published.png"
    assert captured[0].source_revision == 5
    assert panel.submitted[0].context_revision == panel.context.stable_key
    assert panel.submitted[0].execution_recipe().lineage.source_revision == 5
    qtbot.wait(200)
    assert len(panel.submitted) == 1 and saver.call_count == 1


@pytest.mark.parametrize("failure", ["false", "exception", "unpublished"])
def test_source_publication_failure_cannot_capture_or_dispatch_cv(qtbot, monkeypatch, failure):
    panel = AutoPanel(qtbot, monkeypatch)
    panel.context = replace(panel.context, source_ref="")
    panel.context_ports.input.capture_selected_roi = Mock(side_effect=AssertionError("no source may be captured"))
    saver = Mock(return_value=(failure == "unpublished", "autosave.json"))
    if failure == "exception":
        saver.side_effect = OSError("disk unavailable")
    host = _install_preparation(panel, saver)

    panel.apply(force_save=True, automatic=True)

    assert not panel.submitted
    assert not panel.automatic_compute.timer.isActive()
    host.update_status_bar.assert_called_once()


def test_existing_source_dispatches_without_another_save(qtbot, monkeypatch):
    panel = AutoPanel(qtbot, monkeypatch)
    saver = Mock(side_effect=AssertionError("published source must not be saved again"))
    _install_preparation(panel, saver)
    panel.apply(force_save=True, automatic=True)
    assert len(panel.submitted) == 1
    saver.assert_not_called()


def test_manual_saved_series_does_not_acquire_simplified_source_publication(qtbot, monkeypatch):
    panel = AutoPanel(qtbot, monkeypatch)
    prepare = Mock(side_effect=AssertionError("manual mode keeps its current source contract"))
    panel.context_ports.prepare_saved_input = prepare
    panel.context_ports.settings.parameter_store.set_setting("general.simplified_mode", True)
    panel.apply(force_save=True, automatic=False, series_target_element_id="one",
                series_annotation="3", save_mask_as_new=True)
    assert len(panel.submitted) == 1
    prepare.assert_not_called()
    assert panel.submitted[0].series_target_element_id == "one"
    assert panel.submitted[0].series_annotation == "3"
    assert panel.submitted[0].save_mask_as_new


def test_postpublication_failure_stops_signal_queued_run_without_metadata_rollback(qtbot, monkeypatch):
    panel = AutoPanel(qtbot, monkeypatch)
    panel.context = replace(panel.context, source_ref="")

    def save():
        panel.context = replace(panel.context, source_ref="sources/published.png", source_revision=5)
        panel.request_auto_recalculate_result("source_published")
        return False, "autosave.json"

    host = _install_preparation(panel, save)
    host.canvas_controller.data_manager.current_save_diagnostics["canonical_written"] = True
    panel.apply(force_save=True, automatic=True)
    assert not panel.automatic_compute.timer.isActive()
    qtbot.wait(200)
    assert not panel.submitted
    assert panel.context.source_ref == "sources/published.png"
    assert panel.context.source_revision == 5
    host.update_status_bar.assert_called_once()


def test_real_canonical_save_publishes_source_before_queued_run(tmp_path):
    from test_selector_source_publication import _Canvas
    from screen_selector.shared.selection_context import SelectionContextToken
    from screen_selector.selector.domain.image_coordinates import CanvasImageContext
    from screen_selector.selector.domain.image_source import CanvasImageSource

    canvas = _Canvas()
    canvas.manager.auto_save_base_dir = str(tmp_path)
    canvas.image_source = CanvasImageSource.from_qimage(canvas.image_source.image, context=CanvasImageContext(
        source_image_sha256=canvas.image_source.context.source_image_sha256,
        raw_size_px={"w": 96, "h": 64},
    ))
    canvas.manager.set_current_capture_context({
        "source_image_ref": "", "source_image_hash": canvas.image_source.context.source_image_sha256,
        "raw_size_px": {"w": 96, "h": 64},
    })
    element = canvas.element("one", source="")
    request = Mock()
    panel = SimpleNamespace(
        current_selection_context_token=lambda: SelectionContextToken(
            element_id="one", source_ref=canvas.image_source.source_ref,
            source_revision=canvas.source_revision,
        ),
        request_auto_recalculate_result=request,
        roi_source_router=SimpleNamespace(refresh=Mock()),
    )
    host = SimpleNamespace(canvas_controller=canvas, update_status_bar=Mock())

    assert prepare_saved_cv_input(host, panel) is False
    assert canvas.image_source.source_ref
    assert element.properties["geometry_source_ref"] == canvas.image_source.source_ref
    assert element.properties["geometry_source_sha256"] == canvas.image_source.context.source_image_sha256
    request.assert_called_once_with("source_published")
    assert prepare_saved_cv_input(host, panel) is True
    request.assert_called_once()
