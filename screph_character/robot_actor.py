"""Command-driven Screph avatar overlay with local backing-store updates."""
from __future__ import annotations
import math
from dataclasses import replace
from time import monotonic
from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPainterPathStroker, QPen, QRegion, QTransform
from PySide6.QtWidgets import QFrame, QGraphicsScene, QGraphicsView, QWidget
from .attention import AttentionController, TargetSnapshot
from .gaze_binding import GazeBinding
from .approach import ApproachController
from .observation import ObservationController, ObservationId
from .expression import ExpressionController
from .brand_robot import BrandRobot
from .lip_sync import LipSyncController
from .robot_interactions import Body, MotionEngine, Point
from .robot_interactions.geometry import Rect, body_rect, inside, colliding
from .robot_interactions.widgets import WidgetWorld
from .robot_interactions.poses import pose_for
from .robot_orientation import FacingController
from .robot_flight import exhaust_vector, flight_pose, glide_anchor, glide_frame
from .robot_power import ScreenPower
from .support_motion import SupportController
from .relocation import RelocationController
from .movement_settings import MovementSettings
from .presentation.session import PresentationController
from .presentation.recovery import ARM_CHANNELS, NEUTRAL_ANGLES, PALM_CHANNELS, PoseSample, PresentationReason
from .presentation.targets import WidgetTarget
from .presentation.visibility import TargetVisibility
from .overlay_repaint import tiled_mask, update_underlay
from .editor_drag import EditorDrag
from .editor_actions import EDITOR_ACTIONS, EditorAction, apply_gesture
from .action_catalog import SIMPLE_ACTIONS
from .work_area import WorkAreaProtection
from .agent_effects import AgentEffects
from .skits import SKITS
from .skits.player import SkitPlayer


class RobotActor(QGraphicsView):
    interactionChanged = Signal(str, str)
    powerChanged = Signal(str)
    presentationChanged = Signal(str)
    observationChanged = Signal(object)
    editorDragStarted = Signal(object)
    editorDragFinished = Signal(object)
    SIZE_FACTOR = 1/3
    REST_SECONDS = .19  # five frames a second at rest, counted in 33 ms timer steps
    CALM_SECONDS = .35  # lets the last turn, gaze and pose settle at the full rate
    FOOT_Y = 100.0

    def __init__(self, host=None, *, overlay=True, base_scale=1.0, powered=True, widget_surfaces=True,
                 movement_settings: MovementSettings | None = None):
        if movement_settings is not None and not isinstance(movement_settings, MovementSettings):
            raise TypeError("movement_settings must be MovementSettings")
        super().__init__(host)
        self.setObjectName("screphLogoRobot")
        self.setAccessibleName(self.tr("Робот с анимированным логотипом Screph"))
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Item damage includes old/new bounds, snapshots and exhaust. A full
        # transparent repaint also redraws every underlying interface control.
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.MinimalViewportUpdate)
        self.setCacheMode(QGraphicsView.CacheModeFlag.CacheNone)
        self.setStyleSheet("background: transparent; border: none;")
        self.viewport().setAutoFillBackground(False)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.overlay = overlay
        if overlay:
            self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.stage = QGraphicsScene(self)
        self.stage.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.NoIndex)
        self.setScene(self.stage)
        self.robot = BrandRobot()
        # Commands may arrive before the first timer frame. Give them a complete
        # visible pose, rather than implicit painter defaults and an empty map.
        self.robot.pose(NEUTRAL_ANGLES)
        self.power = ScreenPower(initially_on=powered)
        self.robot.power_frame = self.power.frame
        self.facing = FacingController()
        self.character_scale = base_scale*self.SIZE_FACTOR
        self.robot.setScale(self.character_scale)
        self.stage.addItem(self.robot)
        self.palette_colors = ("#aeb3b7", "#eceeef", "#ffffff", "#737e86")
        self.mode = "idle"
        self._stopped = False
        self.epoch = self.started = monotonic()
        self.duration = 1.0
        self.action_elapsed = 0.0
        self.origin = QPointF(300,280)
        self.destination = QPointF(self.origin)
        self.robot.setPos(self.origin)
        self.body = Body(116*self.robot.scale(), 220*self.robot.scale())
        surfaces = host if overlay and host is not None and widget_surfaces else self.viewport()
        self.world = WidgetWorld(surfaces, self, self)
        self.motion = MotionEngine(self.body, self._feet(self.origin),
                                   movement_settings=movement_settings)
        self.support = SupportController(self)
        self._glide = None
        self.last_tick = self._last_poll = self._calm_since = monotonic()
        self.motion_frame = self.motion.frame
        self.point_target = None
        self._point_identity = None
        self.target_snapshot = TargetSnapshot(None, None)
        self.attention = AttentionController()
        self.gaze_target = None
        self._gaze_snapshot = TargetSnapshot(None, None)
        self._incidental_gaze = False
        self._point_entry = ({}, {})
        self._point_rendered = False
        self.point_side = "l"
        self._foreground_region = QRegion()
        self._footprint = QRegion()
        self.agent_effects = AgentEffects()
        self.lip_sync = None
        self.records = []
        self.relocation = RelocationController(self)
        self.expression = ExpressionController()
        self.robot.expression = self.expression.frame
        self._expression_base = None
        self._expression_mirror = None
        self.presentation = PresentationController(self)
        self.presentation.changed.connect(self.presentationChanged)
        self.approach = ApproachController(self)
        self._observation_command_transition = False
        self.observation = ObservationController(self)
        self.editor_drag = EditorDrag(self)
        self.editor_action = EditorAction(self)
        self.skit = SkitPlayer(self)
        self.work_area = WorkAreaProtection(self)
        self.destroyed.connect(self.observation.destroyed)
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self._poll)
        self.timer.start()
        if host is not None and overlay:
            host.installEventFilter(self)
            self.setGeometry(host.rect())
            self.stage.changed.connect(self._update_overlay_mask)
            self._update_overlay_mask()

    def eventFilter(self, watched, event):
        if getattr(self, "_stopped", True):
            return super().eventFilter(watched, event)
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self.setGeometry(watched.rect())
        if watched is self.parentWidget() and event.type() in {QEvent.Type.Close, QEvent.Type.Hide}:
            self.relocation.cancel()
            self._cancel_observation_for_command("host_hidden", unavailable=True)
            self.approach.cancel("host_hidden")
            self.presentation.dispose(PresentationReason.HOST_HIDDEN)
            self._clear_point_target(immediate=True)
        return super().eventFilter(watched,event)

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.setSceneRect(QRectF(0,0,self.viewport().width(),self.viewport().height()))
        if hasattr(self, "world"):
            self.world.dirty = True

    def hideEvent(self, event):
        if hasattr(self, "work_area"):
            self.work_area.clear()
        if hasattr(self, "presentation"):
            self.relocation.cancel()
            if hasattr(self, "observation"):
                self._cancel_observation_for_command("host_hidden", unavailable=True)
            if hasattr(self, "approach"):
                self.approach.cancel("host_hidden")
            self.presentation.dispose(PresentationReason.HIDDEN)
            self._clear_point_target(immediate=True)
        super().hideEvent(event)

    def event(self, event):
        if event.type() == QEvent.Type.ParentAboutToChange and hasattr(self, "observation"):
            self.relocation.cancel()
            self._cancel_observation_for_command("reparented", unavailable=True)
        return super().event(event)

    @property
    def movement_settings(self):
        return self.motion.movement_settings

    @movement_settings.setter
    def movement_settings(self, value):
        self.motion.movement_settings = value

    @property
    def busy(self):
        turning_to_point = self.mode == "point" and self.point_target is not None and (
            abs(self.facing.body_yaw) > .015 or self.attention.age < self.attention.HAND_LEAD+self.attention.HAND_BLEND-1e-9)
        return self.relocation.active or self.observation.busy or self.approach.busy or self.presentation.busy or self.power.busy or self.motion.busy or self.expression.busy or turning_to_point or self.mode in {"wave","celebrate","thumbs_up","peace"}

    @property
    def observation_state(self):
        return self.observation.state

    def set_editor_draggable(self, enabled, *, authoring_guard=None):
        self.editor_drag.set_enabled(enabled, authoring_guard=authoring_guard)

    @property
    def presenter_position(self):
        """The presenter anchor in normalized overlay coordinates."""
        return self.editor_drag.position

    @property
    def editor_position_owned(self):
        """A manual anchor persists until the editor releases it explicitly."""
        return self.editor_drag.position_owned

    def clear_editor_position(self):
        self.editor_drag.position_owned = False

    def replay_presenter_path(self, points, *, seconds=1.):
        return self.editor_drag.replay(points, seconds)

    def presenter_contains(self, global_position):
        """Hit-test the rig's own scene geometry, independently of carried items."""
        if self._stopped or not self.isVisible() or not self.power.powered or not self.robot.isVisible():
            return False
        local = self.viewport().mapFromGlobal(global_position)
        return (self.viewport().rect().contains(local)
                and self.robot.sceneBoundingRect().contains(self.mapToScene(local)))

    def play_editor_action(self, name, *, seconds=None, target=None, reduced_motion=False):
        return self.editor_action.start(name, seconds, target=target, reduced_motion=reduced_motion)

    @property
    def editor_action_busy(self):
        return self.editor_action.busy

    def cancel_editor_action(self):
        active = self.editor_action.busy
        self.editor_action.finish()
        return active

    def play_skit(self, name, resolve, sight=None):
        """Play one comic performance beside an object.

        ``resolve`` gives the live scene rectangle of the object or None. ``sight`` is what computer
        vision found inside it.
        """
        return self.skit.start(SKITS[name], resolve, sight)

    def cancel_skit(self):
        self.skit.finish()

    def observe_widget(self, widget, *, region=None, avoid=()):
        """Look without movement, hand contact or edits.

        A request nested in a command's terminal cancellation notification is
        rejected with its own cancelled receipt (reason command_transition).
        """
        self.relocation.cancel()
        return self.observation.start(widget, region=region, avoid=avoid)

    def cancel_observation(self, command_id=None):
        if command_id is not None and (not isinstance(command_id, ObservationId)
                or command_id != self.observation.state.command_id):
            return False
        return self._cancel_observation_for_command("cancelled")

    def _cancel_observation_for_command(self, reason="superseded", *, unavailable=False):
        """Keep terminal-signal callbacks from acquiring gaze during a handoff."""
        previous = self._observation_command_transition
        self._observation_command_transition = True
        try:
            return self.observation.cancel(reason, unavailable=unavailable)
        finally:
            self._observation_command_transition = previous

    @property
    def approach_state(self):
        return self.approach.state

    def approach_and_point(self, widget, *, region=None, avoid=(), speed=100., travel_seconds=None):
        """Request a finite, protected final pointing pose beside a QWidget.

        Inspect approach_state.point_ready for completion, not busy. Moving any
        protected geometry cancels ownership, including after point-ready.
        """
        self._cancel_observation_for_command()
        self.relocation.cancel()
        return self.approach.start(widget, region=region, avoid=avoid, speed=speed,
                                   travel_seconds=travel_seconds)

    def cancel_approach(self, command_id=None):
        if command_id is not None and (type(command_id) is not int
                or command_id != self.approach.state.command_id):
            return False
        return self.approach.cancel()

    def present_widget(self, widget, *, hold=1.5, scale=2.0):
        self.relocation.cancel()
        self._cancel_observation_for_command()
        return self.presentation.start("present", widget, hold=hold, scale=scale)

    def approach_viewer(self, *, hold=1.2, scale=2.0):
        self.relocation.cancel()
        self._cancel_observation_for_command()
        return self.presentation.start("depth", hold=hold, scale=scale)

    def push_widget(self, widget):
        self.relocation.cancel()
        self._cancel_observation_for_command()
        return self.presentation.start("push", widget)

    def cancel_presentation(self):
        self._cancel_observation_for_command()
        self.presentation.cancel()

    def set_power(self, enabled):
        """Cancel activity while the CRT transitions; never hide the final white dot."""
        self.relocation.cancel()
        self._cancel_observation_for_command("powered_off")
        self.approach.cancel("powered_off")
        self.presentation.dispose(PresentationReason.POWER)
        self._clear_point_target(immediate=True)
        before = self.power.state
        self.power.set_power(bool(enabled))
        if self.power.state == before:
            return
        self.motion.stop()
        self.motion_frame = self.motion.frame
        self.mode = "idle"
        self.robot.thrust = 0.0
        self.robot.power_frame = self.power.frame
        self.robot.update()
        self._update_foreground()
        self.powerChanged.emit(self.power.state)

    def set_facing(self, view):
        if view not in self.facing.VIEWS:
            raise ValueError(view)
        self.relocation.cancel()
        self._cancel_observation_for_command()
        self.approach.cancel("superseded")
        self.facing.set_view(view)

    def _feet(self, anchor):
        return Point(anchor.x(), anchor.y()+self.FOOT_Y*self.character_scale)

    def nearby_world(self, start=None, end=None, body=None):
        """Read neighbours of the current body or one actual motion microstep.

        The narrow swept rectangle prevents fast movement tunnelling through a
        contact. It is never expanded to the destination of the entire trip.
        """
        start = self.motion.position if start is None else start
        end = start if end is None else end
        body = self.body if body is None else body
        first, last = body_rect(start, body), body_rect(end, body)
        region = Rect(min(first.left, last.left), min(first.top, last.top),
                      max(first.right, last.right), max(first.bottom, last.bottom))
        # A small walking run-up lets the knees prepare for a nearby threshold.
        # Contact tests still use the exact body sweep inside this neighbourhood.
        return self.world.snapshot_near(region.expanded(max(12., body.width*2)))

    def place(self, anchor, *, base_scale=None):
        """Place an authored pose. Keep its feet and physical envelope at the same scale."""
        if base_scale is not None and (not math.isfinite(base_scale) or base_scale <= 0):
            raise ValueError("Invalid character scale")
        self._glide = None
        self.support.detach()
        self.relocation.cancel()
        self._cancel_observation_for_command()
        self.approach.cancel("superseded")
        self.presentation.handoff(PresentationReason.PLACE)
        if base_scale is not None and self.character_scale != base_scale*self.SIZE_FACTOR:
            self.character_scale = base_scale*self.SIZE_FACTOR
            self.robot.setScale(self.character_scale)
            self.body = self.motion.body = Body(116*self.character_scale, 220*self.character_scale)
        feet = self._feet(anchor)
        self.motion.place(feet, self.nearby_world(feet))
        self.motion_frame = self.motion.frame
        point = self.motion.position
        if not self.presentation.busy:
            self.robot.setPos(point.x, point.y-self.FOOT_Y*self.character_scale)
        self._update_overlay_mask()

    def glide(self, start, end, progress, seconds, *, base_scale):
        """One authored step between two anchors, shared by live and recorded playback."""
        anchor, motion = glide_anchor(start, end, progress, seconds)
        self.place(anchor, base_scale=base_scale)
        self._glide = motion

    def end_glide(self):
        self._glide = None

    def walk_to(self, anchor, *, speed=100):
        self.relocation.cancel()
        if not self.power.powered:
            return
        self._cancel_observation_for_command()
        self.approach.cancel("superseded")
        self.presentation.handoff(PresentationReason.WALK)
        self._clear_point_target()
        self.mode = "idle"
        self.motion.request_move(self._feet(anchor), self.nearby_world(), speed=speed)

    def walk_feet_to(self, point, *, speed=100):
        self.walk_to(QPointF(point.x(), point.y()-self.FOOT_Y*self.character_scale), speed=speed)

    def relocate_to(self, anchor, *, seconds=.5, style="auto"):
        """Start bounded travel without a timer or a blocking wait.

        Short trips walk horizontally and hover vertically, under the shared
        movement settings. Auto balances four distant flights with one CRT
        transfer. Travel stays above the interface with local contact reactions.
        False means invalid timing or a destination outside the viewport.
        """
        self.relocation.cancel()
        self._cancel_observation_for_command()
        self.approach.cancel("superseded")
        self.presentation.dispose(PresentationReason.PLACE)
        self._clear_point_target(immediate=True)
        self.mode = "idle"
        return self.relocation.begin(self._feet(anchor), self.nearby_world(),
                                     duration=seconds, style=style)

    def tint(self,color):
        self.robot.shell=QColor(color)
        self.robot.update()

    def bind_audio(self, player, paths):
        """Prepare speech outside the animation loop; reuse the caller's player."""
        if self.lip_sync is None or self.lip_sync.player is not player:
            if self.lip_sync is not None:
                self.lip_sync.close()
                self.lip_sync.deleteLater()
            self.lip_sync = LipSyncController(player, self)
        for path in paths:
            self.lip_sync.prepare(path)
        self.robot.mouth = self.lip_sync.sample()

    def emotion(self, name, *, seconds=2.4):
        """A finite manual face override; explicit reactions have higher priority."""
        if self.power.powered:
            self.expression.set_manual(name, seconds)

    def clear_emotion(self):
        self.expression.clear_manual()

    def react(self, kind):
        """Present an explicit caller result; never infer an operation outcome."""
        if not self.power.powered or self.power.busy:
            return None
        return self.expression.react(kind)

    def cancel_reaction(self, token):
        return self.expression.cancel(token)

    def _clear_expression(self):
        self.expression.reset()
        self.robot.expression = self.expression.frame
        self._expression_mirror = None
        if self._expression_base is not None:
            angles, hands, palms = self._expression_base
            self.robot.pose(angles, hands)
            self.robot.hand_angles = palms
            self._expression_base = None
        self.robot.update()
        self._update_foreground()

    def _compose_expression(self, seconds, *, priority, previous_pose):
        # Exact hand contacts and locomotion always own the rig. The head/face
        # frame is a bounded visual offset; speech and attention keep their data.
        allowed = (not priority and not self.presentation.busy and not self.motion.busy
                   and not self.motion_frame.airborne and not self.observation.active and self.mode == "idle")
        frame = self.expression.advance(seconds, self.robot.emotion,
                                        priority=priority, gestures_allowed=allowed)
        self.robot.expression = frame
        outgoing_gesture = self._expression_base is not None
        self._expression_base = None
        if allowed and frame.gesture_weight > 0:
            robot = self.robot
            self._expression_base = (dict(robot.angles), dict(robot.hands), dict(robot.hand_angles))
            angles, hands = dict(robot.angles), dict(robot.hands)
            # Keep one physical hand for the whole gesture contribution, even
            # when a facing change moves that hand behind the body mid-reaction.
            if self._expression_mirror is None:
                self._expression_mirror = robot.near_side == "l"
            mirror = self._expression_mirror
            for key, value in frame.gesture_angles.items():
                if mirror:
                    key = ("l" if key[0] == "r" else "r")+key[1]
                    value = 180-value if key[1] == "a" else -value
                initial = angles[key]
                angles[key] = initial+((value-initial+180)%360-180)*frame.gesture_weight
            for side, gesture in frame.gesture_hands.items():
                hands[("l" if side == "r" else "r") if mirror else side] = gesture
            robot.pose(angles, hands)
            robot.hand_angles = {}
        else:
            self._expression_mirror = None
        if allowed and (frame.gesture_weight > 0 or outgoing_gesture):
            # Keep the presentation handoff's initial pose/velocity honest after
            # the final idle-only arm contribution, without replacing motion data.
            visible = PoseSample.capture(self).measure_velocity(previous_pose, seconds)
            for key, velocity in self.presentation.visible_pose.velocities.items():
                if key not in ARM_CHANNELS | PALM_CHANNELS:
                    visible.velocities[key] = velocity
            self.presentation.visible_pose = visible
        self.robot.update()

    def command(self,name,*,destination=None,seconds=1.0):
        if name not in {"idle","wave","point","celebrate","thumbs_up","peace"}:
            raise ValueError("Unknown robot command: "+name)
        self.relocation.cancel()
        if not self.power.powered:
            return
        self._cancel_observation_for_command()
        self.approach.cancel("superseded")
        self.presentation.handoff(PresentationReason.COMMAND)
        if name != "point":
            self._clear_point_target()
        self.motion.stop()
        self.mode,self.started,self.duration=name,monotonic(),max(.05,seconds)
        self.action_elapsed = 0.0
        self.origin=QPointF(self.robot.pos())
        if destination is not None:
            self.destination=QPointF(destination)
        self.records.append({"command":name,"seconds":seconds,
                             "destination":[self.destination.x(),self.destination.y()]})

    def wave(self,seconds=2.2):
        self.command("wave",seconds=seconds)

    def jump_to(self,point,seconds=1.1):
        self.relocation.cancel()
        if not self.power.powered:
            return
        self._cancel_observation_for_command()
        self.approach.cancel("superseded")
        self.presentation.handoff(PresentationReason.JUMP)
        self._clear_point_target()
        self.mode="idle"
        distance=math.hypot(point.x()-self.robot.x(), point.y()-self.robot.y())
        self.motion.request_move(self._feet(point), self.nearby_world(),
                                 speed=max(40, distance/max(.1, seconds)), prefer_jump=True)
        self.records.append({"command":"jump", "seconds":seconds, "destination":[point.x(),point.y()]})

    def point_at(self, resolve, *, identity=None, anchor=None, region=None):
        """Point at a QWidget, or a scene resolver returning QPointF / None.

        Callable identity defaults to the resolver object. Supply a stable value
        when replacing a closure for the same target. QWidget anchors receive a
        copied scene QRectF and must return a scene point without reading Qt UI.
        A QWidget region resolves a local QRect / QRectF once per frame on the
        GUI thread. Empty, nonfinite or cropped regions release the binding.
        """
        self.relocation.cancel()
        if not self.power.powered:
            return
        widget = isinstance(resolve, QWidget)
        if not widget and not callable(resolve):
            raise TypeError("Point target must be QWidget or a scene resolver")
        if region is not None and (not widget or not callable(region)):
            raise TypeError("Point region must be a local rectangle resolver for a QWidget")
        self._cancel_observation_for_command()
        self.approach.cancel("superseded")
        key = ("widget", id(resolve)) if widget else (resolve if identity is None else identity)
        if self.mode == "point" and self._point_identity == key and self.point_target is not None:
            if widget:
                self.point_target.anchor = anchor
                self.point_target.region = region
            else:
                self.point_target = resolve
            return
        self._clear_point_target()
        target = WidgetTarget(resolve, self, anchor=anchor, region=region,
                              capture_required=False) if widget else resolve
        if widget:
            target.invalidated.connect(self._point_unavailable)
        self.point_target, self._point_identity = target, key
        self._point_entry = (dict(self.robot.angles), dict(self.robot.hands))
        self.command("point")

    def _point_unavailable(self, reason=None):
        self.approach.cancel("host_hidden" if reason == "host_hidden" else "target_unavailable")
        self._clear_point_target()
        self._clear_expression()

    def look_at(self, resolve, *, identity=None, head_weight=1.):
        """Watch a scene point without issuing a hand, motion or approach command.

        Explicit pointing and carrying retain priority. The owner releases the
        finite gaze when its authored action ends; paint never reads its source.
        """
        if not self._stopped and self.power.powered:
            self.gaze_target = GazeBinding(resolve, resolve if identity is None else identity, head_weight)

    def show_agent_effect(self, identity, resolve):
        """Play once at a live scene target. Rebinding the same step does not replay it."""
        self.agent_effects.play(identity, resolve)

    def clear_agent_effect(self):
        if self.agent_effects.identity is not None:
            self.agent_effects.clear()
            self._update_foreground()

    def clear_look(self):
        self.clear_agent_effect()
        self.gaze_target = None
        self._gaze_snapshot = TargetSnapshot(None, None)
        if self._incidental_gaze:
            self.attention.release()

    def _clear_point_target(self, *, immediate=False):
        if self.observation.active:
            self._cancel_observation_for_command()
        self.approach.cancel("superseded", clear_target=False)
        target, self.point_target = self.point_target, None
        if isinstance(target, WidgetTarget):
            target.invalidated.disconnect(self._point_unavailable)
            target.close()
            target.deleteLater()
        self._point_identity = None
        self.target_snapshot = TargetSnapshot(None, None)
        self._point_rendered = False
        if self.mode == "point":
            self.mode = "idle"
        self.attention.sync(self.robot.look, self.robot.head_yaw, self.robot.face_tilt, self.robot.head_pitch)
        self.attention.release(immediate=immediate)
        if immediate:
            self.clear_look()
            self.robot.head_pitch = 0.
            self.robot.look = QPointF()
            self._clear_expression()
        self._update_foreground()

    def _resolve_frame_target(self):
        target = self.presentation.target or self.observation.target or self.point_target
        visibility = TargetVisibility()
        observation_token = self.observation.state.command_id
        point_identity = self._point_identity

        def still_current():
            current = self.presentation.target or self.observation.target or self.point_target
            return (current is target and self.observation.state.command_id == observation_token
                    and self._point_identity == point_identity)

        try:
            if isinstance(target, WidgetTarget):
                snapshot = target.snapshot(visibility=visibility)
            elif target is not None:
                point = target()
                snapshot = TargetSnapshot(point_identity, None if point is None else QPointF(point))
            else:
                snapshot = TargetSnapshot(None, None)
        except Exception:
            # A programming error remains visible, but can never leak into paint.
            if still_current():
                self.observation.cancel("target_unavailable", unavailable=True)
                if still_current():
                    self._point_unavailable()
            raise
        # The replacement command already owns its initial cached snapshot.
        # Do not resolve it twice or publish the former resolver's result.
        if not still_current():
            return
        self.target_snapshot = snapshot
        self.approach.observe(snapshot, visibility=visibility)
        if not still_current():
            return
        self.observation.observe(snapshot, visibility=visibility)
        if not still_current():
            return
        # Geometry observation may synchronously release the cached binding.
        snapshot = self.target_snapshot
        if not snapshot.available:
            if self.point_target is not None:
                self._point_unavailable()
            if self.presentation.target is not None:
                self.presentation.dispose(PresentationReason.TARGET_UNAVAILABLE)
        external_target = (self.presentation.external is not None
                           and self.presentation.external.target is not None
                           and (self.gaze_target is None or not getattr(
                               self.presentation.external, "allows_incidental_gaze", False)))
        explicit = (self.presentation.session is not None or external_target
                    or self.point_target is not None or self.observation.active)
        binding = None if explicit else self.gaze_target
        self._incidental_gaze = binding is not None
        intent = snapshot if explicit else TargetSnapshot(None, None)
        if binding is not None:
            try:
                intent = binding.snapshot()
            except Exception:
                if self.gaze_target is binding:
                    self.clear_look()
                raise
            if self.gaze_target is not binding:
                return
            self._gaze_snapshot = intent
            if not intent.available:
                self.clear_look()
        if self.attention.observe(intent, jump_distance=(math.inf if binding is not None else
                max(12., min(100., 110*self.robot.scale())))):
            self.attention.sync(self.robot.look, self.robot.head_yaw, self.robot.face_tilt, self.robot.head_pitch)
            self._point_entry = (dict(self.robot.angles), dict(self.robot.hands))

    def _advance_attention(self, seconds, *, focus=None, viewer=False):
        snapshot = self.target_snapshot
        if self._incidental_gaze:
            snapshot = self._gaze_snapshot
        point = focus if focus is not None else snapshot.point
        local = self.robot.mapFromScene(point) if point is not None and self.attention.identity is not None else None
        self.attention.advance(seconds, local_point=local, viewer=viewer,
                               base_head=self.robot.head_yaw, base_tilt=self.robot.face_tilt,
                               head_weight=self.gaze_target.head_weight if self._incidental_gaze and self.gaze_target else 1.,
                               soft=self._incidental_gaze)
        self.robot.look = QPointF(self.attention.look)
        self.robot.head_yaw = self.attention.head_yaw
        self.robot.face_tilt = self.attention.face_tilt
        self.robot.head_pitch = self.attention.head_pitch

    def celebrate(self,seconds=2.4):
        self.command("celebrate",seconds=seconds)

    def gesture(self,name,seconds=2.4):
        if name not in {"thumbs_up","peace","wave"}:
            raise ValueError(name)
        self.command(name,seconds=seconds)

    def _aim(self,target,angles,hands):
        local=self.robot.mapFromScene(target)
        side="l" if local.x()<0 else "r"
        self.point_side=side
        delta=local-QPointF(-32 if side=="l" else 32,-10)
        distance=max(21.1,min(84.8,math.hypot(delta.x(),delta.y())))
        # The second link includes the extended index finger.
        elbow=math.acos((distance*distance-32*32-53*53)/(2*32*53))
        if side=="l": elbow=-elbow
        shoulder=math.atan2(delta.y(),delta.x())-math.atan2(53*math.sin(elbow),32+53*math.cos(elbow))
        angles[side+"a"]=math.degrees(shoulder)
        angles[side+"f"]=math.degrees(elbow)
        hands[side]="point"

    @property
    def calm(self):
        """Nothing moves except the small ambient motion of a hovering figure.

        A figure that stands on a widget follows it, and a bound voice may start at any
        moment. Both keep the full rate.
        """
        if not self.power.powered:
            return not (self.power.busy or self.relocation.active)
        gaze_requested = (self.gaze_target is not None
                          and self.attention.identity != ("incidental", self.gaze_target.identity))
        return not (self.mode != "idle" or self._glide is not None or self.busy or self.agent_effects.busy
                    or gaze_requested or self.expression.changing or self.facing.turning or not self.attention.settled
                    or self.support.landing is not None or self.lip_sync is not None or self.editor_action.busy)

    def _poll(self):
        """Notice every request within one timer step, but let a calm figure keep its last frame.

        Only the live timer skips frames. A demonstration samples _tick before a press,
        a film or a recording calls advance_frame itself.
        """
        now, polled = monotonic(), self._last_poll
        self._last_poll = now
        if not self.calm:
            self._calm_since = now
            # The rest skipped before a new action is not part of that action.
            self.last_tick = max(self.last_tick, polled)
        elif now-self._calm_since > self.CALM_SECONDS and now-self.last_tick < self.REST_SECONDS:
            return
        self._tick()

    def _tick(self):
        now=monotonic()
        self.advance_frame(now-self.last_tick)
        self.last_tick=now

    def advance_frame(self, seconds, *, presentation_seconds=None):
        """Shared live/offline animation step; all mutations remain on the GUI thread."""
        # A caller may bound physical integration after a slow GUI frame while
        # keeping finite, analytic presentation phases on the same real clock.
        presentation_seconds = seconds if presentation_seconds is None else presentation_seconds
        if self._stopped:
            return
        owned_approach = self.approach.active
        previous_power = self.power.state
        resolved_relocation_target = self.relocation.active and self.approach.active
        if resolved_relocation_target:
            # A dynamic target must be revalidated before the invisible teleport
            # seam, even while the normal face/pose pipeline is powered down.
            self._resolve_frame_target()
        relocating = self.relocation.active
        if relocating:
            self.relocation.advance(seconds, self.nearby_world(), nearby_world=self.nearby_world)
        else:
            self.power.advance(seconds)
        self.robot.power_frame = self.power.frame
        if previous_power != self.power.state:
            self.powerChanged.emit(self.power.state)
        self.agent_effects.advance(presentation_seconds, visible=self.power.powered and not relocating)
        if not self.power.powered:
            self.support.detach()
            self.robot.time += max(0, seconds)
            self.robot.thrust = 0.0
            self.robot.update()
            self._update_foreground()
            return
        if not resolved_relocation_target:
            self._resolve_frame_target()
        previous_pose = self.presentation.visible_pose
        self.action_elapsed += max(0, seconds)
        elapsed=self.action_elapsed
        phase=min(1.0,elapsed/self.duration)
        self.robot.time += max(0, seconds)
        world=self.nearby_world()
        resting = not (relocating or self.presentation.busy or self.approach.active
                       or self.observation.motion_paused or self.editor_position_owned)
        support = self.support.update(seconds, enabled=resting)
        if support.owns_position:
            world = self.nearby_world(support.desired_feet)
            if (inside(support.desired_feet, self.body, world.bounds)
                    and not colliding(support.desired_feet, self.body, world)):
                if support.desired_feet != self.motion.position:
                    self.motion.place(support.desired_feet, world)
            else:
                self.support.detach()
                support = self.support.update(seconds, enabled=resting)
        for key in self.world.pressed():
            if not relocating and not self.presentation.busy and not self.approach.motion_paused and not self.observation.motion_paused:
                self.motion.notify_press(key, world)
        self.motion_frame = (self.motion.frame if relocating or self.presentation.owns_motion or self.approach.motion_paused or self.observation.motion_paused or self.editor_position_owned
                             else self.motion.advance(seconds, world, nearby_world=self.nearby_world))
        if resting and self.motion_frame.action == "idle":
            self.motion_frame = replace(self.motion_frame, airborne=support.airborne,
                                        thrust=support.thrust,
                                        flight_phase=support.phase if support.airborne else "")
            if self._glide is not None:
                self.motion_frame = glide_frame(self.motion_frame, self._glide)
        self.approach.after_motion(max(0., seconds-self.relocation.frame_consumed) if relocating else seconds)
        frame=self.motion_frame
        self.robot.setScale(self.character_scale)
        self.robot.hand_angles = {}
        self.robot.body_yaw, self.robot.head_yaw = self.facing.advance(
            seconds, action=frame.action, direction=frame.direction, command=self.mode)
        self.robot.setPos(frame.position.x, frame.position.y-self.FOOT_Y*self.character_scale)
        angles=dict(NEUTRAL_ANGLES)
        hands={"l":"relaxed","r":"relaxed"}
        rig=pose_for(frame,self.robot.time)
        if frame.airborne:
            rig = flight_pose(frame, self.robot.time)
        if resting and frame.action == "idle" and support.owns_position:
            rig.squash *= support.squash
            rig.angles.update(ll=96+support.knee*.6, rl=84-support.knee*.6,
                              lk=-6-support.knee, rk=6+support.knee)
        self.robot.thrust = frame.thrust
        boosting = frame.action == "boost"
        self.robot.set_boost_level(min(1., frame.thrust/1.8) if boosting else 0.)
        exhaust = exhaust_vector(frame)
        self.robot.jet_vector = QPointF(0, 1) if boosting else QPointF(exhaust.x, exhaust.y)
        if boosting:
            self.robot.body_yaw, self.robot.head_yaw = .3*frame.direction, .12*frame.direction
        angles.update(rig.angles); hands.update(rig.hands)
        protected_point = self.approach.active and self.approach.state.phase in {"settling", "ready"}
        if protected_point:
            angles = dict(NEUTRAL_ANGLES)
            hands = {"l": "relaxed", "r": "relaxed"}
        emotion=rig.emotion
        # Scale the character around its anchor; bend and lean around the feet.
        # QGraphicsItem's shared scale/rotation origin would shift the feet when
        # the character is reduced, desynchronising both collisions and aiming.
        foot_pivot = self.FOOT_Y*self.character_scale
        self.robot.setTransform(QTransform().translate(0,foot_pivot).rotate(rig.lean)
                                .scale(1,rig.squash).translate(0,-foot_pivot))
        if boosting:
            self.robot.setTransform(QTransform().rotate(rig.lean))
        if protected_point:
            self.robot.setTransform(QTransform())
        self.robot.face_tilt=rig.face_tilt+1.5*math.sin(self.robot.time*1.7)
        self.robot.look=QPointF()
        self._point_rendered = False
        reacting=frame.action in {"bump","head_bump","stumble","recover","brake","edge_balance","yield","blocked"}
        if self.mode in SIMPLE_ACTIONS and not reacting:
            apply_gesture(self.mode, elapsed, self.robot.near_side, angles, hands, duration=self.duration)
            emotion="happy"
        elif self.mode=="point" and self.target_snapshot.available and not reacting and self.facing.body_yaw == 0:
            self._aim(self.target_snapshot.point,angles,hands)
            amount = max(0., min(1., (self.attention.age+max(0., seconds)-self.attention.HAND_LEAD)/self.attention.HAND_BLEND))
            if protected_point and self.approach.fast_settle:
                amount = min(1., self.approach.settle_elapsed/.25)
            amount = amount*amount*(3-2*amount)
            if amount < 1.-1e-9:
                entry, entry_hands = self._point_entry
                for key in ("la", "lf", "ra", "rf"):
                    initial = entry.get(key, angles[key])
                    angles[key] = initial+((angles[key]-initial+180)%360-180)*amount
                hands = dict(entry_hands)
            self._point_rendered = amount >= 1.-1e-9
            emotion="focused"
        if phase>=1 and self.mode in {"wave","celebrate","thumbs_up","peace"}:
            self.mode="idle"
        self.robot.emotion=emotion
        self.robot.mouth=self.lip_sync.sample() if self.lip_sync is not None else None
        self.robot.pose(angles,hands)
        self.presentation.advance(presentation_seconds)
        self._compose_expression(seconds, priority=reacting, previous_pose=previous_pose)
        self.agent_effects.project(self.robot)
        self.approach.after_pose()
        self.observation.after_pose()
        self._update_foreground()
        self.work_area.advance(seconds)
        for event in self.motion.drain_events():
            if event["action"] == "brush":
                self.emotion("surprised", seconds=.28)
            if not owned_approach and event["action"] in {"bump", "head_bump", "stumble", "brush"}:
                self.presentation.collision(self.world.widget_for(event["obstacle"]), frame.direction)
            self.records.append({"interaction":event})
            self.interactionChanged.emit(event["action"], event["obstacle"])

    def _update_foreground(self):
        """Erase the previous pointer as well as drawing its current position.

        This view-owned decoration has no item to report damage. Keep its
        region separate from the rig's automatic old/new scene-item damage.
        """
        self.work_area.refresh()
        region = QRegion()
        if self.agent_effects.frame is not None:
            region |= self.agent_effects.frame.damage(self.viewportTransform())
        if self.point_target is not None and self.target_snapshot.available:
            target = self.target_snapshot.point
            bounds = QRectF(target.x()-7, target.y()-7, 14, 14)
            region |= QRegion(self.mapFromScene(bounds).boundingRect().adjusted(-2, -2, 2, 2))
            tip = self.robot.finger_tip(self.point_side)
            if self._point_rendered and math.hypot((tip-target).x(), (tip-target).y()) > 10:
                path = QPainterPath(tip)
                path.lineTo(target)
                transform = self.viewportTransform()
                stroke = QPainterPathStroker()
                stroke.setWidth(4+2*max(math.hypot(transform.m11(), transform.m12()),
                                       math.hypot(transform.m21(), transform.m22())))
                outline = stroke.createStroke(transform.map(path)).toFillPolygon().toPolygon()
                region |= QRegion(outline)
        damage = self._foreground_region.united(region)
        self._foreground_region = region
        if not damage.isEmpty():
            self.viewport().update(damage)
        self._update_overlay_mask()

    def _update_overlay_mask(self, *_changed):
        """Keep empty parts of the overlay out of Qt's backing-store overlap.

        A transparent sibling covering a scroll viewport disables its cheap
        pixel scrolling even when that sibling only invalidates a small area.
        The mask covers all scene layers and the current pointer with whole
        tiles; the damage below keeps their exact footprint.
        """
        if not self.overlay or self.parentWidget() is None:
            return
        region = QRegion(self._foreground_region)
        for item in self.stage.items():
            if item.isVisible() and item.effectiveOpacity() > 0:
                region |= QRegion(self.mapFromScene(item.sceneBoundingRect()).boundingRect().adjusted(-4, -4, 4, 4))
        region = region.translated(self.viewport().pos()).intersected(QRegion(self.rect()))
        # An empty QWidget mask means unrestricted painting, not an empty layer.
        if region.isEmpty():
            region = QRegion(QRect(-2, -2, 1, 1))
        mask = tiled_mask(region)
        if mask != self.mask():
            self.setMask(mask)
        damage = self._footprint.united(region)
        self._footprint = region
        # A child snapshot moves and changes bounds while its parent is scaled
        # in the same frame. Scene damage may describe an intermediate pose;
        # repaint the complete old/new overlay footprints on the first paint.
        self.viewport().update(damage.translated(-self.viewport().pos()))
        # QWidget.grab() can render the new pose before Qt has repainted
        # the exposed area of a transparent child. Dirty the backing-store
        # owner even when poses share a mask, so its first paint clears both.
        update_underlay(self, damage)

    def drawForeground(self,painter,rect):
        self.agent_effects.paint(painter)
        if self.point_target is None or not self.target_snapshot.available:
            return
        target=self.target_snapshot.point
        tip=self.robot.finger_tip(self.point_side)
        if self._point_rendered and math.hypot((tip-target).x(),(tip-target).y())>10:
            painter.setPen(QPen(QColor(105,116,126,150),1.2,Qt.PenStyle.DotLine))
            painter.drawLine(tip,target)
        painter.setPen(QPen(QColor("#667884"),1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(target,5,5)

    def stop(self):
        if self._stopped:
            return
        self._stopped = True
        host = self.parentWidget()
        if host is not None and self.overlay:
            host.removeEventFilter(self)
        self.work_area.stop()
        self.editor_drag.set_enabled(False)
        self.support.detach()
        self.relocation.cancel()
        self._cancel_observation_for_command("stopped")
        self.approach.cancel("stopped")
        self.presentation.dispose(PresentationReason.STOP)
        self._clear_point_target(immediate=True)
        self.timer.stop()
        self.motion.stop()
        self.world.close()
        if self.lip_sync is not None:
            self.lip_sync.close()
        self.hide()
