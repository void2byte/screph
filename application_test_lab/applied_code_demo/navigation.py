"""Exact recorded script, the normal Monaco editor and Final Code target."""
from pathlib import Path
import os

from PySide6.QtWidgets import QApplication

from ..journeys.base import PrerequisiteUnavailable
from ..journeys.generated_code_runtime import run_generated_code
from ..journeys.local_tasks import worker
from ..recorded_agent_demo.contracts import load_recording
from ..recorded_agent_demo.code_chat import present_code_reply
from .content import SCENES
from .evidence import verify_outputs
from .source import materialize
from .window_cleanup import OwnedCodeWindowCleanup


class AppliedCodeNavigation:
    def __init__(self, ex):
        self.ex = ex
        self.package = None
        self.window = None
        self.window_cleanup = OwnedCodeWindowCleanup()
        self.outputs = None
        self.before_docks = ex.selector.saveState()
        ex.defer(self.close)

    def close(self):
        self.ex.set_host(self.ex.selector)
        if not self.window_cleanup.poll():
            raise RuntimeError("The owned Screph Code window did not finish cleanup")
        self.ex.selector.restoreState(self.before_docks)

    def prepare(self, surface):
        if surface not in {scene.surface for scene in SCENES}:
            raise ValueError("Unknown applied Code scene")
        if self.package is None:
            try:
                self.reply = load_recording("code")
                self.package = materialize(self.reply, self.ex.output / "code-workspace")
            except (OSError, ValueError, SyntaxError) as error:
                raise PrerequisiteUnavailable("Записанная программа агента не готова: " + str(error)) from error
            self.ex.final_evidence["recorded_code_source"] = {
                **self.reply.evidence(), "script_sha256": self.package["script_sha256"],
                "script_path": str(self.package["script"]), "photo_sha256": self.package["photo_sha256"],
                "fresh_generation": False}
        yield self.ex.settle(self.ex.presentation.timing.feedback)

    def present(self, surface):
        handler = {"agent": self.agent, "source": self.source, "runtime": self.runtime,
                   "json": self.json, "csv": self.csv, "photo": self.photo}[surface.rsplit(".", 1)[1]]
        return (yield from handler())

    def agent(self):
        yield from self.show_file(self.package["script"])
        widget = self.window.codegen_widget
        label = present_code_reply(widget, prompt=self.reply.prompt, answer=self.reply.answer,
                                   model=self.reply.provenance["model"])
        yield self.ex.wait(lambda: label in widget.chat_view.toPlainText(), "Подготовленный ответ модели показан в Code", 10)
        yield from self.ex.presentation.point(widget.chat_view)
        evidence = {**self.reply.evidence(), "label": label, "surface": "Screph Code chat"}
        self.ex.final_evidence.setdefault("recorded_agent_replies", []).append(evidence)
        return [evidence]

    def show_file(self, path):
        from ide_interaction.codegen.editor_host.monaco_widget import inspect_monaco_widget_prerequisites
        from ide_interaction.codegen.workspace_entry import open_codegen_workspace_file
        if not inspect_monaco_widget_prerequisites().ready_for_runtime:
            raise PrerequisiteUnavailable("Screph Code требует готовые QtWebEngine и Monaco")
        ex = self.ex
        if self.window is None:
            root = Path(self.package["root"]).resolve()
            for existing in QApplication.topLevelWidgets():
                workspace = getattr(getattr(existing, "codegen_widget", None), "_output_dir", None)
                if workspace is not None and Path(workspace).resolve() == root:
                    raise RuntimeError("The demonstration workspace already has an unowned editor")
        self.window = open_codegen_workspace_file(self.package["root"], path,
                                                  settings_manager=ex.selector.settings_manager)
        self.window_cleanup.bind(self.window)
        self.window.showMaximized()
        self.window.raise_()
        ex.set_host(self.window)
        editor = self.window.codegen_widget.editor_session_controller
        yield ex.wait(lambda: editor.host.bridge.is_ready and editor.host.bridge.applied_configuration
                      and editor.is_bound_to_path(path), "Monaco opened the exact authored file", 45)
        snapshot = editor.host.snapshot()
        if snapshot is None or snapshot.current_text != Path(path).read_text(encoding="utf-8"):
            raise RuntimeError("Monaco contents differ from the exact file shown")
        yield from ex.presentation.point(editor.editor.widget())
        yield ex.settle(1)

    def source(self):
        yield from self.show_file(self.package["script"])
        return [{"script_path": str(self.package["script"]),
                 "script_sha256": self.package["script_sha256"], "editor": "Monaco"}]

    def runtime(self):
        from runtime.dependencies import RuntimeDependencyService
        from ..journeys.explorer_items_runtime import probe_cv_python
        ex, package = self.ex, self.package
        settings = ex.selector.settings_manager
        service = RuntimeDependencyService(settings_manager=settings)
        config = os.environ.get("SCREPH_CONFIG_DIR", "")
        settings_path = getattr(settings, "settings_path", None)
        disposable = (QApplication.instance().property("screph.test_mode") is True and config and settings_path
                      and Path(settings_path).resolve().is_relative_to(Path(config).resolve()))
        if disposable:
            command = [str(ex.context.python_executable)]
        else:
            try:
                command = service.python_command_for_component("script.runtime")
            except Exception as error:
                raise PrerequisiteUnavailable("Среда выполнения программы не готова: " + str(error)) from error
        if len(command) != 1:
            raise PrerequisiteUnavailable("Требуется выбранный Python выполнения программы")
        try:
            probe = yield from worker(ex, lambda: probe_cv_python(command[0], ex.output / "code-runtime-probe",
                should_stop=lambda: ex.cancel_requested), operation="applied_code.runtime_probe")
        except Exception as error:
            raise PrerequisiteUnavailable("Python не прошёл проверку numpy/cv2/PIL: " + str(error)) from error
        if disposable:
            ex.preserve_setting("runtime_dependencies.components", service.load_policy())
            service.set_component_custom_path("script.runtime", command[0])
            service.set_component_enabled("script.runtime", True)
        ex.final_evidence["code_runtime_probe"] = probe
        self.window.hide()

        def on_ready(session):
            ex.set_host(session.window)
            session.window.showMaximized()
            yield from ex.presentation.point(session.window.start_button)

        def on_completed(session, evidence):
            from ..guided_tour.visibility import reveal_item
            from ..journeys.generated_code_runtime import FINAL_CODE_RECEIPT_CHANNEL
            from ..narration import finish_speaking
            item = session.window._channel_items[FINAL_CODE_RECEIPT_CHANNEL]
            tree = session.window.channel_tree
            yield from reveal_item(ex.presentation, tree, tree.indexFromItem(item))
            yield from ex.presentation.click(tree.viewport(),position=lambda:tree.visualItemRect(item).center())
            yield from ex.presentation.point(session.window.channel_detail)
            yield from finish_speaking(ex)
            yield ex.settle(ex.presentation.timing.result_hold)

        runtime = yield from run_generated_code(ex, package["script"],
            expected_digest=package["script_sha256"], script_arguments=(),
            project_id="demo:applied-code", project_revision=package["script_sha256"],
            output=ex.output / "program-runtime", timeout_seconds=90,
            on_ready=on_ready, on_completed=on_completed,
            on_close=lambda _session: ex.set_host(ex.selector))
        self.outputs = verify_outputs(package["root"], photo_sha256=package["photo_sha256"])
        ex.final_evidence.update(code_runtime=runtime, code_outputs=self.outputs)
        return [runtime, self.outputs]

    def json(self):
        yield from self.show_file(Path(self.outputs["summary_path"]))
        return [{"file": self.outputs["summary_path"], "count": self.outputs["count"],
                 "independent_geometry": self.outputs["independent_geometry"]}]

    def csv(self):
        yield from self.show_file(Path(self.outputs["csv_path"]))
        return [{"file": self.outputs["csv_path"], "count": self.outputs["count"]}]

    def photo(self):
        from ..guided_tour.panel_focus import FullSourceFraming
        from ..guided_tour.recording import image_digest
        from PySide6.QtGui import QImage
        ex = self.ex
        self.window.hide()
        ex.set_host(ex.selector)
        ex.selector.ensure_capture_ui(show=True)
        from ..applied_cv_demo.capture_scope import OwnedPhotoCaptureScope
        self.capture_scope = OwnedPhotoCaptureScope(ex, audit_name="applied_code_capture")
        path = Path(self.outputs["annotated_path"])
        image = QImage(str(path))
        capture = ex.selector.screen_capture_widget.controller
        if not self.capture_scope.replace_photo(path):
            raise RuntimeError("Capture declined the exact program annotated photograph")
        yield ex.wait(lambda: capture.model.get_frame_count() == 1
                      and not capture.source_controller.is_media_update_pending,
                      "Capture imported the program output photograph", 30)
        ex.selector.screen_capture_widget.go_to_frame(0)
        expected = image_digest(image)

        def ready():
            source = ex.scene.canvas.image_source
            return (source is not None and bool(source.source_ref) and bool(source.frame_ref)
                    and image_digest(source.image) == expected)
        yield ex.wait(ready, "Canvas shows the exact annotated program result", 30)
        ex.timing, ex.panel_focus = ex.presentation.timing, ex.presentation.panel_focus
        yield from ex.panel_focus.present_canvas(lambda: ex.selector.restoreState(self.before_docks))
        # Release presentation space before the navigation owner restores docks.
        ex.defer(ex.panel_focus.close)
        framing = FullSourceFraming(ex, (image.width(), image.height()))
        framing.fit()
        framing.install()
        self.capture_scope.set_framing(framing)
        ex.defer(framing.close)
        yield ex.wait(framing.visible, "Annotated photo is visible in Canvas", 10)
        return [{"annotated_sha256": self.outputs["annotated_sha256"],
                 "source_sha256": self.outputs["source_sha256"], "count": self.outputs["count"]}]
