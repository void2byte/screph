"""Run the functional ROS chain through TestLabController in the full application."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def build_plan(*, ros_python, input_paths_file):
    from application_test_lab.plans import RunPlan
    from application_test_lab.ros_film.workflow import SCENARIO_ID
    from application_test_lab.ros_film.auto_tune_asset import DIRECTORY, MANIFEST_SHA256
    return RunPlan((SCENARIO_ID,), parameters={SCENARIO_ID: dict(
        ros_python=str(ros_python), input_paths_file=str(input_paths_file),
        auto_tune_recording_directory=str(DIRECTORY), auto_tune_manifest_sha256=MANIFEST_SHA256,
    )}, stop_on_failure=True).validated()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session-root", type=Path, required=True)
    parser.add_argument("--ros-python", type=Path, required=True)
    parser.add_argument("--platform", default="windows")
    args = parser.parse_args(argv)
    session = args.session_root.resolve()
    if session.exists():
        raise ValueError("Choose a fresh isolated session directory")
    ros_python = args.ros_python.resolve(strict=True)
    os.environ["SCREPH_ROS_FILM_EXPERIMENTS"] = "1"
    os.environ["ROS_LOCALHOST_ONLY"] = "1"
    os.environ["QT_FFMPEG_DECODING_HW_DEVICE_TYPES"] = ","
    session.mkdir(parents=True)
    sources = ROOT / "experiments/intro_film/media/machine-parts"
    inputs = session / "input-paths.json"
    inputs.write_text(json.dumps({"paths": [str(sources / f"parts-{i:02d}.png")
                                           for i in range(1, 4)]}), encoding="utf-8")
    plan_path = session / "workflow-plan.json"
    build_plan(ros_python=ros_python, input_paths_file=inputs).save(plan_path)
    from application_test_lab.batch import main as batch_main
    return batch_main(["--project-root", str(ROOT), "--config-root", str(session / "config"),
        "--workspace-root", str(session / "workspace"), "--report", str(session / "report.json"),
        "--plan", str(plan_path), "--platform", args.platform, "--timeout", "540"])


if __name__ == "__main__":
    raise SystemExit(main())
