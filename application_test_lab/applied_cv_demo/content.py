"""Finite catalog of distinct photographic authoring and processing workflows."""
from dataclasses import dataclass

from . import coins_content
from .workflows_content import COLOR_INTRO, COLOR_SCENES, DOCUMENT_INTRO, DOCUMENT_SCENES


@dataclass(frozen=True)
class AppliedDemo:
    scenario_id: str
    title: str
    description: str
    speech_text: str
    asset_key: str
    method_id: str
    scenes: tuple


DEMONSTRATIONS = (
    AppliedDemo("demo.applied-coins", coins_content.TITLE, coins_content.DESCRIPTION,
                coins_content.INTRO_SPEECH, "coins", "Hough-Circles", coins_content.SCENES),
    AppliedDemo("demo.applied-color", *COLOR_INTRO, "color", "Color HSV", COLOR_SCENES),
    AppliedDemo("demo.applied-document", *DOCUMENT_INTRO, "document", "AdaptiveThreshold", DOCUMENT_SCENES),
)
DEFINITIONS = {item.scenario_id: item for item in DEMONSTRATIONS}
