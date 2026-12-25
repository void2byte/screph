"""Presentation decorates the same functional actions; the Lab owns processes."""
from pathlib import Path

from application_test_lab.journeys.base import PrerequisiteUnavailable
from application_test_lab.program_overview.execution import ProgramOverviewExecution
from .story import attach_narration, beats, document


class PluginFilmExecution(ProgramOverviewExecution):
    def __init__(self, context, *, scenario_id, parameters, parent=None):
        super().__init__(context, scenario_id=scenario_id, parameters=parameters,
                         parent=parent, journey=_journey, manage_canvas=True)
        self.prepare_scene = False
        self._film_current = None
        self._technical_wait = None

    def set_host(self, host):
        self.host = host
        if hasattr(self, "presentation"):
            self.presentation.set_host(host)

    def _finish(self, error="", details="", *, blocked=False):
        self._close_source_framing()
        # Reparent cursor/overlay before owned modal and Code windows drain.
        if hasattr(self, "presentation") and getattr(self, "selector", None) is not None:
            from shiboken6 import isValid
            if isValid(self.selector):
                self.set_host(self.selector)
        super()._finish(error, details, blocked=blocked)

    def film_cue(self, identity, *, window=None, target=None):
        if not self.parameters["presentation"]:
            return
        yield from self.film_barrier()
        if identity == "02":
            yield from self._visualization()
            return
        if identity == "07b":
            yield from self._result_inspection()
            return
        yield from self._begin_beat(identity, window or self.selector, target)

    def _begin_beat(self, identity, window, target=None):
        from application_test_lab.narration import start_speaking
        row = beats(self.parameters["narration_locale"])[identity]
        self.set_host(window)
        from PySide6.QtWidgets import QMainWindow
        if isinstance(window, QMainWindow):
            window.showMaximized()
        else:
            window.show()
        window.raise_()
        yield self.wait(window.isVisible, "Кадр фильма готов")
        if hasattr(window, "codegen_widget"):
            # Match the workspace's ordinary splitter controls to the subject
            # of this scene. A large file tree must not crowd out the document.
            window.codegen_widget.workspace_panel_actions["codegenProjectPanel"].setChecked(False)
            window.codegen_widget.workspace_panel_actions["codegenAgentPanel"].setChecked(identity != "04a")
            window.codegen_widget.chat_view.setVisible(identity not in ("04a", "04b"))
            if getattr(window, "runtime_console_dock", None) is not None:
                window.runtime_console_dock.close()
            sizes = [200, 700, 600] if identity in ("04b", "04c", "08") else [200, 1000, 300]
            window.codegen_widget._main_splitter.setSizes(sizes)
            from ide_interaction.codegen.editor_host.configuration import MonacoEditorConfiguration
            host = window.codegen_widget.editor_session_controller.host
            cfg = host.bridge.applied_configuration
            if cfg is not None:
                host.configure_editor(MonacoEditorConfiguration(
                    theme=cfg["theme"], font_size=cfg["fontSize"], tab_size=cfg["tabSize"],
                    insert_spaces=cfg["insertSpaces"], word_wrap="on",
                    minimap_enabled=cfg["minimapEnabled"], render_whitespace=cfg["renderWhitespace"],
                    bracket_pair_colorization=cfg["bracketPairColorization"], read_only=cfg["readOnly"]))
                yield self.wait(lambda: host.bridge.applied_configuration.get("wordWrap") == "on",
                                "Текст документа переносится по ширине редактора", 15)
            yield from self._focus_document(host, identity)
            if identity in ("04b", "04c"):
                from PySide6.QtGui import QTextCursor
                composer = window.codegen_widget.chat_input
                position = composer.toPlainText().find("Создай учебное расширение")
                if position >= 0:
                    cursor = composer.textCursor()
                    cursor.setPosition(position)
                    composer.setTextCursor(cursor)
                    composer.ensureCursorVisible()
            yield self.settle(self.presentation.timing.panel_resize)
        if window is self.selector and hasattr(self, "panel_focus") and self.canvas.has_source_image():
            if not hasattr(self, "_source_framing"):
                from application_test_lab.guided_tour.panel_focus import FullSourceFraming
                from .fixtures import WIDTH, HEIGHT
                self._source_framing = FullSourceFraming(self, (WIDTH, HEIGHT))
                self._source_framing.install()
                focus = self.presentation.panel_focus
                self._presentation_resize_before = focus.after_resize if focus else None
                if focus:
                    focus.after_resize = self._source_framing.fit
                self.defer(self._close_source_framing)
            self._source_framing.fit()
            yield self.wait(self._source_framing.visible, "Учебный снимок целиком виден в Canvas")
        self._film_current = identity
        self.recording.start_step({"id": "plugin-film-" + identity}, row["speech"], record=True)
        self.presentation.present(row["title"], row["screenText"])
        if identity == "03d" and hasattr(window, "objective"):
            self._focus_objective(window.objective)
        if target is not None:
            yield from self.presentation.point(target)
        if identity in ("01", "10") and window is self.selector:
            # These scenes explain the compact built-in CNC header. Leave
            # enough space for the actual table, rather than a tall tool dock.
            from PySide6.QtCore import Qt
            window.resizeDocks([window.capture_dock], [round(window.height() * 0.40)],
                               Qt.Orientation.Vertical)
            yield self.settle(self.presentation.timing.panel_resize)
            self._source_framing.fit()
            yield self.wait(self._source_framing.visible,
                            "Стол и заготовки видны в обзорном кадре")
        start_speaking(self, row["speech"])

    def _focus_document(self, host, identity):
        snapshot = host.snapshot()
        if snapshot is None or identity not in ("04b", "05b", "05c"):
            return
        needles = {"04b": "Создай учебное расширение", "05b": ".preview_pipeline(",
                   "05c": "## Выполненные проверки"}
        lines = snapshot.current_text.splitlines()
        matches = [index + 1 for index, line in enumerate(lines) if needles[identity] in line]
        if not matches:
            return
        from PySide6.QtCore import QObject
        answers = []
        def acknowledge(event):
            if event.kind == "rangeRevealed":
                answers.append(event.payload)
        connection = host.qt_bridge.event_received.connect(acknowledge)
        try:
            line = matches[0]
            request = host.reveal_range(snapshot.document_id, line, 1, line, 1,
                                        expected_version=snapshot.version, focus=False)
            yield self.wait(lambda: any(row.get("requestId") == request and row.get("success")
                                        for row in answers), "В редакторе виден обсуждаемый фрагмент", 15)
        finally:
            QObject.disconnect(connection)

    def _close_source_framing(self):
        framing = getattr(self, "_source_framing", None)
        if framing is None:
            return
        framing.close()
        focus = self.presentation.panel_focus
        if focus is not None:
            focus.after_resize = self._presentation_resize_before

    def film_barrier(self):
        if not self.parameters["presentation"] or self._film_current is None:
            return
        if self._film_current == "03d" and hasattr(self.host, "objective"):
            # Insertion leaves the caret at the end of the technical request.
            # Return to its task description while that description is spoken.
            self._focus_objective(self.host.objective)
        from application_test_lab.narration import finish_speaking
        yield from finish_speaking(self)
        self.recording.check()
        identity = self._film_current
        shot = self.screenshot("scene-" + identity) if self.parameters["screenshots"] else ""
        self.recording.end_step()
        self.final_evidence["overview_scenes"].append({"surface": "plugin-film-" + identity,
                                                     "status": "passed", "screenshot": shot})
        self._film_current = None

    @staticmethod
    def _focus_objective(editor):
        cursor = editor.textCursor()
        cursor.setPosition(max(0, editor.toPlainText().find("Пользователь загружает")))
        editor.setTextCursor(cursor)
        editor.centerCursor()

    def _movie_time(self):
        recording = getattr(self, "recording", None)
        if recording is None or recording.current is None:
            return None
        return sum(row["duration"] for row in recording.segments) + self.clock.elapsed() - recording.current["start"]

    def technical_wait_start(self, label):
        if self._technical_wait is not None:
            raise RuntimeError("Technical waits must not overlap")
        moment = self._movie_time()
        self._technical_wait = {"label": label, "start": moment}

    def technical_wait_end(self):
        if self._technical_wait is None:
            raise RuntimeError("No technical wait is active")
        row, self._technical_wait = self._technical_wait, None
        row["end"] = self._movie_time()
        if row["start"] is not None and row["end"] is not None:
            self.final_evidence.setdefault("technical_waits", []).append(row)

    def connection_dialog_gate(self, dialog):
        """Keep the genuine trust confirmation visible before its owned click."""
        if not self.parameters["presentation"]:
            return True
        if not hasattr(self, "_trust_shot"):
            self._trust_started = self.clock.elapsed()
            self.context.dialog_guard.defer_dialog(dialog, 60)
            self.defer(self.context.dialog_guard.release_dialog, dialog)
            self.set_host(dialog)
            self._trust_shot = self.screenshot("trust-confirmation")
        voice = getattr(self, "demo_narration", None)
        if voice is not None and voice.error:
            raise RuntimeError(voice.error)
        if (voice is not None and voice.busy) or self.clock.elapsed() - self._trust_started < 3:
            return False
        self.final_evidence["filmed_trust_confirmation"] = {
            "screenshot": self._trust_shot, "hold_seconds": self.clock.elapsed() - self._trust_started,
            "caption": dialog.windowTitle(), "actual_dialog": True}
        self.set_host(self.manager)
        self.context.dialog_guard.release_dialog(dialog)
        return True

    def _visualization(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtWidgets import QDialog, QVBoxLayout
        from PySide6.QtWebEngineWidgets import QWebEngineView
        path = Path(__file__).resolve().parents[2] / "experiments/plugin_authoring_film/visualization/standalone.html"
        if not path.is_file():
            raise PrerequisiteUnavailable(
                "The explanatory diagram of this film is not part of the source tree: " + str(path))
        dialog = QDialog(self.selector)
        dialog.setWindowTitle(self.tr("Как расширение связано с обработкой"))
        dialog.setObjectName("pluginFilmExplanation")
        view = QWebEngineView(dialog)
        QVBoxLayout(dialog).addWidget(view)
        ready = []
        view.loadFinished.connect(ready.append)
        view.load(QUrl.fromLocalFile(str(path)))
        dialog.resize(1200, 760)
        dialog.show()
        self.defer(dialog.deleteLater)
        self.defer(dialog.close)
        yield self.wait(lambda: bool(ready), "Поясняющая схема загружена", 30)
        if not ready[-1]:
            raise RuntimeError("Could not load the film visualization")
        yield from self._javascript_ready(view, "window.filmReady === true", "Визуализация готова")
        import json
        view.page().runJavaScript("window.setFilmLocale(" + json.dumps(self.parameters["narration_locale"]) + ")")
        yield from self._javascript_ready(view,
            "window.getFilmLocale() === " + json.dumps(self.parameters["narration_locale"]),
            "Язык поясняющей визуализации выбран")
        view.page().runJavaScript("window.setFilmStep(0)")
        yield from self._javascript_ready(view, "window.getFilmStep() === 0",
                                          "Показ начинается со всех найденных объектов")
        yield from self._begin_beat("02", dialog)
        voice = getattr(self, "demo_narration", None)
        if voice is not None:
            yield self.wait(lambda: voice.audio.player.duration() > 0, "Длительность реплики известна", 15)
            interval = voice.audio.player.duration() / 3000
        else:
            interval = 3.0
        for step in (1, 2):
            yield self.settle(interval)
            view.page().runJavaScript(f"window.setFilmStep({step})")
            yield from self._javascript_ready(view, f"window.getFilmStep() === {step}",
                                              "Переход поясняющей схемы завершён")
        yield from self.film_barrier()
        self.set_host(self.selector)
        dialog.close()

    def _javascript_ready(self, view, expression, label):
        state = {"pending": False, "value": False}
        def answer(value):
            # Qt 6.6 can return an empty string for a JavaScript boolean.
            # A JSON string preserves the result across that binding boundary.
            state.update(pending=False, value=value == "true")
        def probe():
            if state["value"]:
                return True
            if not state["pending"]:
                state["pending"] = True
                view.page().runJavaScript(f"JSON.stringify(Boolean({expression}))", 0, answer)
            return False
        yield self.wait(probe, label, 30)

    def _result_inspection(self):
        """Use the native large preview to keep all six contours legible."""
        from shiboken6 import isValid
        from screen_selector.cv.pipeline.result_identity import displayed_publication
        before = displayed_publication(self.panel)
        yield from self.presentation.click(self.panel.preview_popup_button)
        yield self.wait(lambda: self.panel.preview._preview_popup is not None
                        and self.panel.preview._preview_popup.isVisible(),
                        "Настоящий результат открыт в крупном предпросмотре", 15)
        popup = self.panel.preview._preview_popup
        self.defer(lambda: popup.close() if isValid(popup) else None)
        yield from self._begin_beat("07b", popup, popup.viewer)
        yield from self.film_barrier()
        if (self.panel.context_ports.jobs.is_running
                or displayed_publication(self.panel) != before):
            raise AssertionError("Inspecting the saved result unexpectedly executed CV")
        self.set_host(self.selector)
        popup.close()

    def film_ending(self):
        """Record the approved silent return after the CNC-example speech."""
        self.set_host(self.selector)
        self._source_framing.fit()
        yield self.wait(self._source_framing.visible, "Итоговый учебный снимок виден целиком")
        from application_test_lab.guided_tour.mask_focus import _mask_tile, _tile_preview
        final_run = self.final_evidence["cv_run"]["cv_run_id"]
        yield self.wait(lambda: _tile_preview(_mask_tile(self.selector, final_run)) is not None,
                        "В итоговом кадре сохранён результат проверенного запуска", 15)
        # Canvas owns a cursor-action hint separately from the native cursor.
        # Suppress it only for the final hold and restore the in-memory choice
        # on cleanup; moving QCursor alone does not dismiss this child widget.
        from shiboken6 import isValid
        view = self.selector.canvas_view
        hints_before = view.cursor_hints_enabled
        view.set_cursor_hints_enabled(False)
        self.defer(lambda: view.set_cursor_hints_enabled(hints_before) if isValid(view) else None)
        yield self.wait(lambda: not view.cursor_action_hint.isVisible(),
                        "Подсказка курсора не перекрывает итоговый снимок", 5)
        self.recording.start_step({"id": "plugin-film-ending"}, "", record=True)
        ending = beats(self.parameters["narration_locale"])["10"]
        self.presentation.present(ending["title"], ending["screenText"])
        from PySide6.QtCore import QPoint
        from PySide6.QtGui import QCursor
        QCursor.setPos(self.selector.mapToGlobal(QPoint(8, 8)))
        # Editorial hold from the approved final-frame instruction.
        yield self.settle(3)
        self.recording.check()
        shot = self.screenshot("scene-ending")
        self.recording.end_step()
        self.final_evidence["overview_scenes"].append({
            "surface": "plugin-film-ending", "status": "passed", "screenshot": shot})


def _journey(ex):
    from .workflow import author, exercise_and_refine, exercise_final
    from .language import prepare_language
    yield from prepare_language(ex)
    if ex.parameters["presentation"]:
        from application_test_lab.guided_tour.clock import ActiveClock
        from application_test_lab.guided_tour.recording import TourRecording
        from application_test_lab.journeys.agent_demo_presentation import DemoPresentation
        ex.clock, ex.host = ActiveClock(), ex.selector
        ex.selector.showMaximized()
        yield ex.wait(ex.selector.isMaximized, "Окно развёрнуто для фильма", 10)
        ex.presentation = DemoPresentation(ex, ex.host)
        ex.cursor, ex.overlay = ex.presentation.cursor, ex.presentation.overlay
        ex.recording = TourRecording(ex, video=ex.parameters["record_video"], viewport=(1600, 900),
                                     fps=int(ex.parameters["video_fps"]), max_bytes=4_000_000_000)
        ex.defer(ex.recording.close)
        attach_narration(ex)
        ex.final_evidence.update(movie_manifest=str(ex.output / "movie.json"),
                                 screenplay_sha256=document(ex.parameters["narration_locale"])[1], overview_scenes=[])
    if ex.parameters["phase"] == "pickup":
        from .pickups import journey
    else:
        journey = {"author": author, "refine": exercise_and_refine, "verify": exercise_final}[ex.parameters["phase"]]
    yield from journey(ex)
    yield from ex.film_barrier()
    if ex.parameters["presentation"] and ex.parameters["phase"] == "verify":
        yield from ex.film_ending()
    if hasattr(ex, "recording"):
        ex.recording.close()
