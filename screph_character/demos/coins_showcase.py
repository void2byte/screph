"""Character sidecar for the existing thirteen-scene coins demonstration.

The original workflow still owns every product action, narration barrier and
result check. Choreography adds no yields or waits to those actions.
"""
from __future__ import annotations

import json
import traceback

from PySide6.QtCore import QRectF
from PySide6.QtWidgets import QAbstractButton

from application_test_lab.applied_cv_demo.canvas_workflow import CoinsWorkflow, verify_feature_crop
from application_test_lab.applied_cv_demo.content import DEFINITIONS
from application_test_lab.applied_cv_demo.execution import AppliedCVExecution
from application_test_lab.program_overview.execution import present_scenes

from .borrowed_control import BorrowedControl
from .showcase_director import CharacterDirector
from .activity_presentation import ActivityPresentation
from ..activity_following import ActivityFollower


SOURCE_SCENARIO = "demo.applied-coins"


def character_coins(ex):
    definition = DEFINITIONS[SOURCE_SCENARIO]
    yield from present_scenes(ex, definition.scenes, CharacterCoinsWorkflow, definition.title)


class CharacterCoinsExecution(AppliedCVExecution):
    owns_demonstration_character = True
    def __init__(self, context, *, parameters, parent=None):
        super().__init__(context, scenario_id=SOURCE_SCENARIO, parameters=parameters, parent=parent)
        self.journey = character_coins
        self.character = None
        self._cues = []
        self._character_host = None
        self._borrowed = None
        self._audio_binding = None
        self.activity = None
        self._greeting_scheduled = False
        self.timer.setInterval(25)

    def later(self, delay, kind, target=None, **options):
        self._cues.append((self.clock.elapsed()+delay, kind, target, options))
        self._cues.sort(key=lambda row: row[0])

    def _character_frame(self):
        director = self.character
        if director is None or self.done:
            return
        host = self.host
        if host is not self._character_host:
            self._cues.clear()
            if self.activity is not None:
                self.activity.reset()
            director.set_host(host)
            self._character_host = host
            if host.objectName() == "demoIntroductionDialog":
                director.scene = "introduction"
                if not self._greeting_scheduled:
                    self.later(1.3, "wave", seconds=1.8)
                    self._greeting_scheduled = True
                self.later(3.3, "depth", scale=3.2, hold=1.3)
                self.later(8.8, "boost", seconds=.5)
                self.later(9.5, "jump", seconds=.9)
            elif hasattr(host, "transcript"):
                self.later(1.3, "observe", host.transcript)
        voice = getattr(self, "demo_narration", None)
        if voice is not None and voice.path is not None:
            binding = (voice.audio.player, voice.path)
            if binding != self._audio_binding:
                director.bind_audio(voice.audio.player, (voice.path,))
                self._audio_binding = binding
        director.advance()
        if self.clock.paused:
            return
        now = self.clock.elapsed()
        while self._cues and self._cues[0][0] <= now:
            _, kind, target, options = self._cues.pop(0)
            if callable(target):
                target = target()
            director.cue(kind, target, **options)
        if self.activity is not None:
            self.activity.advance()

    def _advance(self):
        try:
            self._character_frame()
            super()._advance()
            self._character_frame()
        except Exception as error:
            self._finish(str(error), traceback.format_exc())

    def begin_character_scene(self, scene):
        self._cues.clear()
        if self.activity is not None:
            self.activity.clear_scopes()
        if self.character is not None:
            self.character.clear_scene()
            self.character.scene = scene
        self.restore_button()

    def restore_button(self):
        if self._borrowed is not None:
            self._borrowed.close()
            self._borrowed = None

    def _finish(self, error="", details="", *, blocked=False):
        if self.character is not None:
            self._cues.clear()
            activity_rows = list(self.activity.records) if self.activity is not None else []
            activity_diagnostics = dict(self.activity.diagnostics) if self.activity is not None else {}
            if self.activity is not None:
                self.activity.reset()
            self.character.close()
            self.restore_button()
            rows = self.character.report()
            report = dict(source_scenario=SOURCE_SCENARIO, extra_animation_waits=0,
                          actions=rows, activity=activity_rows, activity_diagnostics=activity_diagnostics,
                          speech_score=list(self.character.score.records),
                          cancelled=bool(self.cancel_requested))
            report_path = self.output / "character-report.json"
            report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            self.final_evidence["character_report"] = str(report_path)
        super()._finish(error, details, blocked=blocked)


class CharacterCoinsWorkflow(CoinsWorkflow):
    def __init__(self, ex):
        super().__init__(ex)
        ex.character = CharacterDirector(ex)
        ex.cursor.setProperty("robotSurfaceOverlay", True)
        ex.overlay.setProperty("robotSurfaceOverlay", True)
        ex.activity = ActivityFollower(lambda: ex.character.actor, lambda: ex.clock.elapsed(),
            move=lambda anchor, *, seconds: ex.character.cue("travel", destination=anchor, seconds=seconds)["accepted"])
        ex.presentation = ActivityPresentation(ex.presentation, ex.activity)
        (ex.output / "character").mkdir(exist_ok=True)
        ex.defer(ex.restore_button)
        ex.defer(ex.character.close)
        self._asset_presented = False

    def prepare(self, surface):
        self.ex.begin_character_scene(surface)
        if surface == "coins.result":
            # Let the route's existing preparation pause settle the new layout
            # before the mask is captured and carried.
            self.ex._borrowed = BorrowedControl(self.panel.apply_now_btn)
        yield from super().prepare(surface)

    def present(self, surface):
        ex, director = self.ex, self.ex.character
        # Commands share the existing actions/narration interval, never an
        # additional wait. A following scene revokes any unfinished decoration.
        if surface == "coins.geometry":
            ex.later(2., "point", lambda: ex.selector.findChild(
                QAbstractButton, "ToolsPanelShapeButton_ellipse"))
        elif surface == "coins.feature":
            director.cue("emotion", name="curious", seconds=2.)
        elif surface == "coins.history":
            director.cue("emotion", name="surprised", seconds=1.4)
        elif surface == "coins.relation":
            director.cue("peace", seconds=1.8)
        elif surface == "coins.configure":
            director.cue("observe", self.panel.single_method_box)
        elif surface == "coins.first":
            director.cue("emotion", name="focused", seconds=2.)
        elif surface == "coins.adjust":
            director.cue("present", self.panel.method_params_editor.parameter_widget("param2"),
                         hold=.8, scale=3.)
        elif surface == "coins.result":
            # The full preview may be clipped by its scroll area. Carry the
            # visible action button while the verified mask stays readable.
            director.cue("present", self.panel.apply_now_btn, hold=1.2, scale=2.6)
            ex.later(5.5, "push", self.panel.apply_now_btn)
        elif surface == "coins.save":
            director.cue("thumbs_up", seconds=2.)
        result = yield from super().present(surface)
        if surface == "coins.history":
            director.cue("reaction", name="success")
        elif surface == "coins.geometry":
            director.cue("thumbs_up", seconds=1.8)
        return result

    def parameter(self, name, value):
        result = yield from super().parameter(name, value)
        if self.surface == "coins.configure" and name == "min_dist":
            self.ex.character.cue("present", self.panel.method_params_editor.parameter_widget(name),
                                  hold=.8, scale=3.)
        return result

    def apply(self, key):
        flow = super().apply(key)
        token = self.ex.activity.begin(self.panel.preview, kind="compute")
        pointed = False
        try:
            while True:
                try:
                    step = next(flow)
                except StopIteration as completed:
                    return completed.value
                target = self.panel.apply_now_btn
                if not pointed and target.isVisibleTo(self.ex.host):
                    receipt = self.ex.character.cue("point", target)
                    pointed = receipt["accepted"]
                yield step
        finally:
            flow.close()
            self.ex.activity.end(token)

    def draw(self, kind, shape, bounds):
        view = self.ex.scene.view
        def region():
            a = self.ex.scene.point(*bounds[:2])
            b = self.ex.scene.point(*bounds[2:])
            return QRectF(a, b).normalized().intersected(QRectF(view.rect()))
        token = self.ex.activity.begin(view, kind="draw", region=region)
        try:
            return (yield from super().draw(kind, shape, bounds))
        finally:
            self.ex.activity.end(token)

    def point_canvas(self, x, y):
        # A local region of the real Canvas widget, not a substitute QWidget.
        view = self.ex.scene.view
        def region():
            point = self.ex.scene.point(x, y)
            return QRectF(point.x()-5, point.y()-5, 10, 10)
        self.ex.character.cue("observe", view, region=region)
        token = self.ex.activity.begin(view, kind="canvas", region=region)
        try:
            return (yield from super().point_canvas(x, y))
        finally:
            self.ex.activity.end(token)

    def assets(self):
        flow = super().assets()
        try:
            while True:
                try:
                    step = next(flow)
                except StopIteration as completed:
                    return completed.value
                widget = self.ex.selector.feature_assets_review_widget
                payload = widget._current_payload or {}
                if (not self._asset_presented and payload.get("feature_id") == self.detail.id
                        and payload.get("role") == "crop" and payload.get("path")
                        and not payload.get("needs_repair") and widget.preview_label.isVisible()):
                    verify_feature_crop(payload["path"], self.asset.image, self.detail_bounds,
                                        output=self.ex.output)
                    self._asset_presented = True
                    self.ex.character.cue("present", widget.preview_label, hold=1., scale=3.2)
                    # Share the existing final preview interval; the route
                    # never waits for a greeting or extends its closing scene.
                    self.ex.later(2.8, "wave", seconds=1.)
                yield step
        finally:
            flow.close()
