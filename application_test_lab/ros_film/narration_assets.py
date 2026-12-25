"""Preparation hook for the managed Test Lab narration phase."""
from pathlib import Path
from .story import screenplay, speech_entries


def prepare(identity, values, *, cancelled=lambda: False):
    from . import SCENARIO_ID
    from application_test_lab.narration import narration_asset
    if identity != SCENARIO_ID:
        raise ValueError("Unsupported ROS film narration route")
    root = Path(values["narration_asset_root"]).resolve(strict=True)
    for item in speech_entries(screenplay(values.get("screenplay_profile", "current"), values.get("narration_locale", "ru-RU"))[0]):
        if cancelled():
            raise RuntimeError("ROS film narration preparation cancelled")
        narration_asset(item["text"], root, locale=values.get("narration_locale", "ru-RU"))
    return str(root / "manifest.json")
