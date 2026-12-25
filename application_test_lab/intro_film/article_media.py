"""Fresh article illustrations through the existing live film and Code owners."""
from hashlib import sha256
from pathlib import Path

from PySide6.QtCore import QPoint

from application_test_lab.applied_code_demo.navigation import AppliedCodeNavigation
from application_test_lab.guided_tour.recording import image_digest
from application_test_lab.guided_tour.window_capture import capture_window
from application_test_lab.ros_film.pipeline_inspection import RosPipelineInspection
from application_test_lab.ros_film.workflow_actions import NativeQtActions


def _save(ex, host, name):
    path = ex.output / (name + ".png")
    with ex.cursor.without_drawing():
        capture = capture_window(host)
    if not capture.image.save(str(path)):
        raise RuntimeError("Could not save article illustration: " + str(path))
    return {"path": str(path), "sha256": sha256(path.read_bytes()).hexdigest(),
            "size": [capture.image.width(), capture.image.height()],
            "popups": capture.popups}


def capture_article_media(ex):
    """Compute actual images and display recorded code, without invoking an agent."""
    nav, actions = ex.navigation, NativeQtActions(ex)
    yield from nav.source(preview_frames=False)
    yield from nav.region(actions=actions)
    yield from nav.configure()
    yield from nav.apply("article", actions=actions, present=False)
    inspection = RosPipelineInspection(ex, nav, actions=actions)
    yield from inspection.configure_run()
    window = inspection.expanded
    ex.set_host(window)
    card, item = inspection._stage(inspection.payload["steps"][1])
    yield from actions.click(card, position=lambda: card.title_lbl.mapTo(
        card, QPoint(8, card.title_lbl.height() // 2)))
    popup = window._hover_popup
    yield ex.wait(popup.isVisible, "Открыт рассчитанный результат для иллюстрации", 5)
    measurements = popup.result_inspector.contour_measurements
    if (popup.result_inspector.selected_stage_id != item.stage_id
            or image_digest(popup.image_view.image) != image_digest(item.image)
            or not measurements.isVisible() or not measurements.table.isVisible()
            or measurements.table.rowCount() != inspection.run["contours_count"]):
        raise AssertionError("Article image must show the real contour result and its measurements")
    media = {"pipeline": _save(ex, window, "article-pipeline"),
             "contours": _save(ex, popup, "article-contours")}
    # This route captures the accepted result, then uses the existing scope's
    # cleanup owner. It does not replay the film's separate inspection lesson.
    inspection.close()

    source = (Path(__file__).resolve().parents[2] /
              "experiments/intro_film/verification/native-agent-code-evidence/recording/agent-program.py")
    data = source.read_bytes()
    digest = sha256(data).hexdigest()
    if digest != "5cbc05b593e9bb6392565faea93c37ae60a440f8a8fc5edbb0d140cf2ed79d84":
        raise ValueError("Recorded article program changed; review it before presenting")
    root = ex.output / "article-code-workspace"
    root.mkdir(exist_ok=False)
    script = root / "agent-program.py"
    script.write_bytes(data)
    code = AppliedCodeNavigation(ex)
    code.package = {"root": root}
    yield from code.show_file(script)
    media["code"] = _save(ex, code.window, "article-code")
    media.update(program_sha256=digest, program_executed=False, agent_invoked=False,
                 locale_actual=ex.context.application.main_window.translation_manager.current_language)
    ex.final_evidence["article_media"] = media
    ex.final_evidence["qualification"].update(
        native_canvas_capture_cv_save_batch="not_run_here",
        article_media="real_pipeline_and_recorded_code_display")
    ex.set_host(ex.selector)
    yield ex.wait(code.window_cleanup.poll, "Окно Code закрыто после съёмки", 15)
