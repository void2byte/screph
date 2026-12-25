"""Direct CV practice uses the same preference, with pause, Stop and repeat."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from application_test_lab.demonstration_preferences import DemonstrationPreferences
from screen_selector.cv.practice.catalog import EXERCISES
from screen_selector.cv.practice.demonstration import PracticeDemonstration
from screph_character.demos.native_practice import NativePracticeCharacter
from settings_modules.settings_manager import SettingsManager
from tests.test_cv_practice_lessons import DelayedNarration


def test_direct_practice_snapshots_toggle_for_each_play_and_cleans_up_on_stop(qtbot, tmp_path):
    host = QWidget()
    qtbot.addWidget(host)
    settings = SettingsManager(str(tmp_path / "settings.json"))
    preference = DemonstrationPreferences(settings)
    exercise = next(item for item in EXERCISES if item.method_id == "Edges")
    dialog = PracticeDemonstration(host, exercise)
    companion = NativePracticeCharacter(dialog, settings_manager=settings)
    narrator = DelayedNarration()
    dialog.set_narration(narrator)
    dialog.show()
    qtbot.mouseClick(dialog.play, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: companion.execution is not None
                    and companion.execution.demonstration_character.director.actor is not None)
    sidecar = companion.execution.demonstration_character
    assert dialog.playback.state == "narrating"
    assert preference.set_character_enabled(False)
    qtbot.mouseClick(dialog.pause, Qt.MouseButton.LeftButton)
    assert dialog.playback.state == "paused" and companion.execution.clock.paused
    elapsed = sidecar.director.actor.robot.time
    qtbot.wait(80)
    assert sidecar.director.actor.robot.time == elapsed
    qtbot.mouseClick(dialog.stop, Qt.MouseButton.LeftButton)
    assert companion.execution is None and not sidecar.timer.isActive()
    assert companion.last_evidence["character"]["extra_animation_waits"] == 0
    qtbot.mouseClick(dialog.play, Qt.MouseButton.LeftButton)
    assert dialog.playback.state == "narrating" and companion.execution is None
    assert preference.set_character_enabled(True)
    assert companion.execution is None  # Changing the default cannot replace the running presentation.
    qtbot.mouseClick(dialog.stop, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(dialog.play, Qt.MouseButton.LeftButton)
    assert companion.execution is not None
    dialog.close()
    assert companion._closed and companion.execution is None
