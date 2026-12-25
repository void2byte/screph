"""The authorial screenplay on the existing three native execution owners."""
from pathlib import Path
import json

from application_test_lab.plans import RunPlan

ROOT = Path(__file__).resolve().parent
PARTS = "experimental.intro-film-parts"
CODE = "experimental.intro-film-agent-code"
ANNOTATION = "experimental.intro-film-agent-replay"


def build_plan(*, narration="google", record_video=False, locale="ru-RU", native_run_report=None, revalidate_project=False):
    from .narration_profile import profile
    narration_folder = profile(locale, narration)["root"]
    if native_run_report is None:
        receipt = json.loads((ROOT / "verification/native-report.json").read_text("utf-8"))
        native_report = Path(receipt["report"])
    else:
        native_report = Path(native_run_report).resolve(strict=True)
    report = json.loads(native_report.read_text("utf-8"))
    inputs = report["plan"]["parameters"][PARTS]["input_paths_file"]
    evidence = ROOT / "verification"
    common = dict(narration_enabled=True, narration_locale=locale, show_hints=False,
                  narration_asset_root=str(ROOT / narration_folder), screenshots=True,
                  story_mode=True, speed_percent=200, action_pause_percent=50, step_delay_ms=40)
    return RunPlan((PARTS, CODE, ANNOTATION), parameters={
        PARTS: {**common, "input_paths_file": inputs, "include_batch": False,
                "cv_recording_directory": str(evidence / "native-agent-cv-evidence/recording"),
                "record_video": record_video, "video_fps": "24"},
        CODE: {**common, "recording_directory": str(evidence / "native-agent-code-evidence/recording"),
               "reviewed_source_sha256": "5cbc05b593e9bb6392565faea93c37ae60a440f8a8fc5edbb0d140cf2ed79d84",
               "native_run_report": str(native_report), "revalidate_project": revalidate_project, "record_video": record_video, "video_fps": "24"},
        ANNOTATION: {**common, "scene_id": "16", "record_video": record_video, "video_fps": "24",
                     "recording_directory": str(evidence / "native-agent-annotation-evidence/recording")},
    }, timeout_multiplier=3, stop_on_failure=False).validated()
