"""One UI route: functional qualification first, presentation added separately."""
from hashlib import sha256
from time import monotonic

import cv2
import numpy as np
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialogButtonBox
from shiboken6 import isValid

from ..guided_tour.clock import ActiveClock
from ..journeys.base import LiveJourneyExecution, PrerequisiteUnavailable
from ..journeys.cv_frame_trials import _TrialCaptureScope, _preserve_processing
from ..journeys.cv_graph_composition import _pixels, _rendered_preview
from ..ros_film.workflow_actions import NativePanelFocus, NativeQtActions
from .modal import GraphDialogs

FUNCTIONAL_ID = "cv.graph-authoring-workflow"
STEP_IDS = ("context", "fragment", "parameters", "body", "compute", "inspect",
            "repeat", "repeat_result", "python", "python_source", "roi", "finish")


def gamma_pixels(image, gamma, repeats=1):
    """Independent uint8 oracle, outside the graph's executor and adapters."""
    table = np.clip(((np.arange(256, dtype=np.float64) / 255.0) ** gamma * 255.0).astype(np.float32),
                    0, 255).astype(np.uint8)
    for _ in range(repeats):
        image = table[image]
    return image


class GraphNavigation:
    def __init__(self, ex):
        self.ex, self.panel = ex, ex.panel
        self.presenting = hasattr(ex, "presentation")
        if self.presenting:
            self.actions = ex.presentation
        else:
            ex.panel_focus = NativePanelFocus(ex)
            self.actions = NativeQtActions(ex)
        self.dialogs = GraphDialogs(ex, self.actions)
        self.capture_scope = self.settings = self.inspector = None
        self.graph = ex.panel.pipeline_editor.graph_host
        self.current_node = None

    def point(self, widget):
        if self.presenting:
            yield from self.actions.point(widget)
        else:
            yield from self.actions.move(widget)

    def checkpoint(self, name):
        """Semantic boundary; functional execution never waits for narration."""
        if False:
            yield

    def prepare(self, key):
        if key == "context":
            yield from self.setup()
            tabs = self.ex.selector.capture_tabs
            index = tabs.indexOf(self.ex.selector.cv_panel_scroll)
            yield from self.actions.click(tabs.tabBar(), position=lambda: tabs.tabBar().tabRect(index).center())
            yield from self.actions.processing_view(self.panel, "pipeline_graph")
        elif key == "parameters":
            self.settings = yield from self.open_settings("graph_subgraph")
        elif key == "body":
            from screen_selector.cv.pipeline.method_graph_ui.composition_editor import GraphDefinitionEditor
            form = self.settings._control_widget
            self.body_dialog = yield from self.dialogs.open(form.edit_btn, GraphDefinitionEditor, form)
        elif key == "compute":
            dialog = self.body_dialog
            yield from self.dialogs.accept(dialog, dialog.buttons.button(QDialogButtonBox.StandardButton.Ok), self.settings)
        elif key == "inspect":
            yield from self.open_inspector("graph_subgraph")
        elif key in {"repeat", "python"}:
            yield from self.close_inspector()
        elif key == "repeat_result":
            yield from self.open_inspector("graph_repeat")
        elif key == "python_source":
            from screen_selector.cv.programmable.editor_dialog import CodeMethodEditorDialog
            form = self.settings._programmable_widget
            self.code_dialog = yield from self.dialogs.open(form.edit_source_button, CodeMethodEditorDialog, form)
        elif key == "roi":
            dialog = self.code_dialog
            yield from self.dialogs.accept(dialog, dialog._buttons.button(QDialogButtonBox.StandardButton.Cancel), self.settings)
            yield from self.close_settings()
        elif key == "finish":
            yield from self.close_settings()
        if False:
            yield

    def present(self, key):
        action = getattr(self, key)
        before = len(self.ex.journal.steps)
        result = yield from action()
        return [{"action": key, "checks": len(self.ex.journal.steps) - before, "result": result}]

    def setup(self):
        ex, panel = self.ex, self.panel
        if panel.context_ports.jobs.is_running or panel.frame_trials.viewing or panel.frame_trials.is_running:
            raise PrerequisiteUnavailable("Graph lesson requires the idle ordinary processing panel")
        _preserve_processing(ex)
        self.outcomes = ex.final_evidence["ordinary_runs"] = []
        def completed(request, result, publication):
            self.outcomes.append({"status": result.status.value,
                "error": result.error.message if result.error else "",
                "accepted": bool(publication and publication.accepted),
                "reason": getattr(publication, "reason", "")})
        panel.context_ports.jobs.completed.connect(completed)
        ex.defer(panel.context_ports.jobs.completed.disconnect, completed)
        ex.defer(ex.selector.capture_dock.setVisible, ex.selector.capture_dock.isVisible())
        ex.defer(ex.selector.capture_tabs.setCurrentWidget, ex.selector.capture_tabs.currentWidget())
        ex.selector.ensure_capture_ui(show=True)
        for name in ("auto_recalculate_result_chk", "auto_apply_future_chk", "apply_to_full_image_chk", "auto_tune_new_regions_chk"):
            ex.preserve_check(getattr(panel, name), False)
        panel.automatic_compute.invalidate()
        self.capture_scope = _TrialCaptureScope(ex)
        image = np.full((360, 640, 3), (28, 34, 42), np.uint8)
        cv2.rectangle(image, (60, 65), (275, 275), (85, 115, 135), -1)
        cv2.circle(image, (450, 175), 88, (130, 85, 50), -1)
        cv2.circle(image, (450, 175), 32, (28, 34, 42), -1)
        cv2.line(image, (80, 235), (255, 95), (180, 190, 205), 8)
        path = ex.output / "details.png"
        if not cv2.imwrite(str(path), image):
            raise AssertionError("Cannot write the owned tutorial source")
        self.capture_scope.import_images([path])
        ex.selector.screen_capture_widget.go_to_frame(0)
        def ready():
            source = ex.canvas.image_source
            return (source is not None and source.source_ref and source.frame_ref
                    and source.context.source_image_sha256
                    and np.array_equal(_pixels(source.image)[:, :, :3][:, :, ::-1], image))
        yield ex.wait(ready, "Учебный файл передан из Capture на Canvas", 25)
        self.input_pixels = image
        source = ex.canvas.image_source
        ex.final_evidence["input"] = {"file": str(path), "sha256": sha256(path.read_bytes()).hexdigest(),
            "source_ref": source.source_ref, "frame_ref": source.frame_ref,
            "source_image_sha256": source.context.source_image_sha256}
        self.subject = ex.scene.add("ordinary", (0, 0, 640, 360), name="Коррекция деталей")
        ex.scene.click(320, 180)
        from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec
        panel.pipeline_editor.set_graph_spec(GraphSpec())
        yield ex.wait(lambda: not panel.context_ports.jobs.is_running, "Панель компьютерного зрения готова")

    def context(self):
        yield from self.checkpoint("open_graph")
        yield from self.open_gallery()
        yield from self.clear_graph()
        yield from self.checkpoint("graph_visible")
        yield from self.point(self.graph.graph_view.view.viewport())
        self.ex.check("Показан редактор схемы обработки", True, self.graph.isVisible(), matches=self.graph.isVisible())

    def open_gallery(self):
        yield from self.actions.click(self.panel.pipeline_editor.graph_stage_gallery_btn)
        yield self.ex.wait(lambda: getattr(self.panel, "_pipeline_stage_gallery_window", None) is not None,
                           "Открыто большое окно схемы")
        self.gallery = self.panel._pipeline_stage_gallery_window
        self.dialogs.track_return(self.gallery, self.ex.selector)
        self.ex.defer(self.gallery.close)
        self.gallery.showMaximized()
        self.ex.set_host(self.gallery)
        yield self.ex.wait(self.gallery.isMaximized, "Большое окно схемы развёрнуто")
        yield from self.actions.click(self.graph.zoom_fit_btn)

    def number(self, widget, value):
        numeric = hasattr(widget, "textFromValue")
        editor = widget.lineEdit() if numeric else widget
        yield from self.actions.click(editor)
        yield self.ex.wait(editor.hasFocus, "Поле готово к вводу", 5)
        yield from self.actions.key(editor, Qt.Key.Key_A, modifiers=Qt.KeyboardModifier.ControlModifier)
        QTest.keyClicks(editor, widget.textFromValue(value) if numeric else str(value))
        if numeric:
            yield from self.actions.click(self.settings._title_edit)
            self.ex.check("Числовое поле приняло введённое значение", value, widget.value(),
                          matches=widget.value() == value)

    def insert_fragment(self, key):
        from screen_selector.cv.pipeline.method_graph_ui.snippet_dialog import MethodFlowSnippetDialog
        if not self.graph.snippets_btn.isVisible():
            yield from self.actions.click(self.graph._advanced_actions_btn)
        dialog = yield from self.dialogs.open(self.graph.snippets_btn, MethodFlowSnippetDialog, self.graph)
        # Stable IDs locate rows; the native row click performs the selection.
        row = next((dialog.list_widget.item(i) for i in range(dialog.list_widget.count())
                    if dialog.list_widget.item(i).data(Qt.ItemDataRole.UserRole) == key), None)
        if row is None:
            raise AssertionError("Missing built-in graph fragment " + key)
        dialog.list_widget.scrollToItem(row)
        yield from self.actions.click(dialog.list_widget.viewport(),
            position=lambda: dialog.list_widget.visualItemRect(row).center())
        yield from self.dialogs.accept(dialog, dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok), self.gallery)
        yield from self.actions.click(self.graph.zoom_fit_btn)
        self.ex.check("Фрагмент вставлен через каталог", key, self.graph._recent_snippet_ids,
                      matches=key in self.graph._recent_snippet_ids)

    def fragment(self):
        yield from self.insert_fragment("nested_correction")
        yield from self.checkpoint("fragment_ready")

    def node(self, kind):
        nodes = [node for node in self.graph.get_graph_spec().nodes if node.node_type == kind]
        if len(nodes) != 1:
            raise AssertionError(f"Expected one {kind} node, got {len(nodes)}")
        return nodes[0]

    def open_settings(self, kind):
        from screen_selector.cv.pipeline.method_graph_ui.node_settings_dialog import AdvancedMethodNodeSettingsDialog
        node = self.node(kind)
        self.current_node = node.id
        view = self.graph.graph_view.view
        item = self.graph.graph_view._node_items[node.id]
        view.ensureVisible(item)
        return (yield from self.dialogs.open(view.viewport(), AdvancedMethodNodeSettingsDialog, self.graph,
            position=lambda: view.mapFromScene(item.mapToScene(item.settings_button_rect().center()))))

    def parameters(self):
        control, _kind = self.settings._control_widget.arguments["gamma"]
        yield from self.number(control.primary_widget(), 0.5)
        params = self.settings._control_widget.get_params()
        self.ex.check("Гамма вынесена в настройки блока", 0.5, params["arguments"]["gamma"],
                      matches=params["arguments"]["gamma"] == 0.5)

    def body(self):
        dialog = self.body_dialog
        yield from self.point(dialog.host.graph_view.view.viewport())
        yield from self.actions.click(dialog.tabs.tabBar(), position=lambda: dialog.tabs.tabBar().tabRect(1).center())
        self.ex.check("Внутренняя схема показывает свой интерфейс", [1, 1, 1],
            [dialog.tables[key].rowCount() for key in ("inputs", "outputs", "parameters")],
            matches=all(dialog.tables[key].rowCount() == 1 for key in ("inputs", "outputs", "parameters")))
        yield from self.point(dialog.tables["parameters"])

    def close_settings(self):
        dialog = self.settings
        yield from self.dialogs.accept(dialog, dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok), self.gallery)
        self.settings = None

    def run_graph(self, kind, expected, repetitions):
        self.expected = expected
        before = getattr(self.panel, "_pipeline_frame", None)
        outcome_count = len(self.outcomes)
        yield from self.actions.click(self.gallery.close_button)
        self.ex.set_host(self.ex.selector)
        yield from self.actions.click(self.panel.apply_now_btn)
        yield from self.checkpoint("run_started")
        jobs = self.panel.context_ports.jobs
        def finished():
            if len(self.outcomes) > outcome_count and not self.outcomes[-1]["accepted"]:
                raise AssertionError("Ordinary graph run was rejected: " + str(self.outcomes[-1]))
            return not jobs.is_running and self.panel._pipeline_frame is not before
        yield self.ex.wait(finished,
                           "Схема завершила вычисление", 45)
        frame = self.panel._pipeline_frame
        entry = next(row for row in self.panel._pipeline_step_previews if row.get("id") == self.node(kind).id)
        self.ex.check("Пиксели результата совпадают с независимым расчётом", True,
            {"status": frame.normalized_status().value, "shape": list(frame.image.shape), "nested_runs": len(entry.get("nested_runs", []))},
            matches=np.array_equal(frame.image, expected) and len(entry.get("nested_runs", [])) == repetitions)
        self.ex.final_evidence.setdefault("computed_results", []).append({"kind": kind,
            "sha256": sha256(frame.image.tobytes()).hexdigest(), "nested_runs": repetitions})
        yield from self.checkpoint("computed")
        yield from self.open_gallery()
        yield from self.checkpoint("graph_returned")

    def compute(self):
        yield from self.close_settings()
        yield from self.run_graph("graph_subgraph", gamma_pixels(self.input_pixels, 0.5), 1)

    def publication(self):
        from ..state_audit import canvas_signature
        from screen_selector.cv.pipeline.method_graph_ui.models import graph_spec_semantic_digest
        from ..journeys.cv import run_ids
        return {"canvas": canvas_signature(self.ex.canvas), "runs": sorted(run_ids(self.ex, self.subject)),
            "frame": id(self.panel._pipeline_frame), "trace": [id(row) for row in self.panel._pipeline_step_previews],
            "graph": graph_spec_semantic_digest(self.graph.get_graph_spec())}

    def open_inspector(self, kind):
        from screen_selector.cv.pipeline.method_graph_ui.target_inspection_dialog import GraphTargetInspectionDialog
        view = self.graph.graph_view.view
        item = self.graph.graph_view._node_items[self.node(kind).id]
        view.ensureVisible(item)
        yield from self.actions.click(view.viewport(), position=lambda: view.mapFromScene(item.sceneBoundingRect().center()))
        self.baseline = self.publication()
        self.inspector = yield from self.dialogs.open(self.graph.inspect_output_btn, GraphTargetInspectionDialog, self.graph)

    def inspect(self):
        dialog = self.inspector
        yield from self.actions.click(dialog.run_btn)
        yield self.ex.wait(lambda: not dialog._running and dialog._snapshot is not None, "Выбранный выход вычислен", 45)
        frame = dialog._snapshot._pipeline_frame
        self.ex.check("Адресный запуск повторяет ожидаемый результат", True, frame.normalized_status().value,
                      matches=np.array_equal(frame.image, self.expected))
        view = dialog.previews.image_view
        evidence = {}
        def painted():
            nonlocal evidence
            evidence, matches = _rendered_preview(view)
            return matches
        yield self.ex.wait(painted, "Вычисленные пиксели нарисованы в видимом просмотре", 10)
        yield from self.point(view)
        self.ex.final_evidence.setdefault("rendered_previews", []).append(evidence)
        self.ex.check("Проверка выхода не меняет проект и основной результат", self.baseline, self.publication(),
                      matches=self.baseline == self.publication())

    def close_inspector(self):
        dialog = self.inspector
        yield from self.actions.key(dialog, Qt.Key.Key_Escape)
        yield self.ex.wait(lambda: not isValid(dialog) or not dialog.isVisible(), "Проверка выхода закрыта")
        self.ex.set_host(self.gallery)

    def clear_graph(self):
        view = self.graph.graph_view.view
        viewport = view.viewport()
        yield from self.actions.click(viewport, position=lambda: viewport.rect().topLeft() + QPoint(15, 15))
        yield from self.actions.key(view, Qt.Key.Key_A, modifiers=Qt.KeyboardModifier.ControlModifier)
        yield from self.actions.key(view, Qt.Key.Key_Delete)
        remaining = [node.node_type for node in self.graph.get_graph_spec().nodes]
        self.ex.check("Удалены операции; обязательные вход и выход сохранены", ["source_image", "result_output"],
                      remaining, matches=set(remaining) == {"source_image", "result_output"})

    def repeat(self):
        yield from self.clear_graph()
        yield from self.insert_fragment("bounded_repeat")
        yield from self.checkpoint("repeat_fragment")
        self.settings = yield from self.open_settings("graph_repeat")
        form = self.settings._control_widget
        control, _kind = form.arguments["gamma"]
        yield from self.number(control.primary_widget(), 0.75)
        yield from self.actions.click(form.tabs.tabBar(), position=lambda: form.tabs.tabBar().tabRect(1).center())
        yield from self.number(form.widgets["max_iterations"], 2)
        self.ex.check("Повтор ограничен двумя итерациями", 2, form.get_params()["max_iterations"],
                      matches=form.get_params()["max_iterations"] == 2)
        yield from self.checkpoint("repeat_configured")
        yield from self.close_settings()
        yield from self.checkpoint("run_repeat")
        yield from self.run_graph("graph_repeat", gamma_pixels(self.input_pixels, 0.75, 2), 2)

    def repeat_result(self):
        yield from self.inspect()

    def add_operation(self, kind):
        from screen_selector.cv.pipeline.method_graph_ui.quick_add_dialog import QuickAddNodeDialog
        dialog = yield from self.dialogs.open(self.graph.quick_add_btn, QuickAddNodeDialog, self.graph)
        yield from self.number(dialog.search_edit, kind)
        row = next((dialog.list_widget.item(i) for i in range(dialog.list_widget.count())
                    if dialog.list_widget.item(i).data(Qt.ItemDataRole.UserRole) == kind), None)
        if row is None:
            raise AssertionError("Missing operation " + kind)
        dialog.list_widget.scrollToItem(row)
        yield from self.actions.click(dialog.list_widget.viewport(), position=lambda: dialog.list_widget.visualItemRect(row).center())
        yield from self.dialogs.accept(dialog, dialog.add_button, self.gallery)
        yield from self.actions.click(self.graph.zoom_fit_btn)

    def python(self):
        yield from self.add_operation("python_code")
        dialog = yield from self.open_settings("python_code")
        yield from self.checkpoint("python_settings")
        widget = dialog._programmable_widget
        self.ex.check("Python представлен штатным редактором операции", True, widget.isVisible(), matches=widget.isVisible())
        yield from self.point(widget)
        self.settings = dialog

    def roi(self):
        yield from self.add_operation("roi_map")
        self.settings = yield from self.open_settings("roi_map")
        form = self.settings._control_widget
        yield from self.actions.click(form.tabs.tabBar(), position=lambda: form.tabs.tabBar().tabRect(1).center())
        yield from self.checkpoint("roi_settings")
        yield from self.checkpoint("roi_limit")
        yield from self.number(form.widgets["max_items"], 12)
        self.ex.check("Обработка объектов имеет явные ограничения и политику ошибок", True, sorted(form.widgets),
                      matches={"max_items", "padding", "on_error", "timeout_ms"} <= set(form.widgets))
        yield from self.point(form.widgets["on_error"])

    def python_source(self):
        dialog = self.code_dialog
        if dialog._host is None:
            raise PrerequisiteUnavailable(dialog._message.text())
        def ready():
            diagnostics = dialog._host.readiness_diagnostics()
            return diagnostics.get("bridge_ready") and diagnostics.get("configuration_applied")
        yield self.ex.wait(ready, "Редактор кода готов", 30)
        source = 'def process(inputs):\n    return {"image": inputs["image"].copy()}\n'
        yield from self.point(dialog._editor_widget)
        def code_pixels():
            pixmap = dialog._editor_widget.grab()
            pixels = _pixels(pixmap.toImage())
            scale = pixmap.devicePixelRatio()
            return pixels[:round(115 * scale), round(80 * scale):round(600 * scale), :3]
        blank = code_pixels().copy()
        owner = dialog._document_owner
        operation = owner.port.execute("replace", owner.document_id, text=source)["operation_ref"]
        yield self.ex.wait(lambda: owner.port.operation_status(operation)["state"] != "pending",
                           "Редактор подтвердил введённый код", 15)
        result = owner.port.operation_status(operation)
        self.ex.check("Код введён в текущий документ редактора", "completed", result,
                      matches=result["state"] == "completed")
        self.ex.check("Показан контракт функции Python", True, dialog.source(),
                      matches=dialog.source() == source)
        painted_pixels = 0
        def painted():
            nonlocal painted_pixels
            actual = code_pixels()
            if actual.shape != blank.shape:
                return False
            painted_pixels = int(np.count_nonzero(np.max(np.abs(actual.astype(np.int16) - blank), axis=2) > 40))
            return painted_pixels > 150
        yield self.ex.wait(painted, "Введённый код нарисован в редакторе", 10)
        self.ex.final_evidence["code_rendering"] = {"changed_text_pixels": painted_pixels,
            "source_sha256": sha256(source.encode()).hexdigest(), "operation": operation}
        yield from self.point(dialog._editor_widget)

    def finish(self):
        # Unconnected extension blocks must not execute in the selected result.
        yield from self.run_graph("graph_repeat", gamma_pixels(self.input_pixels, 0.75, 2), 2)
        executed = {row.get("id") for row in self.panel._pipeline_step_previews if row.get("runtime_state") == "executed"}
        self.ex.check("Неподключённые Python и ROI не исполняются", True, sorted(executed),
                      matches=self.node("graph_repeat").id in executed and
                      self.node("python_code").id not in executed and self.node("roi_map").id not in executed)
        self.ex.final_evidence["extensions"] = {"python_executed": False, "roi_executed": False,
                                               "scope": "settings_overview"}
        yield from self.actions.click(self.graph.zoom_fit_btn)
        yield from self.point(self.graph.graph_view.view.viewport())

    def restore_capture_source(self):
        pass  # No temporary alternative Canvas source; Capture owns the only file.


def functional_route(ex):
    ex.clock, ex.host = ActiveClock(), ex.selector
    ex.navigation = nav = GraphNavigation(ex)
    ex.final_evidence.update(shared_steps=list(STEP_IDS), functional_steps=[],
        presentation={"narration": False, "pointer_animation": False, "video": False, "staged_holds": False})
    for key in STEP_IDS:
        start = monotonic()
        row = {"step": key, "status": "running"}
        ex.final_evidence["functional_steps"].append(row)
        try:
            yield from nav.prepare(key)
            row["actions"] = yield from nav.present(key)
        except Exception as exc:
            row.update(status="failed", error=str(exc))
            raise
        row.update(status="passed", duration_seconds=round(monotonic() - start, 3))
        if ex.parameters.get("screenshots", True):
            row["screenshot"] = ex.screenshot(key)


class GraphWorkflowExecution(LiveJourneyExecution):
    def __init__(self, context, *, parameters, parent=None):
        super().__init__(context, scenario_id=FUNCTIONAL_ID, parameters=parameters,
                         journey=functional_route, parent=parent)
        self.timer.setInterval(10)

    def settle(self, seconds=0):
        raise AssertionError("The shared graph functional route cannot contain presentation delays")

    def set_host(self, host):
        self.host = host

    def screenshot(self, name):
        path = self.output / (name + ".png")
        host = getattr(self, "host", None) or self.selector
        if not host.grab().save(str(path)):
            raise AssertionError("Cannot save graph workflow evidence")
        return str(path)

    def _finish(self, error="", details="", *, blocked=False):
        from ..program_overview.capture_scope import project_capture_cleanup_result
        if self.done:
            return
        result = project_capture_cleanup_result(self, error, details, blocked=blocked)
        if result is not None:
            error, details, blocked = result
            super()._finish(error, details, blocked=blocked)
