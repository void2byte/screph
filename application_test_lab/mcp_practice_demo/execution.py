"""Narrated film about work through MCP: real program surfaces, a scripted MCP agent, the scheme."""
import os
import shutil

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication

from ..demo_errors import SceneFailure, attempt_scene
from ..demo_script_runtime import run_scene, scene_values
from ..demo_timing import emit_timing
from ..demonstration_speech import description_speech
from ..guided_tour.clock import ActiveClock
from ..guided_tour.introduction import show_introduction
from ..guided_tour.recording import TourRecording
from ..journeys.agent_demo_presentation import DemoPresentation
from ..journeys.base import PrerequisiteUnavailable
from ..program_overview.execution import ProgramOverviewExecution
from .agent_client import REGIONS, ScriptedMcpAgent
from .content import PAGE_SCENES, SCENARIO_ID, SCENES, TITLE
from .navigation import McpPracticeNavigation

TUTORIAL_IMAGE = ("application_test_lab", "fixtures", "canvas_project", "project", "test-images", "original.png")


class McpPracticeDemoExecution(ProgramOverviewExecution):
    # The companion robot chooses free space from Qt widgets; the scheme is one
    # QtWebEngine widget, so the robot would stand on its text. This film keeps
    # the character out instead of attaching the automatic companion.
    owns_demonstration_character = True

    def __init__(self, context, *, parameters, parent=None):
        super().__init__(context, parameters=parameters, parent=parent,
                         scenario_id=SCENARIO_ID, journey=mcp_practice_demo, manage_canvas=False)
        self.prepare_scene = False

    def start(self):
        try:
            if not os.environ.get("SCREPH_CONFIG_DIR") or QApplication.instance().property("screph.test_mode") is not True:
                raise PrerequisiteUnavailable("The MCP film requires managed Test Lab isolated configuration")
            selector = self.context.ensure_selector()
            geometry, state, visible = selector.saveGeometry(), selector.windowState(), selector.isVisible()
            self.defer(selector.setVisible, visible)
            self.defer(selector.setWindowState, state)
            self.defer(selector.restoreGeometry, geometry)
            super().start()
        except PrerequisiteUnavailable as error:
            self._finish(str(error), blocked=True)
        except Exception as error:
            self._finish(str(error))


def _prepare_agent(ex):
    """Disposable Test Lab profile: the agent task applies owner changes without review."""
    from utils.app_paths import get_resource_file

    broker = getattr(ex.context.application, "agent_control", None)
    if broker is None or broker.closed.is_set() or not broker.descriptor.is_file():
        raise PrerequisiteUnavailable("The application MCP broker is unavailable")
    ex.preserve_setting("ai_agent.enabled", True)
    ex.preserve_setting("codex_agent.permission_mode", "full_access")
    # The Canvas frame reaches the task as an approved image attachment.
    ex.preserve_setting("ai_agent.context.allow_images", True)
    ex.preserve_setting("ai_agent.context.default_payload_mode", "text_with_images")
    ex.preserve_setting("ai_agent.action_display_mode", "optimized")
    work = ex.output / "agent-work"
    work.mkdir(parents=True, exist_ok=True)
    image = work / "tutorial.png"
    shutil.copyfile(get_resource_file(*TUTORIAL_IMAGE), image)
    agent = ScriptedMcpAgent(broker.descriptor, image=image, output_root=work / "project")
    ex.defer(agent.join)
    ex.final_evidence["scripted_agent"] = {"descriptor": "application broker", "image": str(image),
                                           "calls": agent.calls, "receipts": agent.receipts,
                                           "physical_input_qualified": False}
    return agent


def _run(ex, agent, phase, label, seconds=120):
    agent.start(phase)
    yield ex.wait(lambda: agent.finished(phase), label, seconds)
    if agent.error:
        raise RuntimeError(agent.error)


def _element_names(ex):
    return {element.name for element in ex.canvas.elements_map.values()}


def _connection(ex, nav, voice):
    yield from nav.connection(voice)


def _agent_connected(ex, nav, voice, agent):
    yield from nav.show_selector()
    yield from _run(ex, agent, "connect", "Сценарный агент подключился и прочитал инструкции")
    yield from nav.open_agents()
    hold = yield from nav.hold(voice, 1)
    yield from nav.point_agent()
    yield ex.settle(hold)
    yield from nav.close_agents()


def _task(ex, nav, voice, agent):
    yield from _run(ex, agent, "task", "Агент открыл снимок и задачу")
    yield from nav.fit_canvas()
    hold = yield from nav.hold(voice, 4)
    # Full visualization keeps every following agent action visible to the end.
    yield from nav.open_agents()
    yield from nav.point_agent()
    yield ex.settle(hold)
    yield from nav.menu(choose=nav.agents.mode_actions["full"], hold=hold, voice=voice)
    yield from nav.close_agents()
    settings = ex.selector.settings_manager
    ex.check("Полная визуализация включена в окне «Агенты»", "full",
             settings.get_setting("ai_agent.action_display_mode"),
             matches=settings.get_setting("ai_agent.action_display_mode") == "full")


def _canvas_actions(ex, nav, voice, agent):
    yield from _run(ex, agent, "regions", "Агент создал рамки и описание ориентира")
    names = _element_names(ex)
    ex.check("Агент создал деталь и ориентир", ["деталь", "ориентир"], sorted(names),
             matches={"деталь", "ориентир"} <= names)
    hold = yield from nav.hold(voice, 4)
    for name in ("деталь", "ориентир"):
        yield from nav.point_canvas(REGIONS[name][0])
        yield ex.settle(hold)
    yield from nav.point_canvas(REGIONS["ориентир"][0], click=True)
    yield ex.wait(lambda: nav.annotation_field() is not None, "Описание выбранной рамки видно", 10)
    field = nav.annotation_field()
    ex.check("Информационная панель показывает описание от агента", "Ориентир:", field.toPlainText(),
             matches=field.toPlainText().startswith("Ориентир:"))
    yield from ex.presentation.point(field)
    yield ex.settle(hold)


def _display_modes(ex, nav, voice, agent):
    """Full visualization stays on; the other modes are shown in the menu, not toggled."""
    hold = yield from nav.hold(voice, 5)
    yield from _run(ex, agent, "grid", "Агент отметил решётку")
    yield from nav.point_canvas(REGIONS["решётка"][0])
    yield ex.settle(hold)
    yield from _run(ex, agent, "detail", "Агент уточнил описание детали")
    yield from nav.point_canvas(REGIONS["деталь"][0])
    yield ex.settle(hold)
    yield from nav.open_agents()
    modes = nav.agents.mode_actions
    yield from nav.menu(point=(modes["quiet"], modes["optimized"]), hold=hold, voice=voice)
    yield from nav.close_agents()
    settings = ex.selector.settings_manager
    ex.check("Полная визуализация остаётся включённой", "full",
             settings.get_setting("ai_agent.action_display_mode"),
             matches=settings.get_setting("ai_agent.action_display_mode") == "full")


def _receipts(ex, nav, voice, agent):
    yield from _run(ex, agent, "save", "Агент сохранил проект и получил квитанцию")
    saved = sorted(str(path) for path in agent.output_root.rglob("*.json"))
    ex.check("Проект сохранён в рабочей папке задачи", True, bool(saved), matches=bool(saved))
    ex.final_evidence["saved_project_files"] = saved[:20]
    hold = yield from nav.hold(voice, 3)
    for name in ("деталь", "решётка"):
        yield from nav.point_canvas(REGIONS[name][0])
        yield ex.settle(hold)
    yield from ex.presentation.point(ex.selector.statusBar())
    yield ex.settle(hold)


def mcp_practice_demo(ex):
    ex.clock = ActiveClock()
    ex.host = ex.selector
    ex.presentation = DemoPresentation(ex, ex.host)
    ex.cursor, ex.overlay = ex.presentation.cursor, ex.presentation.overlay
    ex.overlay.badge.setText(QCoreApplication.translate("ApplicationTestLabCatalog", TITLE))
    ex.recording = TourRecording(ex, video=ex.parameters["record_video"],
                                 viewport=(1600, 1000), fps=int(ex.parameters["video_fps"]))
    ex.defer(ex.recording.close)
    ex.final_evidence.update(movie_manifest=str(ex.output / "movie.json"),
                             tour_report=str(ex.output / "tour-report.json"),
                             overview_scenes=[], model_called=False)
    agent = _prepare_agent(ex)
    yield from show_introduction(ex, SCENARIO_ID, settle=ex.settle)
    nav = ex.navigation = McpPracticeNavigation(ex)
    steps = {"connection": lambda voice: _connection(ex, nav, voice),
             "agent_connected": lambda voice: _agent_connected(ex, nav, voice, agent),
             "task": lambda voice: _task(ex, nav, voice, agent),
             "canvas_actions": lambda voice: _canvas_actions(ex, nav, voice, agent),
             "display_modes": lambda voice: _display_modes(ex, nav, voice, agent),
             "receipts": lambda voice: _receipts(ex, nav, voice, agent),
             "open_scheme": lambda voice: nav.open_scheme(voice)}
    for index, scene in enumerate(SCENES, 1):
        title = QCoreApplication.translate("ApplicationTestLabCatalog", scene.title)
        values = scene_values(ex, scene.surface, {
            "title": title,
            "visual_text": QCoreApplication.translate("ApplicationTestLabCatalog", scene.narration),
            "speech_text": description_speech(QCoreApplication.translate("ApplicationTestLabCatalog", scene.speech_text))})
        ex.recording.start_step({"id": scene.surface}, values["speech_text"], record=True)

        def action(surface=scene.surface):
            voice = getattr(ex, "demo_narration", None)
            if surface in PAGE_SCENES:
                yield from nav.show(surface, voice=voice)
            else:
                yield from steps[surface](voice)

        def present_scene(surface=scene.surface, values=values, action=action):
            emit_timing(ex, "scene_ready", surface=surface)
            return (yield from run_scene(
                ex, surface, action, defaults=values,
                present=lambda current: ex.presentation.present(current["title"], current["visual_text"])))

        outcome = yield from attempt_scene(ex, scene.surface, values["title"], present_scene)
        if isinstance(outcome, SceneFailure):
            ex.final_evidence["overview_scenes"].append({"surface": scene.surface, "title": values["title"],
                                                         "status": "failed", "error": outcome.error})
            ex.recording.end_step()
            raise RuntimeError(f"Scene {scene.surface} failed: {outcome.error}")
        if ex.parameters["show_hints"] and not ex.parameters["narration_enabled"]:
            yield ex.settle(7 * 100 / ex.parameters["speed_percent"])
        screenshot = ex.screenshot(f"{index:02d}-{scene.surface}") if ex.parameters["screenshots"] else ""
        ex.final_evidence["overview_scenes"].append({"surface": scene.surface, "title": values["title"],
                                                     "screenshot": screenshot})
        ex.progress.emit(round(index / len(SCENES) * 95), title)
        ex.recording.end_step()
    ex.set_host(ex.selector)  # never let the recorder sample a closed host
    nav.close_scheme()
    yield from _run(ex, agent, "finish", "Агент вернул итог задачи", 30)
    nav.close()
    ex.recording.close()
