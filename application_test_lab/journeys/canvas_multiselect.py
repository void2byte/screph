"""Real Ctrl/Shift clicks and one transaction moving two frames."""
from PySide6.QtCore import QCoreApplication, QPoint, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QAbstractButton, QApplication

from ..canvas.geometry import same_bounds
from ..demo_timing import emit_timing
from ..demo_gestures import click_widget
from ..guided_tour.clock import ActiveClock
from ..guided_tour.introduction import show_introduction
from ..guided_tour.overlay import CanvasTarget
from ..guided_tour.recording import TourRecording, image_digest
from ..narration import finish_speaking
from .agent_demo_presentation import DemoPresentation
from .base import PrerequisiteUnavailable
from .custom_method_demo import CustomMethodDemoExecution
from .canvas_multiselect_content import DESCRIPTIONS

INITIAL_BOUNDS = ((60, 80, 180, 180), (250, 80, 370, 180), (450, 230, 550, 310))
FINAL_BOUNDS = ((84, 104, 204, 204), (274, 104, 394, 204), INITIAL_BOUNDS[2])


def fixture_image():
    image = QImage(640, 360, QImage.Format.Format_RGBA8888)
    image.fill(QColor(235, 238, 242))
    painter = QPainter(image)
    try:
        for x1, y1, x2, y2 in FINAL_BOUNDS:
            painter.fillRect(x1, y1, x2-x1, y2-y1, QColor(65, 94, 119))
            painter.fillRect(x1+16, y1+16, 18, 18, QColor(235, 238, 242))
    finally:
        painter.end()
    return image


class CanvasMultiSelectExecution(CustomMethodDemoExecution):
    """The shared recording/voice/cleanup owner; no extra player or worker."""

    def cancel(self):
        super().cancel()
        if self.advancing and getattr(self, "_geometry_confirmation_pending", False):
            dialog = QApplication.activeModalWidget()
            if dialog is not None and dialog.objectName() == "canvasGeometryChangeDialog":
                # QDialog is a separate window; QWidget.isAncestorOf does not
                # reliably establish ownership across that window boundary.
                owner = dialog.parentWidget()
                while owner is not None and owner is not self.selector:
                    owner = owner.parentWidget()
                if owner is self.selector:
                    dialog.reject()


class MultiSelectScene:
    def __init__(self, ex):
        self.ex, self.canvas = ex, ex.canvas
        self.subjects = []
        self.before_move = None
        workspace = ex.selector.canvas_workspace
        if len(workspace.panes()) != 1 or ex.selector.canvas_presentation_controller.assignment("primary") != "source":
            raise PrerequisiteUnavailable("Для учебной правки нужно одно окно Canvas с исходным изображением.")
        state = ex.selector.saveState()
        ex.defer(ex.selector.restoreState, state)
        self.original_ids = set(self.canvas.elements_map)
        self.original_edges = set(self.canvas.edges_map)
        self.original_features = set(self.canvas.features_map)
        self.original_groups = set(self.canvas.markup_groups_cache)

    def positions(self):
        return tuple(tuple(self.ex.scene.bounds(subject)) for subject in self.subjects)

    def verify_positions(self, expected):
        actual = self.positions()
        self.ex.check("Положения всех трёх рамок", expected, actual,
                      matches=len(actual) == len(expected) and all(
                          same_bounds(a, b) for a, b in zip(actual, expected, strict=True)))
        self.ex.check("Исходное изображение не изменено", self.source_digest,
                      image_digest(self.canvas.image_source.image),
                      matches=image_digest(self.canvas.image_source.image) == self.source_digest)

    def verify_selection(self, indices):
        expected = {self.subjects[index] for index in indices}
        actual = set(self.canvas.selection_set)
        self.ex.check("Состав временного набора", sorted(s.id for s in expected),
                      sorted(s.id for s in actual), matches=actual == expected)
        visible = set(self.ex.scene.view.multi_selected_element_ids)
        self.ex.check("Canvas показывает тот же набор", sorted(s.id for s in expected),
                      sorted(visible), matches=visible == {s.id for s in expected})

    def point(self, x, y):
        scene, presentation = self.ex.scene, self.ex.presentation
        viewport = self.ex.selector.active_scroll_area.viewport()
        position = viewport.mapFromGlobal(scene.view.mapToGlobal(scene.point(x, y)))
        if not viewport.rect().contains(position):
            raise RuntimeError("Точка учебного действия находится вне окна просмотра")
        target = CanvasTarget(scene, x, y)
        presentation.overlay.avoid(target.rect().translated(target.mapTo(self.ex.host, QPoint())))
        duration = presentation.cursor.point(lambda: target, round(presentation.timing.pointer_move * 1000),
            reduced_motion=self.ex.parameters["reduced_motion"]) / 1000
        emit_timing(self.ex, "pointer_start", target="Canvas", x=x, y=y)
        yield self.ex.settle(duration)
        emit_timing(self.ex, "pointer_end", target="Canvas", x=x, y=y)

    def click(self, index, modifiers=Qt.KeyboardModifier.NoModifier):
        bounds = self.ex.scene.bounds(self.subjects[index])
        x, y = (bounds[0]+bounds[2])/2, (bounds[1]+bounds[3])/2
        yield from click_widget(
            self.ex.presentation, self.ex.scene.view,
            move=lambda _widget: self.point(x, y),
            position=lambda: self.ex.scene.point(x, y), modifiers=modifiers)

    def source(self):
        from screen_selector.selector.domain.image_source import CanvasImageSource
        image = fixture_image()
        self.source_digest = image_digest(image)
        self.canvas.set_image_source(CanvasImageSource.from_qimage(image))
        names = (QCoreApplication.translate("ApplicationTestLabCatalog", "Левая рамка"),
                 QCoreApplication.translate("ApplicationTestLabCatalog", "Правая рамка"),
                 QCoreApplication.translate("ApplicationTestLabCatalog", "Контрольная рамка"))
        self.subjects = [self.ex.scene.add("ordinary", bounds, name=name)
                         for bounds, name in zip(INITIAL_BOUNDS, names, strict=True)]
        self.ex.selector.capture_dock.hide()
        self.ex.selector.info_dock.hide()
        yield from self.ex.presentation.click(self.ex.selector.canvas_workspace.fit_all_button)
        tool = self.ex.selector.findChild(QAbstractButton, "ToolsPanelModeButton_select")
        yield from self.ex.presentation.click(tool)
        self.verify_positions(INITIAL_BOUNDS)
        self.ex.final_evidence["fixture"] = {"prepared_markup": True,
            "source_sha256": self.source_digest, "bounds": INITIAL_BOUNDS,
            "subject_ids": [s.id for s in self.subjects]}

    def explain_source(self):
        # Show the two offsets, then the already aligned control object.
        for x, y in ((60, 80), (250, 80), (500, 270)):
            yield from self.point(x, y)
            yield self.ex.settle(self.ex.presentation.timing.region_dwell)

    def select(self):
        yield from self.click(0, Qt.KeyboardModifier.ControlModifier)
        self.verify_selection((0,))
        yield from self.click(1, Qt.KeyboardModifier.ShiftModifier)
        self.verify_selection((0, 1))
        yield from self.click(0, Qt.KeyboardModifier.ShiftModifier)
        self.verify_selection((0, 1))

    def toggle(self):
        yield from self.click(1, Qt.KeyboardModifier.ControlModifier)
        self.verify_selection((0,))
        self.verify_positions(INITIAL_BOUNDS)
        yield from self.click(1, Qt.KeyboardModifier.ControlModifier)
        self.verify_selection((0, 1))

    def drag(self, start, end):
        yield from self.point(*start)
        scene, cursor = self.ex.scene, self.ex.cursor
        held = list(start)
        released = False
        yield self.ex.settle(self.ex.presentation.timing.before_click)
        scene.press(*start)
        try:
            def move(progress):
                held[:] = [a+(b-a)*progress for a, b in zip(start, end, strict=True)]
                scene.move(*held, held=True)
            cursor.trace(lambda _p: CanvasTarget(scene, *held),
                round(self.ex.presentation.timing.drag * 1000), on_progress=move,
                reduced_motion=self.ex.parameters["reduced_motion"])
            yield self.ex.wait(lambda: not cursor.tracing, "Перемещение рамок завершено",
                               self.ex.presentation.timing.drag + 5)
            if cursor.trace_error:
                raise RuntimeError(cursor.trace_error)
            scene.release(*end)
            released = True
            yield self.ex.settle(self.ex.presentation.timing.feedback)
        finally:
            cursor.stop()
            if not released:
                scene.key(Qt.Key.Key_Escape)
                scene.release(*held)

    def move(self):
        self.verify_selection((0, 1))
        self.before_move = self.ex.scene.history.stack.index()
        self.ex._geometry_confirmation_pending = True
        try:
            with self.ex.scene.accept_geometry_change():
                yield from self.drag((120, 130), (144, 154))
        finally:
            self.ex._geometry_confirmation_pending = False
        self.verify_positions(FINAL_BOUNDS)
        self.verify_selection((0, 1))
        index = self.ex.scene.history.stack.index()
        self.ex.check("Одно перемещение — одна запись истории", self.before_move+1,
                      index, matches=index == self.before_move+1)
        self.corrected = self.positions()
        emit_timing(self.ex, "drag_end", start=[120, 130], end=[144, 154],
                    action="move_selected_frames")
        self.ex.final_evidence["move"] = {"before": INITIAL_BOUNDS,
            "after": self.corrected, "history_entries_added": index-self.before_move,
            "unselected_unchanged": self.corrected[2] == INITIAL_BOUNDS[2]}

    def undo(self):
        yield from self.point(144, 154)
        yield from self._history_shortcut(Qt.KeyboardModifier.ControlModifier,
                                         self.before_move)
        self.verify_positions(INITIAL_BOUNDS)
        index = self.ex.scene.history.stack.index()
        self.ex.check("Отмена вернула обе рамки одной командой", self.before_move,
                      index, matches=index == self.before_move)

    def redo(self):
        yield from self._history_shortcut(
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
            self.before_move + 1)
        self.verify_positions(self.corrected)
        index = self.ex.scene.history.stack.index()
        self.ex.check("Повтор вернул то же исправление", self.before_move+1,
                      index, matches=index == self.before_move+1)

    def _history_shortcut(self, modifiers, expected_index):
        # WindowShortcut delivery requires activation to have completed. The
        # recorded undo hold can lose activation before the next scene; an
        # immediate keyPress after activateWindow() can then be discarded.
        view = self.ex.scene.view
        self.ex.selector.raise_()
        self.ex.selector.activateWindow()
        view.setFocus(Qt.FocusReason.OtherFocusReason)
        yield self.ex.wait(
            lambda: self.ex.selector.isActiveWindow() and view.hasFocus(),
            "Canvas активен для команды истории", 5)
        yield from self.ex.presentation.key(view, Qt.Key.Key_Z, modifiers=modifiers)
        yield self.ex.wait(
            lambda: self.ex.scene.history.stack.index() == expected_index,
            "Команда клавиатуры изменила состояние истории", 5)

    def single(self):
        yield from self.click(0)
        self.verify_selection(())
        self.ex.check("Обычный клик выбирает один активный объект", self.subjects[0].id,
                      self.canvas.selection_subject.id,
                      matches=self.canvas.selection_subject == self.subjects[0])
        expected = self.original_ids | {s.id for s in self.subjects}
        self.ex.check("Объекты не удалены и не созданы заново", sorted(expected),
                      sorted(self.canvas.elements_map), matches=set(self.canvas.elements_map) == expected)
        unchanged = (set(self.canvas.edges_map) == self.original_edges
                     and set(self.canvas.features_map) == self.original_features
                     and set(self.canvas.markup_groups_cache) == self.original_groups)
        self.ex.check("Набор не создал связей, признаков или групп", True, unchanged, matches=unchanged)
        self.verify_positions(self.corrected)
        self.ex.final_evidence["temporary_selection_cleared"] = True


def canvas_multiselect(ex):
    ex.clock = ActiveClock()
    ex.host = ex.selector
    ex.presentation = DemoPresentation(ex, ex.host)
    ex.cursor, ex.overlay = ex.presentation.cursor, ex.presentation.overlay
    ex.overlay.badge.setText(QCoreApplication.translate("ApplicationTestLabCatalog", "Правка нескольких рамок"))
    ex.recording = TourRecording(ex, video=ex.parameters["record_video"],
                                viewport=(1600, 1000), fps=int(ex.parameters["video_fps"]))
    ex.defer(ex.recording.close)
    ex.descriptions = {key: (QCoreApplication.translate("ApplicationTestLabCatalog", title),
                            QCoreApplication.translate("ApplicationTestLabCatalog", text))
                       for key, title, text in DESCRIPTIONS}
    for name in ("auto_recalculate_result_chk", "auto_apply_future_chk"):
        ex.preserve_check(getattr(ex.panel, name), False)
    scene = MultiSelectScene(ex)
    ex.final_evidence.update(movie_manifest=str(ex.output / "movie.json"),
        tour_report=str(ex.output / "tour-report.json"), multiselect_scenes=[])
    yield from show_introduction(ex, ex.scenario_id, settle=ex.settle)
    # Show the three prepared boxes before describing which ones are wrong.
    yield from scene.source()
    actions = (scene.explain_source, scene.select, scene.toggle, scene.move, scene.undo, scene.redo, scene.single)
    for (key, _title, text), action in zip(DESCRIPTIONS, actions, strict=True):
        from application_test_lab.demo_errors import SceneFailure
        outcome = yield from ex.present_scene(key, action)
        if isinstance(outcome, SceneFailure):
            ex.recording.end_step()
            continue
        if ex.parameters["show_hints"] and not ex.parameters["narration_enabled"]:
            yield ex.settle(max(4, len(text.split()) / 2.5) * 100 / ex.parameters["speed_percent"])
        screenshot = ex.screenshot("multiselect-" + key) if ex.parameters["screenshots"] else ""
        ex.final_evidence["multiselect_scenes"].append({"step": key, "screenshot": screenshot,
            "bounds": scene.positions(), "selected_ids": [s.id for s in ex.canvas.selection_set]})
        ex.recording.end_step()
    ex.recording.close()
