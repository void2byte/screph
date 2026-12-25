"""Read-only playback in existing windows, using the shared scenario runner."""
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QObject, QTimer, Signal
from shiboken6 import isValid

from .context import ScenarioContext
from .live_navigation import LIVE_SETUP_SCENES, LiveSetupNavigation
from .live_session import BorrowedWindows
from .playback_policy import CURRENT_WINDOW_DEMOS, current_selector, live_unavailable_reason
from .program_overview.execution import ProgramOverviewExecution, present_scenes
from .reports import write_document
from .runner import ScenarioPlanRunner


def _setup_journey(ex):
    yield from present_scenes(ex, LIVE_SETUP_SCENES, LiveSetupNavigation,
                              "Подключения, модели и голосовой ввод")


class ExistingWindowContext(ScenarioContext):
    def __init__(self, application, selector, **kwargs):
        super().__init__(application, **kwargs)
        self.selector = selector

    def ensure_selector(self):
        if self.selector is None or not isValid(self.selector):
            raise RuntimeError("The borrowed Selector window was closed")
        return self.selector


class ReadOnlySetupExecution(ProgramOverviewExecution):
    def __init__(self, context, *, parameters, parent=None):
        super().__init__(context, parameters={**parameters, "screenshots": False, "record_video": False},
                         parent=parent, scenario_id="demo.setup-models-accounts",
                         journey=_setup_journey, read_only=True)

    def start(self):
        reason = live_unavailable_reason(self.context.application, self.context.selector)
        if reason:
            self.blocked.emit(reason, "")
            return
        windows = BorrowedWindows((self.context.application.main_window, self.context.selector), self.cancel, self)
        self.defer(windows.close)
        try:
            super().start()
        except Exception as error:
            self._finish(str(error))


def create_read_only_execution(scenario_id, context, *, parameters, parent=None):
    if scenario_id != "demo.setup-models-accounts":
        raise ValueError("This demonstration requires an educational window")
    return ReadOnlySetupExecution(context, parameters=parameters, parent=parent)


class LivePlaybackController(QObject):
    event_received = Signal(object)
    report_saved = Signal(object, str)
    error_received = Signal(str)
    process_finished = Signal(int)

    def __init__(self, application, *, session_root, parent=None):
        super().__init__(parent)
        self.application = application
        self.session_root = Path(session_root)
        self.runner = None
        self.session = SimpleNamespace(is_process_running=False, terminate=self.shutdown)
        self._finished = False

    def run(self, plan):
        if not set(plan.scenario_ids).issubset(CURRENT_WINDOW_DEMOS):
            raise ValueError("Unsafe demonstration in a live plan")
        selector = current_selector(self.application)
        reason = live_unavailable_reason(self.application, selector)
        if reason:
            raise RuntimeError(reason)
        self.plan = plan
        context = ExistingWindowContext(self.application, selector,
                                        workspace_root=self.session_root / "workspace")
        self.runner = ScenarioPlanRunner(context, plan, parent=self,
                                         execution_factory=create_read_only_execution)
        self.runner.event_emitted.connect(self.event_received)
        self.runner.completed.connect(self._completed)
        self.session.is_process_running = True
        self.runner.start()

    def _completed(self, report):
        if self._finished:
            return
        self._finished = True
        path = self.session_root / "report.json"
        try:
            write_document(path, report)
        except Exception as error:
            self.error_received.emit(str(error))
        self.report_saved.emit(report, str(path))
        self.session.is_process_running = False
        # Keep the runner alive until all terminal signals have unwound.
        QTimer.singleShot(0, lambda: self.process_finished.emit(0))

    def shutdown(self):
        if self.runner is not None and not self._finished:
            self.runner.cancel()
