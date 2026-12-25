"""Package-owned assets and generated evidence, independent of the working directory."""
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent
ASSETS_ROOT = PACKAGE_ROOT / "assets"
NARRATION_ROOT = ASSETS_ROOT / "narration"
ARTIFACTS_ROOT = PACKAGE_ROOT / "artifacts"
