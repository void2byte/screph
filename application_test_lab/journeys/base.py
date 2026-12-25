"""Cooperative live steps with one cleanup owner and restoration assertions."""
from application_test_lab.selector_readiness import selector_ready

from contextlib import ExitStack
from copy import deepcopy
from dataclasses import dataclass
from time import monotonic
import traceback
from uuid import uuid4

from PySide6.QtCore import QTimer, Qt

from ..canvas.scene import CanvasScene
from ..execution import ScenarioExecution
from ..journal import StepJournal
from ..state_audit import StateAudit, canvas_signature, resource_snapshot


class PrerequisiteUnavailable(RuntimeError):
    """A selected external profile lacks a required, explicitly supplied input."""


@dataclass
class AwaitCondition:
    predicate: object
    label: str
    deadline: float
    started: float


class LiveJourneyExecution(ScenarioExecution):
    def __init__(self, context, *, scenario_id, parameters, journey, parent=None, prepare=True, retain_project=False,
                 before_selector=None, read_only=False, manage_canvas=True):
        super().__init__(parent)
        self.context, self.scenario_id, self.parameters = context, scenario_id, parameters
        self.journey, self.prepare_scene = journey, prepare
        self.retain_project = retain_project
        self.before_selector = before_selector
        self.read_only = read_only
        self.manage_canvas = manage_canvas
        self.output = context.workspace_root / "journeys" / uuid4().hex[:8]
        self.journal = StepJournal(self.output, scenario_id=scenario_id, parameters=parameters)
        self.audit = StateAudit()
        self.cleanup = ExitStack()
        self._preserved_settings = {}
        self.timer = QTimer(self)
        self.timer.setInterval(parameters.get("step_delay_ms", 80))
        self.timer.timeout.connect(self._advance)
        self.done = self.advancing = self.cancel_requested = False
        self.flow = self.waiting = self.scene = None
        self.final_evidence = {}
        self._cleanup_deadline = None

    def start(self):
        self.output.mkdir(parents=True, exist_ok=False)
        if self.before_selector is not None:
            self.before_selector(self)
        self.selector = self.context.ensure_selector()
        self.canvas = self.selector.canvas_controller
        self.panel = self.selector.cv_panel_widget
        if not self.read_only and self.manage_canvas:
            # Before the window and the settings change. ``before_selector`` may already have
            # deferred its own restoration, and no later step closes the stack of a refused start.
            from ..canvas.cv_dirty_scope import CVParameterDirtyScope
            try:
                self.cv_dirty_scope = CVParameterDirtyScope(self.panel)
            except PrerequisiteUnavailable:
                self.cleanup.close()
                raise
            self.audit.watch("cv_parameter_dirty", lambda: bool(self.panel._params_dirty))
        tabs = getattr(self.selector, "info_dock_tabs", None)
        if tabs is not None:
            # Scenarios read the properties here, and the chat they open is a window of its own.
            self.defer(tabs.set_current, tabs.current())
            tabs.set_current("information")
        from ..demonstrations import DEMONSTRATIONS
        self._demo_maximized = self.scenario_id in {demo.scenario_id for demo in DEMONSTRATIONS}
        if self._demo_maximized:
            # Presentation holds and interpolation need the same fine cadence
            # as GuidedTourExecution. The ordinary 80 ms live-test step delay
            # adds another visible polling phase after a hold's deadline.
            self.timer.setTimerType(Qt.TimerType.PreciseTimer)
            self.timer.setInterval(min(self.timer.interval(), 25))
            # Loading the fixture may enable the magnifier from the saved user
            # preference. Restore the state of the original Canvas, before it
            # receives that temporary image, after CanvasScene has closed.
            manager = self.selector.ui_manager
            self._owns_demonstration_magnifier = True
            self.audit.watch("demonstration_magnifier", manager.is_magnifier_visible)
            self.defer(manager.toggle_magnifier, manager.is_magnifier_visible(), persist=False)
            original_geometry = self.selector.saveGeometry()
            self.defer(self.selector.restoreGeometry, original_geometry)
            self.selector.showMaximized()
        else:
            self.selector.resize(1600, 1000)
            self.selector.showNormal()
        from ..window_input import activate_for_viewers, activate_inside_qt, allow_cursor_for_viewers
        from ..demonstrations import shows_agent_actions_in_full
        if not self.read_only and shows_agent_actions_in_full(self.scenario_id):
            # Viewers must see every Agent action to the end; the cleanup stack restores the user's mode.
            # A route that shows the switch itself (MCP practice) may set another mode later in its journey.
            self.preserve_setting("ai_agent.action_display_mode", "full")
        if self._demo_maximized:
            activate_for_viewers(self.selector)
            allow_cursor_for_viewers()
        else:
            # Tests run while the user works elsewhere: Qt-internal activation only.
            activate_inside_qt(self.selector)
        self.ready_deadline = monotonic()+45
        self.timer.start()

    def defer(self, callback, *args, **kwargs):
        self.cleanup.callback(callback, *args, **kwargs)

    def suspend_for_model_review(self):
        self._model_review_at = monotonic()
        self._model_review_timer = self.timer.isActive()
        self.timer.stop()
        clock = getattr(self, 'clock', None)
        self._review_owns_clock_pause = clock is not None and not clock.paused
        if self._review_owns_clock_pause:
            clock.pause()

    def resume_from_model_review(self):
        elapsed = monotonic() - self._model_review_at
        if self.waiting is not None:
            self.waiting.deadline += elapsed
            self.waiting.started += elapsed
        self.ready_deadline += elapsed
        if self._review_owns_clock_pause:
            self.clock.resume()
        if self._model_review_timer and not self.done:
            self.timer.start()

    def preserve_setting(self, key, replacement):
        if self.read_only:
            raise RuntimeError("A read-only demonstration cannot change settings")
        settings = self.selector.settings_manager
        owner = self._preserved_settings.get(key)
        if owner is None:
            self.audit.watch(key, lambda: settings.get_setting(key))
            old = deepcopy(settings.get_setting(key))
            self.defer(settings.set_setting, key, old)
            self._preserved_settings[key] = settings
        elif owner is not settings:
            raise RuntimeError("Test setting restoration owner changed: " + key)
        if not settings.set_setting(key, replacement):
            raise RuntimeError(f"Cannot configure test setting {key}")

    def preserve_check(self, widget, replacement):
        if self.read_only:
            raise RuntimeError("A read-only demonstration cannot change controls")
        self.audit.watch(widget.objectName() or str(len(self.audit._probes)), widget.isChecked)
        self.defer(widget.setChecked, widget.isChecked())
        widget.setChecked(replacement)

    def wait(self, predicate, label, seconds=25, *, expected_duration_s=None):
        if getattr(self, "_demo_maximized", False):
            from ..demo_timing import traced_predicate
            predicate = traced_predicate(self, predicate, label, timeout_s=seconds,
                                         expected_duration_s=expected_duration_s)
        return AwaitCondition(predicate, label, monotonic()+seconds, monotonic())

    def settle(self, seconds=0.15):
        deadline = monotonic()+seconds
        return self.wait(lambda: monotonic() >= deadline, f"Выдержка кадра {seconds:.2f} с", seconds+5,
                         expected_duration_s=seconds)

    def check(self, action, expected, actual, *, matches=True):
        self.journal.check(action, expected, actual, matches=matches, screenshot=self.screenshot)
        self.progress.emit(min(95, len(self.journal.steps)*3), action)

    def screenshot(self, name):
        if self.read_only:
            return ""
        path = self.output / f"{name}.png"
        if not self.selector.grab().save(str(path)):
            raise RuntimeError("Could not save a live journey screenshot")
        return str(path)

    def _advance(self):
        if self.done or self.advancing:
            return
        self.advancing = True
        try:
            from ..demo_editor import block_execution
            if block_execution(self):
                return
            if self.flow is None:
                if not selector_ready(self.selector):
                    if monotonic() > self.ready_deadline:
                        raise TimeoutError("Selector startup did not settle")
                    return
                if self._demo_maximized and not self.selector.isMaximized():
                    # Settle presentation geometry before the first step.
                    if monotonic() > self.ready_deadline:
                        raise TimeoutError("Selector did not maximize for the demonstration")
                    self.selector.showMaximized()
                    return
                if self._demo_maximized and not self.selector.screen().availableGeometry().contains(self.selector.geometry()):
                    # Qt changes the maximized flag before the window manager
                    # delivers the final client geometry. Wait for that resize
                    # within the same startup deadline before recording begins.
                    if monotonic() <= self.ready_deadline:
                        return
                    raise AssertionError(
                        'Selector выходит за границы экрана демонстрации: '
                        f'available={self.selector.screen().availableGeometry().getRect()}, '
                        f'client={self.selector.geometry().getRect()}, '
                        f'frame={self.selector.frameGeometry().getRect()}, '
                        f'minimum={self.selector.minimumSize().toTuple()}, '
                        f'hint={self.selector.minimumSizeHint().toTuple()}'
                    )
                if not self.read_only and self.manage_canvas:
                    self.scene = CanvasScene(self.selector, self.context, performance=self.performance)
                    if not self.retain_project:
                        self.audit.watch("canvas", lambda: canvas_signature(self.canvas))
                    from screen_selector.voice_annotation_settings import voice_annotation_autostart_enabled
                    self.audit.watch("voice_autostart", lambda: voice_annotation_autostart_enabled(self.selector.settings_manager))
                    if self.retain_project:
                        from screen_selector.voice_annotation_settings import VOICE_ANNOTATION_AUTOSTART_SETTING_KEY
                        self.defer(self.selector.settings_manager.set_setting, VOICE_ANNOTATION_AUTOSTART_SETTING_KEY,
                                   voice_annotation_autostart_enabled(self.selector.settings_manager))
                    self.scene.suspend_voice_autostart()
                    if self.prepare_scene:
                        self.scene.prepare()
                self.resources_before = resource_snapshot()
                self.flow = self.journey(self)
            if self.waiting is not None:
                waiting = self.waiting
                try:
                    if not waiting.predicate():
                        if monotonic() > waiting.deadline:
                            self.check(waiting.label, "condition fulfilled before deadline", False, matches=False)
                        return
                    self.check(waiting.label, True, True)
                    self.journal.steps[-1]["duration_ms"] = round((monotonic()-waiting.started)*1000, 2)
                except Exception as error:
                    # Deliver the failure at the yielding scene boundary. An
                    # ordinary test still raises; a demo can skip that scene.
                    self.waiting = self.flow.throw(error)
                else:
                    self.waiting = next(self.flow)
            else:
                self.waiting = next(self.flow)
            if self.waiting is not None and not isinstance(self.waiting, AwaitCondition):
                raise TypeError("Live journeys must yield a wait condition or None")
        except StopIteration:
            self._finish()
        except PrerequisiteUnavailable as error:
            self._finish(str(error), blocked=True)
        except Exception as error:
            self._finish(str(error), traceback.format_exc())
        finally:
            self.advancing = False
            if self.cancel_requested and not self.done:
                self._finish("Live journey cancelled")

    def cancel(self):
        self.cancel_requested = True
        if not self.advancing:
            self._finish("Live journey cancelled")

    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        from ..runtime_cleanup import runtime_cleanup_result
        result = runtime_cleanup_result(self, error, details, blocked=blocked)
        if result is None:
            return
        error, details, blocked = result
        self.timer.stop()
        # A borrowed workspace never owns its user's compute policy or jobs.
        panel = None if self.read_only or not self.manage_canvas else getattr(self, "panel", None)
        policy = getattr(panel, "automatic_compute", None)
        if policy is not None:
            policy.invalidate()
        jobs = getattr(getattr(panel, "context_ports", None), "jobs", None)
        if jobs is not None and jobs.is_running:
            if self._cleanup_deadline is None:
                self._cleanup_deadline = monotonic()+8
                jobs.cancel("Live scenario finished; release its CV job")
            if monotonic() < self._cleanup_deadline:
                QTimer.singleShot(50, lambda: self._finish(error, details, blocked=blocked))
                return
            self.context.session_tainted = True
            blocked = False
            error = f"{error}; CV worker did not stop before cleanup".lstrip("; ")
        self.done = True
        if self.cancel_requested and not error:
            error = "Live journey cancelled"
        try:
            if error or self.parameters.get("screenshots", True):
                self.final_evidence["screenshot"] = self.screenshot("failure" if error else "finished")
        except Exception as capture_error:
            self.final_evidence["screenshot_error"] = str(capture_error)
        self.finishing.emit()
        try:
            if self.flow is not None and not self.advancing:
                self.flow.close()
            # Detached Code shares the disposable settings store. Stop its
            # captured processes before Canvas/Capture restoration writes it.
            code_sessions = getattr(self, "owned_code_sessions", None)
            if code_sessions is not None:
                code_sessions.close()
            try:
                capture_scope = getattr(self, "fixture_capture_scope", None)
                if capture_scope is not None:
                    from ..applied_cv_demo.capture_scope import OwnedPhotoCaptureScope
                    from ..program_overview.capture_scope import ProjectCaptureScope
                    if not isinstance(capture_scope, (OwnedPhotoCaptureScope, ProjectCaptureScope)):
                        raise TypeError("Live fixture Capture has no supported ownership scope")
                    # Releasing the imported frame emits Canvas source changes.
                    # Drain its CV job above, then release the exact owned source
                    # before restoring the original Canvas image and project.
                    capture_scope.close()
                if self.scene is not None and not self.retain_project:
                    self.scene.close()
            finally:
                self.cleanup.close()
                if policy is not None:
                    policy.invalidate()
                scope = getattr(self, "cv_dirty_scope", None)
                if scope is not None:
                    scope.restore()
            checks = self.audit.verify()
            self.final_evidence["restoration"] = checks
            failures = [check["name"] for check in checks if not check["passed"]]
            if failures:
                raise AssertionError("State was not restored: " + ", ".join(failures))
        except Exception as cleanup_error:
            self.context.session_tainted = True
            blocked = False
            error = f"{error}; cleanup failed: {cleanup_error}".lstrip("; ")
            details += "\n" + traceback.format_exc()
        self.final_evidence.update(steps=self.journal.steps,
                                   resources_before=getattr(self, "resources_before", {}))
        try:
            self.final_evidence.update(steps_path=self.journal.save(), resources_after=resource_snapshot())
        except Exception as evidence_error:
            blocked = False
            error = f"{error}; evidence failed: {evidence_error}".lstrip("; ")
        from ..demo_errors import completion_error
        error = completion_error(self, error)
        if blocked:
            self.blocked.emit(error, details)
        elif error:
            self.failed.emit(error, details)
        else:
            self.completed.emit(self.final_evidence)
