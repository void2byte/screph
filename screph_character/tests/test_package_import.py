"""Import and entry-point contracts of the movable reusable package."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

from screph_character.paths import PACKAGE_ROOT


def test_package_import_and_help_from_unrelated_directory(tmp_path):
    source_root = tmp_path / "source tree with spaces"
    shutil.copytree(PACKAGE_ROOT, source_root / "screph_character",
                    ignore=shutil.ignore_patterns("artifacts", "archive", "tests", "__pycache__"))
    working_directory = tmp_path / "unrelated working directory"
    working_directory.mkdir()
    environment = dict(os.environ, PYTHONPATH=str(source_root), PYTHONUTF8="1")
    script = """
import sys
from pathlib import Path
before = list(sys.path)
from screph_character import RobotActor, BrandRobot, CHARACTER_NAME, ContactGestures, MonitorPerformance
from screph_character.score_playback import ScorePlayback
from screph_character.paths import ASSETS_ROOT, NARRATION_ROOT
from screph_character.logo_motion import LogoMotion, SOURCE
from PySide6.QtWidgets import QApplication
assert CHARACTER_NAME == "\u0421\u043a\u0440\u0435\u043f"
assert RobotActor.__module__ == "screph_character.robot_actor"
assert BrandRobot.__module__ == "screph_character.brand_robot"
assert QApplication.instance() is None
assert sys.path == before
assert not any(name.startswith("application_test_lab") for name in sys.modules)
assert not any(name.startswith("screph_character.demos") for name in sys.modules)
assert SOURCE.is_relative_to(ASSETS_ROOT) and SOURCE.is_file()
assert (NARRATION_ROOT / "manifest.json").is_file()
LogoMotion()
"""
    imported = subprocess.run([sys.executable, "-c", script], cwd=working_directory,
                              env=environment, capture_output=True, text=True, timeout=30)
    assert imported.returncode == 0, imported.stdout + imported.stderr
    help_result = subprocess.run([sys.executable, "-m", "screph_character", "--help"],
                                 cwd=working_directory, env=environment,
                                 capture_output=True, text=True, timeout=30)
    assert help_result.returncode == 0, help_result.stdout + help_result.stderr
    assert "--snapshot" in help_result.stdout
