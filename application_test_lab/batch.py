"""Batch frontend to the same controller and run-plan contract as the panel."""

import argparse
import json
import os
from pathlib import Path
import sys

from PySide6.QtCore import QCoreApplication, QObject, QTimer
from .cli_plans import add_plan_arguments, plan_from_arguments
from .controller import LaunchSettings, TestLabController


class BatchPlanController(QObject):
    def __init__(self, *, settings, session_root, report_path, plan, timeout_ms):
        super().__init__()
        self.lab = TestLabController(settings, session_root=session_root, parent=self)
        self.plan = plan
        self.report_path = report_path
        self.exit_code = 2
        self.had_error = False
        self.lab.event_received.connect(self._event)
        self.lab.error_received.connect(self._error)
        self.lab.process_output.connect(self._output)
        self.lab.process_finished.connect(self._finished)
        self.deadline = QTimer(self)
        self.deadline.setSingleShot(True)
        if timeout_ms is not None:
            self.deadline.setInterval(timeout_ms)
        self.deadline.timeout.connect(self._timed_out)

    def start(self):
        if self.deadline.interval() > 0:
            self.deadline.start()
        try:
            self.lab.run(self.plan, report_path=self.report_path)
        except (ValueError, OSError, RuntimeError) as error:
            self._error(str(error))
            self._finished(-1)

    def _event(self, event):
        print(json.dumps(event, ensure_ascii=True), flush=True)
        if event.get("event") == "run_completed":
            self.lab.shutdown()
            if not self.lab.session.is_process_running:
                self._finished(-1)

    @staticmethod
    def _output(channel, text):
        sys.stderr.write(f"[{channel}] {text}")
        sys.stderr.flush()

    def _error(self, message):
        self.had_error = True
        print("Application Test Lab error: " + str(message), file=sys.stderr, flush=True)

    def _timed_out(self):
        self._error("Application test batch exceeded its timeout")
        self.lab.shutdown()

    def _finished(self, exit_code):
        self.deadline.stop()
        passed = self.lab.report is not None and self.lab.report.get("status") == "passed"
        self.exit_code = 0 if passed and exit_code == 0 and not self.had_error else 2
        QCoreApplication.quit()


def parse_arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--config-root", type=Path, required=True)
    parser.add_argument("--workspace-root", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--python", type=Path, default=Path(sys.executable))
    parser.add_argument("--platform", default="offscreen")
    parser.add_argument("--windows-behind", action="store_true",
                        help="keep test windows below the user's windows (windows platform; not for demonstrations)")
    parser.add_argument("--model-config-root", type=Path)
    parser.add_argument("--timeout", type=int)
    add_plan_arguments(parser)
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_arguments(argv)
    if args.windows_behind:
        from .window_input import BEHIND_ENV
        os.environ[BEHIND_ENV] = "1"
    app = QCoreApplication.instance() or QCoreApplication([])
    try:
        plan = plan_from_arguments(args)
        settings = LaunchSettings(args.project_root.resolve(strict=True), args.config_root.resolve(),
                                  args.workspace_root.resolve(), args.python.resolve(strict=True), args.platform,
                                  args.model_config_root.resolve() if args.model_config_root else None)
        controller = BatchPlanController(settings=settings, session_root=args.report.resolve().parent,
            report_path=args.report.resolve(), plan=plan,
            timeout_ms=max(1, args.timeout) * 1000 if args.timeout is not None else None)
        QTimer.singleShot(0, controller.start)
    except (ValueError, KeyError, OSError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        return 2
    app.exec()
    return controller.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
