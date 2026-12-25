"""Bounded real settings consumer proof with an explicitly synthetic audio clock."""
from __future__ import annotations

import argparse
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QUrl
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import QApplication

from screph_character.demos.render_observation import CONSUMERS, ObservationComponents
from screph_character.demos.robot_scenario import TRAY


class SyntheticPlayerClock:
    """QMediaPlayer-shaped measurements; no media file/device/playback exists."""
    def __init__(self, source):
        self._source = QUrl.fromLocalFile(str(source.resolve()))
        self._elapsed = 0.
        self._state = QMediaPlayer.PlaybackState.StoppedState

    def source(self):
        return self._source

    def position(self):
        return round(self._elapsed*1000)

    def playbackState(self):
        return self._state

    def step(self, seconds):
        self._elapsed += seconds


class SyntheticNarration:
    def __init__(self, player):
        self.audio = SimpleNamespace(player=player)
        self.error = ""
        self.text = ""

    @property
    def busy(self):
        return self.audio.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    def play(self, text):
        self.text = text
        self.audio.player._elapsed = 0.
        self.audio.player._state = QMediaPlayer.PlaybackState.PlayingState

    def stop(self):
        self.audio.player._state = QMediaPlayer.PlaybackState.StoppedState


def run_consumers(surface, output=None):
    """Drive the actual execution command before all remaining real consumers."""
    output = Path(output) if output is not None else None
    actor, execution = surface.actor, surface.execution
    surface.show_page("tray_app_tab")
    source = (output or execution.output.parent) / "synthetic-tray-clock-source.no-audio"
    player = SyntheticPlayerClock(source)
    execution.clock = SimpleNamespace(elapsed=lambda: player._elapsed)
    execution.demo_narration = SyntheticNarration(player)
    execution.demo_narration.play(TRAY)
    start = [actor.robot.x(), actor.robot.y()]
    positions = [{"frame": -1, "position": start, "audio_clock_ms": player.position()}]
    with patch("screph_character.demos.robot_scenario.narration_asset", lambda text, root=None: source):
        flow = execution._move_presenter()
        surface.flows.append(flow)
        route, frame = [], 0
        # The consumer first waits for a progressing narration clock, then
        # starts walking and yields its movement wait. Advance both clocks at
        # every real actor frame throughout both waits.
        for wait in flow:
            if actor.motion.segments and not route:
                route = [{"action": segment.action, "start": asdict(segment.start), "end": asdict(segment.end),
                          "duration": segment.duration} for segment in actor.motion.segments]
            for _ in range(600):
                if wait.predicate():
                    break
                actor.advance_frame(1/60)
                player.step(1/60)
                positions.append({"frame": frame, "position": [actor.robot.x(), actor.robot.y()],
                                  "audio_clock_ms": player.position(), "motion_action": actor.motion_frame.action})
                frame += 1
            else:
                raise AssertionError("Execution movement did not complete within 600 actual actor frames")
    finish = [actor.robot.x(), actor.robot.y()]
    assert start == [320., 200.]
    assert abs(finish[0]-640.) < 1e-7 and abs(finish[1]-200.) < 1e-7
    assert any(320. < item["position"][0] < 640. for item in positions)
    assert actor.motion.reached and not actor.motion.blocked
    assert len(route) == 1 and route[0]["action"] == "walk"
    assert abs(route[0]["end"]["x"]-640.) < 1e-7 and abs(route[0]["duration"]-3.2) < 1e-7
    assert execution.demo_narration.text == TRAY and player.position() > 0
    report = {"scope": "Actual execution._move_presenter followed by actual TrayAppTab/LoggingSettingsTab consumers; injected synthetic QMediaPlayer-shaped clock, offscreen only",
              "audio_qualification": "Synthetic clock measurements only: no native playback, audio device, recording or native S1 qualification",
              "native_s1_qualified": False,
              "movement": {"start_anchor": start, "final_anchor": finish, "route": route,
                           "position_samples": positions, "reached": actor.motion.reached,
                           "blocked": actor.motion.blocked, "synthetic_clock_final_ms": player.position(),
                           "execution_events": list(execution.movement_events)}, "consumers": {}}
    for page_name, name, avoids in CONSUMERS[:2]:
        before = [actor.robot.x(), actor.robot.y()]
        surface.drive(surface.start_observation(page_name, name, avoids))
        page = surface.pages[page_name]
        receipt = surface.receipt(getattr(page, name), tuple(getattr(page, key) for key in avoids))
        assert receipt["observation"]["phase"] == "observed" and not receipt["observation"]["contact"]
        assert not any(receipt["whole_robot_overlaps"])
        assert receipt["position"] == before
        assert not actor.approach_state.point_ready and actor.point_target is None
        report["consumers"][name] = receipt
        if output is not None and name == "autostart_checkbox":
            surface.save(output / "moved-tray-autostart.png")
    logging_nav_start = [actor.robot.x(), actor.robot.y()]
    strict = surface.strict_nav("nav_logging.svg")
    assert logging_nav_start[0] > 639.99999 and logging_nav_start[1] == 200.
    assert strict.point_ready
    report["logging_navigation"] = {"start_anchor": logging_nav_start, "state": asdict(strict),
                                    "final_anchor": [actor.robot.x(), actor.robot.y()]}
    surface.show_page("logging_settings_tab")
    page_name, name, avoids = CONSUMERS[2]
    before = [actor.robot.x(), actor.robot.y()]
    surface.drive(surface.start_observation(page_name, name, avoids))
    receipt = surface.receipt(getattr(surface.logging, name), tuple(getattr(surface.logging, key) for key in avoids))
    assert receipt["observation"]["phase"] == "observed" and not receipt["observation"]["contact"]
    assert not any(receipt["whole_robot_overlaps"]) and receipt["position"] == before
    assert not actor.approach_state.point_ready and actor.point_target is None
    report["consumers"][name] = receipt
    if output is not None:
        surface.save(output / "logging-level.png")
    assert surface.settings.set_setting.call_count == 0 and surface.mouse.events == []
    assert surface.values() == surface.initial_values
    report.update(settings_writes=0, mouse_events=[], settings_values_unchanged=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-directory", type=Path)
    arguments = parser.parse_args()
    output = (arguments.output_directory or Path(__file__).resolve().parents[1] / "artifacts/presenter-move-components").resolve()
    output.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    surface = ObservationComponents(app, output)
    try:
        report = run_consumers(surface, output)
        root = Path(__file__).resolve().parents[2]
        source_files = ("screph_character/demos/render_presenter_move.py", "screph_character/tests/test_presenter_move_consumers.py",
                        "screph_character/demos/robot_presenter_move.py", "screph_character/demos/robot_scenario.py",
                        "screph_character/demos/robot_demo_evidence.py", "screph_character/demos/render_observation.py",
                        "screph_character/robot_actor.py", "screph_character/observation.py",
                        "screph_character/presentation/recovery.py", "screph_character/presentation/session.py",
                        "gui/tray_app_tab.py", "gui/logging_settings_tab.py", "gui/main_window.py")
        report["source_sha256"] = {name: sha256((root / name).read_bytes()).hexdigest() for name in source_files}
        report["platform"] = app.platformName()
        (output / "components.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
    finally:
        surface.close()


if __name__ == "__main__":
    main()
