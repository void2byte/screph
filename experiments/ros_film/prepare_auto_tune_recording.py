"""Author one standard ROI Agent session (at most five real model invocations)."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
SCENARIO_ID = "experimental.ros-film-autotune-authoring"


def _prefix_count(directory, manifest_sha256):
    from application_test_lab.ros_film.agent_recording_runtime import FORMAT, MAX_CALLS, MAX_DOCUMENT
    from application_test_lab.ros_film.auto_tune_runtime import read_bounded
    raw = read_bounded(Path(directory) / "capture.json", MAX_DOCUMENT)
    if sha256(raw).hexdigest() != manifest_sha256:
        raise ValueError("Resume requires the pinned source capture SHA256")
    document = json.loads(raw)
    count = len(document.get("calls", []))
    if (document.get("format") != FORMAT or not 1 <= count < MAX_CALLS
            or document.get("origin_model_invocations") != count):
        raise ValueError("Resume needs a paid prefix and remaining model-call budget")
    return count


def build_plan(input_paths_file, recording_directory, *, replay=False, recover=False, resume_prefix=None, manifest_sha256="", context_sha256="", verify_background=False, prepare_only=False):
    from application_test_lab.plans import RunPlan
    from application_test_lab.model_budget import ModelLimits
    scenario = "experimental.ros-film-autotune-replay" if replay or recover else SCENARIO_ID
    if resume_prefix is not None and (replay or recover or prepare_only or verify_background):
        raise ValueError("Resume authoring cannot be combined with another recording mode")
    model_calls = (5 - _prefix_count(resume_prefix, manifest_sha256) if resume_prefix is not None
                   else 5 if not (replay or recover) else 1)
    return RunPlan((scenario,), parameters={scenario: {
        "input_paths_file": str(input_paths_file),
        "auto_tune_recording_directory": str(recording_directory),
        "auto_tune_manifest_sha256": manifest_sha256,
        "auto_tune_playback_context_sha256": context_sha256,
        "auto_tune_recover_capture": recover,
        "auto_tune_resume_prefix_directory": str(resume_prefix) if resume_prefix is not None else "",
        "auto_tune_background_navigation": verify_background,
        "auto_tune_prepare_only": prepare_only,
        "narration_enabled": False, "show_hints": False, "jokes_enabled": False,
        "character_enabled": False, "step_delay_ms": 25, "screenshots": True,
    }}, model_limits=ModelLimits(requests=model_calls, native_request_seconds=180,
        request_seconds=180), stop_on_failure=True).validated()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session-root", type=Path, required=True)
    parser.add_argument("--recording-directory", type=Path, required=True)
    parser.add_argument("--platform", default="windows")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--replay", action="store_true")
    mode.add_argument("--recover", action="store_true", help="Finish a pinned capture.json turn without another model call")
    mode.add_argument("--resume-session", action="store_true", help="Replay a pinned paid prefix, then author only missing responses in a fresh directory")
    parser.add_argument("--prefix-directory", type=Path)
    parser.add_argument("--manifest-sha256", default="")
    parser.add_argument("--playback-context-sha256", default="")
    parser.add_argument("--verify-background", action="store_true")
    mode.add_argument("--prepare-only", action="store_true", help="Qualify native chat controls and source without inference")
    mode.add_argument("--record-session", action="store_true",
                        help="Explicitly admit one reviewed Agent session with at most five model invocations")
    args = parser.parse_args(argv)
    session, recording = args.session_root.resolve(), args.recording_directory.resolve()
    prefix = args.prefix_directory.resolve() if args.prefix_directory is not None else None
    if args.resume_session != (prefix is not None):
        raise ValueError("Resume requires --prefix-directory; other modes must omit it")
    if prefix is not None and recording.is_relative_to(prefix):
        raise ValueError("Choose a recording directory outside the source prefix")
    if session.exists() or not (args.replay or args.recover) and recording.exists():
        raise ValueError("Choose fresh session and recording directories")
    if prefix is not None:
        _prefix_count(prefix, args.manifest_sha256)
    os.environ["SCREPH_ROS_FILM_EXPERIMENTS"] = "1"
    session.mkdir(parents=True)
    inputs = session / "input-paths.json"
    sources = REPO / "experiments/intro_film/media/machine-parts"
    inputs.write_text(json.dumps({"paths": [str(sources / f"parts-{i:02d}.png")
                                           for i in range(1, 4)]}), encoding="utf-8")
    if (args.replay or args.recover) and (not recording.is_dir() or len(args.manifest_sha256) != 64):
        raise ValueError("Replay requires an existing recording and pinned manifest SHA256")
    plan = build_plan(inputs, recording, replay=args.replay, recover=args.recover,
        resume_prefix=prefix,
        manifest_sha256=args.manifest_sha256, context_sha256=args.playback_context_sha256,
        verify_background=args.verify_background, prepare_only=args.prepare_only)
    plan_path = session / "authoring-plan.json"
    plan.save(plan_path)
    from application_test_lab.batch import main as batch_main
    return batch_main(["--project-root", str(REPO), "--config-root", str(session / "config"),
        "--workspace-root", str(session / "workspace"), "--report", str(session / "report.json"),
        "--plan", str(plan_path), "--platform", args.platform, "--timeout", "420"])


if __name__ == "__main__":
    raise SystemExit(main())
