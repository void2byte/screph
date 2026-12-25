"""Start the prepared film using one existing Test Lab panel and managed child."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[1]
sys.path.insert(0, str(REPO))


SHOW_RESERVE_BYTES = 256 * 1024 * 1024
# Three routes each use PngWriter's 2 GB bound; leave room for settings,
# screenshots and terminal reports even when all three recordings reach it.
RECORDING_FRAME_BUDGET_BYTES = 3 * 2_000_000_000


def check_session_space(session, *, record_video=False):
    """Check the actual destination volume without creating a session or GUI."""
    existing = session.resolve()
    while not existing.exists():
        existing = existing.parent
    free = shutil.disk_usage(existing).free
    required = SHOW_RESERVE_BYTES + (RECORDING_FRAME_BUDGET_BYTES if record_video else 0)
    if free < required:
        mode = "recording" if record_video else "show"
        raise ValueError(f"Insufficient disk space for film {mode} at {existing}: "
                         f"{free:,} bytes free; at least {required:,} bytes required. "
                         "Free space before launching the film.")
    return {"volume_path": str(existing), "free_bytes": free, "required_bytes": required}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session-root", type=Path, required=True)
    parser.add_argument("--narration", choices=("google", "draft", "chatgpt"), default="google")
    parser.add_argument("--locale", choices=("ru-RU", "en-US", "zh-CN"), default="ru-RU")
    parser.add_argument("--record-video", action="store_true",
                        help="Record the native routes; requires room for three bounded PNG recordings")
    parser.add_argument("--native-run-report", type=Path)
    parser.add_argument("--revalidate-project", action="store_true")
    args = parser.parse_args(argv)
    if args.revalidate_project and args.native_run_report is None:
        parser.error("--revalidate-project requires --native-run-report")
    session = args.session_root.resolve()
    if session.exists():
        raise ValueError("Choose a fresh isolated session directory")
    check_session_space(session, record_video=args.record_video)
    os.environ["SCREPH_INTRO_FILM_EXPERIMENTS"] = "1"
    # This host's DXVA decoder exhausted its surface pool during cold startup.
    # Keep the prepared 1080p opening on Qt's software decoder for this launcher.
    # https://doc.qt.io/qt-6/advanced-ffmpeg-configuration.html
    os.environ["QT_FFMPEG_DECODING_HW_DEVICE_TYPES"] = ","
    from experiments.intro_film.show_plan import build_plan
    from application_test_lab.intro_film.narration_assets import prepare
    from application_test_lab.intro_film.opening import validate_manifest
    plan = build_plan(narration=args.narration, record_video=args.record_video, locale=args.locale, native_run_report=args.native_run_report, revalidate_project=args.revalidate_project)
    manifest = ROOT / ("renders/opening/manifest.json" if args.locale == "ru-RU"
                       else f"renders/opening/{args.locale}/manifest.json")
    validate_manifest(str(manifest))
    from application_test_lab.intro_film.story import screenplay
    _, screenplay_hash = screenplay(args.locale)
    opening_document = json.loads(manifest.read_text("utf-8"))
    from experiments.intro_film.narration_profile import profile
    expected_voice = profile(args.locale, args.narration)["voice"]
    if opening_document["narration"]["voice"] != expected_voice:
        raise ValueError("Opening voice differs from the selected narration; prepare it again before showing")
    if opening_document.get("screenplay", {}).get("sha256") != screenplay_hash:
        raise ValueError("Opening belongs to an older screenplay; prepare it again before showing")
    for identity in plan.scenario_ids:
        prepare(identity, plan.parameters[identity])
    from PySide6.QtCore import QTimer
    from ui_common.qt_application import create_application
    from application_test_lab.window import ApplicationTestLabWindow
    from application_test_lab.intro_film.coordinator import FilmCoordinator
    app = create_application(sys.argv)
    app.setApplicationName("Screph Application Test Lab")
    panel = ApplicationTestLabWindow(project_root=REPO, session_root=session)
    panel.options.load_plan(plan)
    panel.scenario_panel.select_ids(plan.scenario_ids)
    plan.save(session / "film-plan.json")
    coordinator = FilmCoordinator(panel, plan, manifest)
    panel.show()
    QTimer.singleShot(0, coordinator.start)
    try:
        exit_code = int(app.exec())
        return exit_code or (0 if coordinator.evidence.get("status") == "passed" else 1)
    finally:
        panel.control_server.close()


if __name__ == "__main__":
    raise SystemExit(main())
