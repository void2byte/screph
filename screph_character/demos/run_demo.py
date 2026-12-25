"""Run the character scenario through the standard TestLabController and RunPlan."""
import json
import os
import shutil
from datetime import datetime
from pathlib import Path
import sys

from screph_character.demos.bootstrap import PROJECT, DEMO_ROOT, SCENARIO_ID, install
from screph_character.paths import ARTIFACTS_ROOT


def main():
    install()
    # Test Lab executes demos/main.py by path; provide its source-project import root.
    os.environ["PYTHONPATH"] = str(PROJECT)
    ARTIFACTS_ROOT.mkdir(parents=True, exist_ok=True)
    from PySide6.QtCore import QCoreApplication, QTimer
    from application_test_lab.controller import LaunchSettings
    from application_test_lab.batch import BatchPlanController
    from application_test_lab.plans import RunPlan
    from application_test_lab.guided_tour.encode import encode

    app = QCoreApplication([])
    session = ARTIFACTS_ROOT/"runs"/datetime.now().strftime("%Y%m%d-%H%M%S")
    session.mkdir(parents=True, exist_ok=False)
    settings = LaunchSettings(DEMO_ROOT, session/"config", session/"workspace", Path(sys.executable), "windows")
    plan = RunPlan((SCENARIO_ID,), timeout_multiplier=3)
    plan.save(session/"plan.json")
    batch = BatchPlanController(settings=settings, session_root=session,
        report_path=session/"report.json", plan=plan, timeout_ms=180_000)
    QTimer.singleShot(0, batch.start)
    app.exec()
    if batch.exit_code:
        return batch.exit_code
    movie = session/"workspace"/"robot-demo"
    encoded = encode(movie)
    if encoded["status"] != "passed":
        print(json.dumps(encoded, ensure_ascii=False))
        return 3
    staged = ARTIFACTS_ROOT/"screph-robot-demo.writing.mp4"
    shutil.copy2(movie/encoded["output"], staged)
    staged.replace(ARTIFACTS_ROOT/"screph-robot-demo.mp4")
    (ARTIFACTS_ROOT/"latest.json").write_text(json.dumps({"session": str(session),
        "video": str(movie/encoded["output"]), "report": str(session/"report.json"),
        "encoding": encoded}, ensure_ascii=False, indent=2), encoding="utf-8")
    print("ROBOT_DEMO_VIDEO="+str(movie/encoded["output"]), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
