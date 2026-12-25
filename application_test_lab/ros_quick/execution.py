"""The functional and recorded routes share the same four actual owner actions."""
from pathlib import Path
from time import monotonic

from PySide6.QtGui import QImage

from application_test_lab.journeys.base import LiveJourneyExecution
from application_test_lab.applied_cv_demo.capture_scope import photo_capture_cleanup_result
from . import DEMO_ID


class QuickRosExecution(LiveJourneyExecution):
    def __init__(self, context, *, scenario_id, parameters, parent=None):
        super().__init__(context, scenario_id=scenario_id, parameters=parameters,
                         parent=parent, journey=quick_ros)
        if scenario_id == DEMO_ID:
            self.completed.connect(lambda _: self._report("passed"))
            self.failed.connect(lambda error, _: self._report("failed", error))
            self.blocked.connect(lambda error, _: self._report("blocked", error))

    def _report(self, status, error=""):
        from application_test_lab.guided_tour.io_utils import write_json
        write_json(self.output / "tour-report.json", {
            "scenario_id": self.scenario_id, "status": status, "error": error,
            "record_video": self.parameters["record_video"],
            "quick_steps": self.final_evidence.get("quick_steps", []),
        })

    def start(self):
        super().start()
        if self.scenario_id == DEMO_ID:
            manager = self.selector.ui_manager
            self._owns_demonstration_magnifier = True
            self.audit.watch("demonstration_magnifier", manager.is_magnifier_visible)
            self.defer(manager.toggle_magnifier, manager.is_magnifier_visible(), persist=False)

    def set_host(self, host):
        self.host = host
        presentation = getattr(self, "presentation", None)
        if presentation is not None:
            presentation.set_host(host)

    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        scope = getattr(getattr(self, "navigation", None), "capture_scope", None)
        if scope is not None and (scope.source.has_active_media_import() or scope.source.is_media_update_pending):
            from PySide6.QtCore import QTimer
            if not hasattr(self, "_folder_drain_deadline"):
                self._folder_drain_deadline = monotonic() + 10
                self.timer.stop()
                scope.source.cancel_active_media_import(timeout_ms=0)
            if monotonic() < self._folder_drain_deadline:
                QTimer.singleShot(50, lambda: self._finish(error, details, blocked=blocked))
                return
            error = (error + "; owned folder importer did not drain").lstrip("; ")
            self.context.session_tainted = True
        result = photo_capture_cleanup_result(self, error, details, blocked=blocked)
        if result is None:
            return
        recording = getattr(self, "recording", None)
        if recording is not None:
            recording.close()
        super()._finish(*result[:2], blocked=result[2])


def quick_ros(ex):
    from ui_common.demo_timing import DemoTiming
    from application_test_lab.guided_tour.clock import ActiveClock
    from application_test_lab.guided_tour.recording import TourRecording, image_digest
    from application_test_lab.guided_tour.panel_focus import FullSourceFraming
    from application_test_lab.journeys.agent_demo_presentation import DemoPresentation
    from application_test_lab.journeys.explorer_items_runtime import prepare_cv_runtime
    from application_test_lab.intro_film.navigation import PartsNavigation, PARAMS
    from application_test_lab.ros_film.automatic_region_scope import AutomaticRegionScope
    from application_test_lab.ros_film.code_export import RosFilmProjectSave
    from application_test_lab.ros_film.workflow_actions import NativeQtActions, NativePanelFocus
    from ros_integration.settings_schema import RosConfig
    from .capture import FolderScope, FolderImport

    demo = ex.scenario_id == DEMO_ID
    ex.clock, ex.host = ActiveClock(), ex.selector
    ex.final_evidence.update(model_requests=0, code_opened=False, ros_processes_started=0,
        physical_source_selected=False, route_version=2, quick_steps=[],
        presentation={"narration": demo and ex.parameters.get("narration_enabled", False), "character": demo, "video": demo and ex.parameters["record_video"]},
        qualification={"direct_ros_package_export": "pending", "ros_build_run": "not_in_scope"})
    ex.panel_focus = NativePanelFocus(ex)
    ex.timing = DemoTiming()
    if demo:
        ex.presentation = DemoPresentation(ex, ex.selector)
        ex.cursor, ex.overlay = ex.presentation.cursor, ex.presentation.overlay
        ex.actions = ex.presentation
        ex.timing = ex.presentation.timing
        ex.overlay.badge.setText("Фотографии → обработка → пакет ROS 2")
        old_geometry = ex.selector.saveGeometry()
        ex.defer(ex.selector.restoreGeometry, old_geometry)
        ex.selector.showMaximized()
        yield ex.wait(ex.selector.isMaximized, "Окно развёрнуто для второй версии", 10)
        ex.recording = TourRecording(ex, video=ex.parameters["record_video"], viewport=(1920, 1080),
                                     fps=int(ex.parameters["video_fps"]))
        ex.defer(ex.recording.close)
        ex.final_evidence["movie_manifest"] = str(ex.output / "movie.json")
        from application_test_lab.intro_film.presentation_scope import FilmPresentationScope
        ex.film_presentation_scope = FilmPresentationScope(ex)
    else:
        ex.actions = NativeQtActions(ex)
    from .speech import attach, SceneSpeech, prepare
    from application_test_lab.demo_authoring import validated_parameter
    from application_test_lab.demo_script_catalog import scene_cards
    # The fast native route checks the same authoring lookup used by character
    # speech, before spending time on the real four-action sequence.
    cards = scene_cards(DEMO_ID)
    validated_parameter(ex.parameters.get("demo_script", ""), DEMO_ID)
    if ex.parameters.get("narration_asset_root"):
        prepare(DEMO_ID, ex.parameters, cancelled=lambda: ex.cancel_requested)
    ex.final_evidence["narration_contract"] = {
        "scene_keys": [card.key for card in cards], "authoring_lookup": "verified",
        "local_assets": "verified" if ex.parameters.get("narration_asset_root") else "not_selected",
        "playback": "enabled" if demo and ex.parameters.get("narration_enabled") else "disabled_in_fast_test",
    }
    speech = attach(ex) if demo else {}
    nav = ex.navigation = PartsNavigation(ex)
    ex.automatic_region_scope = AutomaticRegionScope(ex).install()
    yield from prepare_cv_runtime(ex)
    yield from nav.prepare()
    # The export uses the ordinary untouched logical ROS input defaults.
    default = RosConfig()
    ex.final_evidence["ros_node_input"] = {"selected": default.node_input, "domain_id": default.domain_id}

    def source():
        scope = nav.capture_scope = FolderScope(ex, audit_name="quick_folder_capture")
        directories = {item.path.parent for item in nav.inputs}
        if len(directories) != 1:
            raise ValueError("Quick route requires three photographs in one folder")
        directory = directories.pop()
        importer = FolderImport(ex, ex.actions, scope)
        yield from importer.run(directory)
        capture = scope.widget
        frames = []
        for index, item in enumerate(nav.inputs):
            capture.go_to_frame(index)
            expected = image_digest(QImage(str(item.path)))
            yield ex.wait(lambda: ex.scene.canvas.image_source is not None
                and image_digest(ex.scene.canvas.image_source.image) == expected
                and bool(ex.scene.canvas.image_source.frame_ref), "Canvas получил фотографию " + str(index+1), 35)
            current = ex.scene.canvas.image_source
            frames.append({"file": str(item.path), "source_ref": current.source_ref,
                "frame_ref": current.frame_ref, "source_image_sha256": current.context.source_image_sha256})
        capture.go_to_frame(0)
        yield ex.wait(lambda: image_digest(ex.scene.canvas.image_source.image) == image_digest(nav.asset.image),
                      "Первый кадр готов для разметки", 35)
        nav.framing = FullSourceFraming(ex, (nav.asset.image.width(), nav.asset.image.height()))
        nav.framing.fit()
        nav.framing.install()
        scope.set_framing(nav.framing)
        yield ex.wait(nav.framing.visible, "Вся фотография видна на Canvas", 10)
        receipt = {"owner": "Capture source manager", "source_kind": "image_folder", "frames": frames}
        ex.final_evidence["parts_capture"] = receipt
        return [receipt]

    def region():
        return (yield from nav.region(actions=None if demo else ex.actions))

    def process():
        yield from ex.actions.processing_method(ex.panel, "Contours")
        yield ex.wait(lambda: ex.panel.method_params_editor.isVisible()
            and ex.panel.method_params_editor.parameter_widget("threshold1") is not None
            and ex.panel.method_params_editor.parameter_widget("threshold1").isVisible()
            and ex.panel.method_params_editor.parameter_widget("threshold1").isEnabled(),
            "Панель параметров Contours готова", 10)
        for name, value in {**PARAMS, "contour_area_min": 40000.0}.items():
            if ex.panel.method_params_editor.get_params().get(name) != value:
                yield from nav.parameter(name, value, actions=ex.actions)
        return (yield from nav.apply("plate_contours", expected_count=2, actions=ex.actions, present=demo))

    def save():
        from PySide6.QtWidgets import QApplication, QAbstractButton
        yield from (ex.presentation.panel_focus if demo else ex.panel_focus).restore()
        tools = ex.selector.tools_panel
        advanced = ex.selector.findChild(QAbstractButton, "ToolsPanelAdvancedToggle")
        if not tools.save_profile_change_btn.isVisible() and advanced is not None and not advanced.isChecked():
            yield from ex.actions.click(advanced)
        yield ex.wait(tools.save_profile_change_btn.isVisible, "Доступны настройки сохранения проекта", 10)
        def editors():
            return {id(widget) for widget in QApplication.topLevelWidgets()
                    if type(widget).__module__.startswith("ide_interaction.codegen")}
        before_editors = editors()
        # Save's native popup path requires synchronous reveal; the other
        # actions keep the shared presentation gestures during recording.
        class SaveActions:
            def reveal(self, widget):
                NativeQtActions(ex).reveal(widget)

            def __getattr__(self, name):
                return getattr(ex.actions, name)

        owner = RosFilmProjectSave(nav, actions=SaveActions() if demo else ex.actions)
        result = yield from owner.run()
        exported = ex.final_evidence["ros_export"]
        if exported["package_manifest"]["node_input"]["mode"] != "ros_interface":
            raise AssertionError("Default package unexpectedly requires a physical source")
        if ex.final_evidence["ros_save_intent"]["code_opened"]:
            raise AssertionError("Quick route must not open Code")
        if editors() != before_editors:
            raise AssertionError("Direct Save unexpectedly created a Code window")
        ex.final_evidence["code_window_count_unchanged"] = True
        return result

    scenes = (
        ("folder", "Загружаем папку фотографий через Capture", source),
        ("region", "Отмечаем область обработки на фотографии", region),
        ("processing", "Настраиваем поиск контуров и проверяем результат", process),
        ("export", "Сохраняем проект как готовый пакет ROS 2", save),
    )
    for index, (key, caption, action) in enumerate(scenes, 1):
        row = {"id": key, "caption": caption, "status": "running"}
        ex.final_evidence["quick_steps"].append(row)
        started = monotonic()
        if demo:
            ex.recording.start_step({"id": key}, caption, record=True)
        scene_speech = SceneSpeech(ex, key, speech[key]) if key in speech else None
        try:
            row["evidence"] = yield from action()
            if scene_speech is not None:
                yield from scene_speech.finish()
            row["status"] = "passed"
            if ex.parameters["screenshots"]:
                path = ex.output / (key + ".png")
                if not ex.selector.grab().save(str(path)):
                    raise RuntimeError("Could not save quick route screenshot")
                row["screenshot"] = str(path)
            if demo:
                yield ex.settle(ex.timing.result_hold)
        except Exception as error:
            row.update(status="failed", error=str(error))
            raise
        finally:
            if scene_speech is not None:
                scene_speech.close()
            row["seconds"] = round(monotonic()-started, 3)
            if demo:
                ex.recording.end_step()
        ex.progress.emit(index*23, caption)
    ex.final_evidence["qualification"]["direct_ros_package_export"] = "verified_by_native_actions"
