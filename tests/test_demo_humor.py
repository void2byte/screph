from types import SimpleNamespace
import json

import pytest
from PySide6.QtCore import QObject, Signal

from application_test_lab.demo_humor import alternative_speech, fill_silent_wait
from application_test_lab.demo_humor_content import HUMOR_LINES
from application_test_lab.demo_script_catalog import scene_cards
from application_test_lab.demonstrations import DEMONSTRATIONS, demo_plan
from application_test_lab.narration import text_key
from application_test_lab.narration_catalog import source_texts


@pytest.mark.parametrize("character", (True, False))
def test_every_route_has_exact_humorous_speech_independent_of_character(character):
    from application_test_lab.demo_authoring import scene_edit
    assert set(HUMOR_LINES) == {d.scenario_id for d in DEMONSTRATIONS}
    plan = demo_plan(tuple(HUMOR_LINES), dict(jokes_enabled=True, character_enabled=character, record_video=False))
    for identity, lines in HUMOR_LINES.items():
        cards = {c.key: c for c in scene_cards(identity)}
        ex = SimpleNamespace(scenario_id=identity, parameters=plan.parameters[identity], final_evidence={})
        inventory = source_texts((identity,), include_launch_notice=False, jokes_enabled=True)
        for line in lines:
            authored = scene_edit(ex, line.scene)
            if authored is not None:
                # The shipped inline score is an authored scene too: keep its
                # words and timing instead of substituting an automatic joke.
                assert alternative_speech(ex, cards[line.scene].speech_text) == cards[line.scene].speech_text
                assert text_key(authored["speech_text"]) in inventory
                assert text_key(line.speech_text) not in inventory
                assert text_key(line.wait_speech) not in inventory
                continue
            assert alternative_speech(ex, cards[line.scene].speech_text) == line.speech_text
            assert inventory[text_key(line.speech_text)] == line.speech_text
            assert inventory[text_key(line.wait_speech)] == line.wait_speech
            assert ex.final_evidence["demo_humor"][-1]["scene"] == line.scene


def test_disabled_humor_and_explicit_author_edits_keep_their_exact_speech():
    from application_test_lab.demo_authoring import empty_script, default_scene
    identity = "demo.canvas-multiselect"
    line = HUMOR_LINES[identity][0]
    card = next(c for c in scene_cards(identity) if c.key == line.scene)
    ex = SimpleNamespace(scenario_id=identity, parameters={"jokes_enabled":False}, final_evidence={})
    assert alternative_speech(ex, card.speech_text) == card.speech_text
    assert text_key(line.speech_text) not in source_texts((identity,), jokes_enabled=False)
    document = empty_script(identity)
    document["scenes"][card.key] = default_scene(card)
    document["scenes"][card.key]["speech_text"] = "Точная авторская реплика."
    ex.parameters.update(jokes_enabled=True, demo_script=json.dumps(document))
    assert alternative_speech(ex, card.speech_text) == card.speech_text
    inventory = source_texts((identity,), script_documents={identity:document}, jokes_enabled=True)
    assert "Точная авторская реплика." in inventory.values()
    assert line.speech_text not in inventory.values()


@pytest.mark.parametrize("character", (True, False))
def test_real_silent_wait_gets_only_one_contextual_clip_and_no_artificial_hold(monkeypatch, character):
    from application_test_lab import narration
    identity = "demo.canvas-multiselect"
    line = HUMOR_LINES[identity][0]
    spoken = next(c.speech_text for c in scene_cards(identity) if c.key == line.scene)
    played = []
    voice = SimpleNamespace(locale="ru-RU", busy=False, error="", play=lambda text,**kw:played.append((text,kw)))
    monkeypatch.setattr(narration,"narrator",lambda ex:voice)
    ex = SimpleNamespace(scenario_id=identity,parameters={"jokes_enabled":True,"narration_enabled":True,"character_enabled":character},final_evidence={})
    alternative_speech(ex,spoken)
    assert fill_silent_wait(ex,1)
    assert not fill_silent_wait(ex,1)
    assert not fill_silent_wait(ex,2)
    assert played == [(line.wait_speech, {"wait_filler":True})]
    alternative_speech(ex,"Следующая инструкция.")
    assert not fill_silent_wait(ex,3)


def test_next_instruction_waits_for_joke_end_without_accepting_ordinary_overlap(monkeypatch,tmp_path):
    from application_test_lab import narration, narration_checks

    class Audio(QObject):
        started=Signal()
        finished=Signal()
        def __init__(self,parent):
            super().__init__(parent)
            self.busy=False
            self.error=""
            self.player=SimpleNamespace(position=lambda:1000)
        def play(self,path):
            self.busy=True
            self.started.emit()
        def stop(self):
            self.busy=False

    ex=QObject()
    ex.scenario_id="demo.canvas-multiselect"
    ex.parameters={"narration_enabled":True,"jokes_enabled":True,"narration_locale":"ru-RU"}
    ex.final_evidence={}
    monkeypatch.setattr(narration,"AudioDescription",Audio)
    monkeypatch.setattr(narration,"narration_asset",lambda text,**kw:tmp_path/'voice.wav')
    monkeypatch.setattr(narration_checks,"duration_expectation",lambda path:dict(duration_s=1.,source="wav_frames"))
    monkeypatch.setattr(narration_checks,"playback_snapshot",lambda audio:dict(position_s=1.,started=True,media_status="EndOfMedia",error="",muted=False,volume=1.))
    voice=narration.narrator(ex)
    finished=[]
    voice.finished.connect(lambda:finished.append(voice.text))
    joke=HUMOR_LINES[ex.scenario_id][0].wait_speech
    voice.play(joke,wait_filler=True)
    voice.play("Следующая инструкция.")
    assert voice.text == joke and voice.busy
    with pytest.raises(RuntimeError,match="preceding description"):
        voice.play("Ещё одна инструкция.")
    voice.audio.busy=False
    voice.audio.finished.emit()
    assert voice.text == "Следующая инструкция." and voice.busy and not finished
    voice.audio.busy=False
    voice.audio.finished.emit()
    assert finished == ["Следующая инструкция."] and not voice.busy


def test_humor_preference_persists_and_plan_is_a_launch_snapshot(tmp_path):
    from settings_modules.settings_manager import SettingsManager
    from application_test_lab.demonstration_preferences import DemonstrationPreferences, JOKES_ENABLED_KEY
    settings=SettingsManager(str(tmp_path/'settings.json'))
    prefs=DemonstrationPreferences(settings)
    assert not prefs.jokes_enabled()
    assert prefs.set_jokes_enabled(True)
    plan=demo_plan(("demo.canvas-multiselect",),dict(jokes_enabled=prefs.jokes_enabled(),record_video=False))
    assert DemonstrationPreferences(SettingsManager(str(tmp_path/'settings.json'))).jokes_enabled()
    assert prefs.set_jokes_enabled(False)
    assert plan.parameters['demo.canvas-multiselect']['jokes_enabled'] is True
    assert settings.set_setting(JOKES_ENABLED_KEY,"invalid") is False


def test_both_settings_surfaces_persist_humor_independently_of_character(qtbot,tmp_path):
    from gui.demonstration_settings import DemonstrationSettingsGroup
    from application_test_lab.ui.demonstrations_panel import DemonstrationsPanel
    from settings_modules.settings_manager import SettingsManager
    from application_test_lab.demonstration_preferences import DemonstrationPreferences
    settings=SettingsManager(str(tmp_path/'settings.json'))
    group=DemonstrationSettingsGroup(settings_manager=settings)
    panel=DemonstrationsPanel(settings_manager=settings)
    qtbot.addWidget(group)
    qtbot.addWidget(panel)
    group.character_enabled.setChecked(False)
    group.jokes_enabled.setChecked(True)
    panel._refresh_character_preference()
    assert panel.jokes_enabled.isChecked() and not panel.character_enabled.isChecked()
    assert panel._options()['jokes_enabled'] is True
    panel.jokes_enabled.setChecked(False)
    assert not DemonstrationPreferences(settings).jokes_enabled()
