"""Live functional ROS workflow without the film's presentation lifecycle."""
from time import monotonic

from application_test_lab.journeys.base import LiveJourneyExecution
from .lifecycle import RosWorkflowCleanup

SCENARIO_ID = "experimental.ros-workflow"


def definition():
    from PySide6.QtCore import QCoreApplication
    from application_test_lab.contracts import ScenarioDefinition, ScenarioParameter as P
    return ScenarioDefinition(SCENARIO_ID, "External", QCoreApplication.translate("ApplicationTestLabCatalog", "ROS: полный функциональный маршрут"),
        QCoreApplication.translate("ApplicationTestLabCatalog", "Capture, ROI, записанный ответ агента, CV, просмотр, сохранение и исполнение пакета через DDS."),
        420, default_selected=False, mutates_workspace=True, capability="element-selection",
        parameters=(
            P("ros_python", QCoreApplication.translate("ApplicationTestLabCatalog", "Python готовой среды ROS"), "text", "", maximum=4096),
            P("input_paths_file", QCoreApplication.translate("ApplicationTestLabCatalog", "Проверенные фотографии деталей"), "text", "", maximum=4096),
            P("auto_tune_recording_directory", QCoreApplication.translate("ApplicationTestLabCatalog", "Запись диалога агента"), "text", "", maximum=4096),
            P("auto_tune_manifest_sha256", QCoreApplication.translate("ApplicationTestLabCatalog", "SHA256 записи для воспроизведения"), "text", "", maximum=64),
            P("domain_id", QCoreApplication.translate("ApplicationTestLabCatalog", "Домен проверочного обмена ROS"), "int", 179, minimum=0, maximum=232),
            P("step_delay_ms", QCoreApplication.translate("ApplicationTestLabCatalog", "Период проверки готовности, мс"), "int", 10, minimum=10, maximum=2000),
            P("screenshots", QCoreApplication.translate("ApplicationTestLabCatalog", "Сохранять снимки результатов"), "bool", False),
        ))


def create(context, parameters, parent=None):
    values = {item.name: item.default for item in definition().parameters}
    values.update(parameters)
    return RosWorkflowExecution(context, parameters=values, parent=parent)


class RosWorkflowExecution(RosWorkflowCleanup, LiveJourneyExecution):
    qualification_key = "native_ros_workflow"

    def __init__(self, context, *, parameters, parent=None):
        super().__init__(context, scenario_id=SCENARIO_ID, parameters=parameters,
                         journey=ros_workflow, parent=parent)

    def set_host(self, host):
        self.host = host

    def screenshot(self, name):
        path = self.output / f"{name}.png"
        host = getattr(self, "host", None) or self.selector
        if not host.grab().save(str(path)):
            raise RuntimeError("Could not save functional workflow screenshot")
        return str(path)


def ros_workflow(ex):
    from application_test_lab.guided_tour.clock import ActiveClock
    from application_test_lab.journeys.explorer_items_runtime import prepare_cv_runtime
    from application_test_lab.intro_film.navigation import PartsNavigation
    from .automatic_region_scope import AutomaticRegionScope
    from .navigation import RosFilmNavigation
    from .workflow_actions import NativePanelFocus, NativeQtActions
    from .workflow_inspection import save_cv_result

    ex.clock, ex.host = ActiveClock(), ex.selector
    ex.panel_focus = NativePanelFocus(ex)
    ex.actions = NativeQtActions(ex)
    ex.final_evidence.update(
        model_requests=0, functional_steps=[],
        qualification={"native_ros_workflow": "pending", "hardware_control": False},
        presentation={"narration": False, "character": False, "pointer_animation": False,
                      "video": False, "staged_holds": False})
    ex.navigation = PartsNavigation(ex)
    ex.automatic_region_scope = AutomaticRegionScope(ex).install()
    yield from prepare_cv_runtime(ex)
    yield from ex.navigation.prepare()
    ex.ros_navigation = nav = RosFilmNavigation(ex, actions=ex.actions)

    steps = (
        ("dds-source", nav.prepare),
        ("ros-settings-and-snapshot", nav.connect_snapshot),
        ("node-input", nav.inspect_node_inputs),
        ("capture-and-exact-roi", nav.capture_region),
        ("agent-configuration", nav.configure_delegation),
        ("agent-replay-and-apply", nav.apply_recorded_recommendation),
        ("contours", nav.refine_agent_result),
        ("sequence-thumbnails", nav.configure_pipeline),
        ("large-preview-and-restore", nav.inspect_pipeline),
        ("save-cv-result", lambda: save_cv_result(ex, ex.navigation, ex.actions)),
        ("save-ros-project", nav.save_and_start),
        ("colcon-and-external-node", nav.start_external_node),
        ("dds-geometry", lambda: nav.wait_receipt(0, 2)),
        ("stop", nav.stop),
    )
    for index, (name, action) in enumerate(steps, 1):
        started = monotonic()
        row = {"step": name, "status": "running"}
        ex.final_evidence["functional_steps"].append(row)
        try:
            row["evidence"] = yield from action()
            if name == "agent-replay-and-apply":
                replay = ex.final_evidence["cv_auto_tune_recording"]
                if replay["mode"] != "replay" or replay["model_invocations"] != 0:
                    raise AssertionError("Functional ROS workflow must not invoke a model")
            row["status"] = "passed"
            if ex.parameters["screenshots"]:
                row["screenshot"] = ex.screenshot(name)
        except Exception as error:
            row.update(status="failed", error=str(error))
            raise
        finally:
            row["duration_seconds"] = round(monotonic() - started, 3)
        ex.progress.emit(round(index / len(steps) * 95), name)
    ex.final_evidence["qualification"]["native_ros_workflow"] = "verified_by_steps"
