"""Run the long Screph character showcase in one isolated Test Lab session."""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import sys

from screph_character.paths import ARTIFACTS_ROOT


def parse_arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session-root", type=Path,
                        help="New isolated session directory (must not already exist)")
    parser.add_argument("--platform", choices=("windows", "offscreen"), default="windows")
    parser.add_argument("--no-video", action="store_true", help="Run without recording or export")
    parser.add_argument("--speed-percent", type=int, choices=range(25, 201), default=100,
                        metavar="25..200")
    return parser.parse_args(argv)


def showcase_parameters(args):
    return {"step_delay_ms": 80, "screenshots": True, "demo_script": "",
            "show_hints": False, "narration_enabled": True, "narration_locale": "ru-RU",
            "speed_percent": args.speed_percent, "action_pause_percent": 100,
            "intro_seconds": 7, "video_fps": "24", "video_steps": "",
            "debug_capture_actions": True, "record_video": not args.no_video,
            "reduced_motion": False}


def find_movie_manifest(workspace, *, required=True):
    """Only accept the single journey created in this fresh workspace."""
    workspace = Path(workspace).resolve()
    matches = list((workspace / "journeys").glob("*/movie.json"))
    if not matches and not required:
        return None
    if len(matches) != 1:
        raise RuntimeError(f"Expected one showcase movie manifest, found {len(matches)}")
    path = matches[0]
    if path.is_symlink() or not path.resolve().is_relative_to(workspace):
        raise ValueError("Showcase movie manifest is outside its workspace")
    return path.resolve()


def _write_json(path, document):
    path.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")


def finish_session(session, *, exit_code, no_video, encoder=None, artifacts_root=ARTIFACTS_ROOT):
    """Publish reusable output only after scenario, shutdown and export succeed."""
    session, artifacts_root = Path(session), Path(artifacts_root)
    report_path = session / "report.json"
    receipt = {"session": str(session), "report": str(report_path), "movie": None,
               "video": None, "encoding": {"status": "not_requested" if no_video else "not_started"}}
    result_code = exit_code
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
        if (exit_code or report.get("status") != "passed"
                or report.get("process_exit_code") != 0 or report.get("shutdown_status") != "passed"):
            result_code = exit_code or 2
            receipt["status"] = "failed"
        else:
            manifest = find_movie_manifest(session / "workspace", required=not no_video)
            receipt["movie"] = str(manifest) if manifest else None
            if not no_video:
                if encoder is None:
                    from application_test_lab.guided_tour.encode import encode
                    encoder = encode
                encoded = encoder(manifest.parent)
                receipt["encoding"] = encoded
                if encoded.get("status") != "passed":
                    result_code = 3
                else:
                    video = (manifest.parent / encoded["output"]).resolve(strict=True)
                    if not video.is_relative_to(manifest.parent) or video.suffix.lower() != ".mp4":
                        raise ValueError("Encoder returned a video outside its movie directory")
                    receipt["video"] = str(video)
                    artifacts_root.mkdir(parents=True, exist_ok=True)
                    staged = artifacts_root / "screph-coins-showcase.writing.mp4"
                    shutil.copy2(video, staged)
                    reusable = artifacts_root / "screph-coins-showcase.mp4"
                    staged.replace(reusable)
                    receipt["reusable_video"] = str(reusable)
            receipt["status"] = "passed" if result_code == 0 else "failed"
        if result_code == 0:
            artifacts_root.mkdir(parents=True, exist_ok=True)
            _write_json(artifacts_root / "latest-showcase.json", receipt)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
        receipt.update(status="failed", error=str(error))
        result_code = result_code or 3
    _write_json(session / "showcase-result.json", receipt)
    print("SHOWCASE_SESSION=" + str(session), flush=True)
    print("SHOWCASE_REPORT=" + str(report_path), flush=True)
    if receipt["movie"]:
        print("SHOWCASE_MOVIE=" + receipt["movie"], flush=True)
    if receipt["video"]:
        print("SHOWCASE_VIDEO=" + receipt["video"], flush=True)
    if receipt.get("error"):
        print(receipt["error"], file=sys.stderr, flush=True)
    return result_code


def main(argv=None):
    # Parse first: --help needs neither QApplication nor the application bootstrap.
    args = parse_arguments(argv)
    from screph_character.demos.bootstrap import DEMO_ROOT, PROJECT, SHOWCASE_ID, install
    install()
    os.environ["PYTHONPATH"] = str(PROJECT)
    from PySide6.QtCore import QCoreApplication, QTimer
    from application_test_lab.batch import BatchPlanController
    from application_test_lab.controller import LaunchSettings
    from application_test_lab.plans import RunPlan

    session = (args.session_root or ARTIFACTS_ROOT / "showcase-runs" /
               datetime.now().strftime("%Y%m%d-%H%M%S-%f")).resolve()
    try:
        plan = RunPlan((SHOWCASE_ID,), parameters={SHOWCASE_ID: showcase_parameters(args)},
                       timeout_multiplier=3).validated()
        session.mkdir(parents=True, exist_ok=False)
        plan.save(session / "plan.json")
        app = QCoreApplication.instance() or QCoreApplication([])
        settings = LaunchSettings(DEMO_ROOT, session / "config", session / "workspace",
                                  Path(sys.executable), args.platform)
        batch = BatchPlanController(settings=settings, session_root=session,
            report_path=session / "report.json", plan=plan, timeout_ms=1_020_000)
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        print(str(error), file=sys.stderr)
        return 2
    QTimer.singleShot(0, batch.start)
    app.exec()
    return finish_session(session, exit_code=batch.exit_code, no_video=args.no_video)


if __name__ == "__main__":
    raise SystemExit(main())
