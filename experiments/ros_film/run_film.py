"""Run the ROS film through the shared Test Lab controller in a fresh session."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[1]
sys.path.insert(0, str(REPO))


def verify_free_space(existing, *, record_video):
    # The ROS film alone allows 4 GB of PNG frames, plus 1 GB for its
    # audio, observations and exact exported project/runtime evidence.
    required = 5_000_000_000 if record_video else 256 * 1024 * 1024
    if shutil.disk_usage(existing).free < required:
        raise ValueError(f"Film session requires at least {required:,} free bytes")
    return required


def build_plan(*, ros_python, input_paths_file, narration=True, record_video=False,
               screenplay_profile="current", locale="ru-RU"):
    from application_test_lab.plans import RunPlan
    from application_test_lab.ros_film import SCENARIO_ID
    from application_test_lab.ros_film.auto_tune_asset import DIRECTORY, MANIFEST_SHA256
    return RunPlan((SCENARIO_ID,), parameters={SCENARIO_ID: dict(
        ros_python=str(ros_python), input_paths_file=str(input_paths_file),
        narration_asset_root=str(ROOT / ("narration/chatgpt/zh-CN" if locale == "zh-CN" else "narration/google/ru-RU")),
        screenplay_profile=screenplay_profile,
        auto_tune_recording_directory=str(DIRECTORY), auto_tune_manifest_sha256=MANIFEST_SHA256,
        narration_enabled=narration, narration_locale=locale, show_hints=False,
        character_enabled=True, jokes_enabled=False, screenshots=True,
        debug_capture_actions=True, record_video=record_video, video_fps="24",
        speed_percent=150, action_pause_percent=75, step_delay_ms=25,
    )}, timeout_multiplier=3, stop_on_failure=True).validated()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session-root", type=Path, required=True)
    parser.add_argument("--ros-python", type=Path, required=True)
    parser.add_argument("--record-video", action="store_true")
    parser.add_argument("--locale", choices=("ru-RU", "zh-CN"), default="ru-RU")
    parser.add_argument("--screenplay-profile", choices=("current", "nyla-3.2"), default="current")
    parser.add_argument("--no-narration", action="store_true", help="Diagnostic rehearsal only")
    parser.add_argument("--platform", default="windows")
    args = parser.parse_args(argv)
    session = args.session_root.resolve()
    if session.exists():
        raise ValueError("Choose a fresh isolated session directory")
    ros_python = args.ros_python.resolve(strict=True)
    existing = session.parent
    while not existing.exists():
        existing = existing.parent
    verify_free_space(existing, record_video=args.record_video)
    os.environ["SCREPH_ROS_FILM_EXPERIMENTS"] = "1"
    os.environ["ROS_LOCALHOST_ONLY"] = "1"
    os.environ["QT_FFMPEG_DECODING_HW_DEVICE_TYPES"] = ","
    session.mkdir(parents=True)
    sources = REPO / "experiments/intro_film/media/machine-parts"
    inputs = session / "input-paths.json"
    inputs.write_text(json.dumps({"paths": [str(sources / f"parts-{i:02d}.png")
                                           for i in range(1, 4)]}), encoding="utf-8")
    plan = build_plan(ros_python=ros_python, input_paths_file=inputs,
                      narration=not args.no_narration, record_video=args.record_video,
                      screenplay_profile=args.screenplay_profile, locale=args.locale)
    plan_path = session / "film-plan.json"
    plan.save(plan_path)
    from application_test_lab.batch import main as batch_main
    return batch_main(["--project-root", str(REPO), "--config-root", str(session / "config"),
        "--workspace-root", str(session / "workspace"), "--report", str(session / "report.json"),
        "--plan", str(plan_path), "--platform", args.platform, "--timeout", "1800"])


if __name__ == "__main__":
    raise SystemExit(main())
