"""Author documents are reproducible, tied to the sources and execute no code."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from application_test_lab.demo_authoring import (
    ScriptStore, builtin_script, default_scene, empty_script, export_agent_brief,
    rendered_scene, scene_edit, validate_script, validated_parameter,
)
from application_test_lab.demo_script_catalog import scene_cards
from application_test_lab.demonstrations import DEMONSTRATIONS, demo_plan
from application_test_lab.narration import text_key
from application_test_lab.narration_catalog import source_texts
from application_test_lab.plans import RunPlan


def edited(identity="demo.program-overview", index=1):
    card = scene_cards(identity)[index]
    document = empty_script(identity)
    document["scenes"][card.key] = default_scene(card)
    return document, document["scenes"][card.key], card


def test_every_demo_has_unique_current_editor_cards():
    for definition in DEMONSTRATIONS:
        cards = scene_cards(definition.scenario_id)
        assert len(cards) > 1
        assert cards[0].key == "introduction"
        assert len({card.key for card in cards}) == len(cards)
        document = empty_script(definition.scenario_id)
        document["scenes"] = {card.key: default_scene(card) for card in cards}
        assert validate_script(document) == document


def test_snapshot_roundtrip_keeps_authored_text_timing_and_commands(tmp_path):
    document, edit, card = edited()
    edit.update(visual_text="Покажем результат", speech_text="Результат появится справа.",
                agent_notes="Увеличить рамку при проверке", minimum_seconds=12.5,
                timing={"drag": 3.2}, commands=[{"kind": "action"}, {"kind": "narration"},
                                               {"kind": "pause", "seconds": 2}])
    store = ScriptStore(tmp_path)
    store.save(document)
    assert store.load(document["scenario_id"]) == document
    plan = demo_plan((document["scenario_id"],), {"record_video": False},
                     script_documents={document["scenario_id"]: document})
    edit["speech_text"] = "Правка после отправки"
    replay = RunPlan.from_document(plan.to_document())
    execution = SimpleNamespace(scenario_id=document["scenario_id"], parameters=replay.parameters[document["scenario_id"]])
    assert scene_edit(execution, card.key)["speech_text"] == "Результат появится справа."
    assert rendered_scene(execution, "introduction")["title"] == scene_cards(document["scenario_id"])[0].title
    assert "Увеличить рамку" in export_agent_brief(store.load(document["scenario_id"]))


@pytest.mark.parametrize("commands", [
    [{"kind": "action"}],
    [{"kind": "action"}, {"kind": "action"}, {"kind": "narration"}],
    [{"kind": "action"}, {"kind": "narration"}, {"kind": "python", "source": "pass"}],
    [{"kind": "action"}, {"kind": "narration"}, {"kind": "focus", "target": "__dict__"}],
    [{"kind": "action"}, {"kind": "narration"}, {"kind": "pause", "seconds": float("nan")}],
    [{"kind": "action"}, {"kind": "narration"}, {"kind": "pause", "seconds": True}],
    [{"kind": "action"}, {"kind": "narration"}, {"kind": "caption", "text": "Текст", "speech_text": "", "seconds": 1}],
    [{"kind": []}, {"kind": "narration"}],
])
def test_rejects_unexecutable_or_ambiguous_commands(commands):
    document, edit, _ = edited()
    edit["commands"] = commands
    with pytest.raises(ValueError):
        validate_script(document)


@pytest.mark.parametrize("timing", [{"wait_timeout": 2}, {"pointer_move": 0}, {"drag": -1}, {"feedback": 31}])
def test_only_bounded_presentation_timing_is_editable(timing):
    document, edit, _ = edited()
    edit["timing"] = timing
    with pytest.raises(ValueError):
        validate_script(document)


def test_stale_source_remains_reviewable_but_cannot_run_or_overwrite(tmp_path):
    document, edit, card = edited()
    edit["source_hash"] = "0" * 64
    edit["agent_notes"] = "Сохранить заметку при изменении исходника"
    store = ScriptStore(tmp_path)
    store.path_for(document["scenario_id"]).write_text(json.dumps(document), encoding="utf-8")
    assert store.load(document["scenario_id"])["scenes"][card.key]["agent_notes"] == edit["agent_notes"]
    with pytest.raises(ValueError, match="Исходная сцена"):
        store.save(document)
    with pytest.raises(ValueError, match="Исходная сцена"):
        demo_plan((document["scenario_id"],), {}, script_documents={document["scenario_id"]: document})


def test_invalid_import_does_not_replace_saved_document(tmp_path):
    document, _, _ = edited()
    store = ScriptStore(tmp_path)
    path = store.save(document)
    before = path.read_bytes()
    changed = deepcopy(document)
    changed["scenes"]["unknown"] = {}
    with pytest.raises(ValueError):
        store.save(changed)
    assert path.read_bytes() == before
    with pytest.raises(ValueError):
        store.path_for("../../outside")


def test_narration_inventory_replaces_speech_and_includes_captions_never_notes():
    document, edit, card = edited()
    edit["speech_text"] = "Новая голосовая реплика редактора."
    edit["visual_text"] = "Только экранная надпись"
    edit["agent_notes"] = "Личная заметка для агента"
    edit["commands"].append({"kind": "caption", "text": "Отдельная надпись", "speech_text": "Дополнительная речь", "seconds": 1})
    texts = source_texts((document["scenario_id"],), include_launch_notice=False,
                         script_documents={document["scenario_id"]: document})
    assert text_key(edit["speech_text"]) in texts
    assert text_key("Дополнительная речь") in texts
    assert text_key(card.speech_text) not in texts
    assert text_key(edit["agent_notes"]) not in texts
    assert text_key(edit["visual_text"]) not in texts


def test_unedited_script_does_not_change_audio_inventory():
    for definition in DEMONSTRATIONS:
        # Saving the actual shipped baseline must preserve its audio inventory.
        # A full Python-card snapshot deliberately overrides the bundled score.
        document = builtin_script(definition.scenario_id) or empty_script(definition.scenario_id)
        base = source_texts((definition.scenario_id,), include_launch_notice=False)
        changed = source_texts((definition.scenario_id,), include_launch_notice=False,
                               script_documents={definition.scenario_id: document})
        assert changed == base, definition.scenario_id
        document["scenes"] = {card.key: default_scene(card) for card in scene_cards(definition.scenario_id)}
        # Materializing unchanged cards also preserves the ordinary voice keys;
        # an explicit author snapshot intentionally suppresses optional humor.
        assert source_texts((definition.scenario_id,), include_launch_notice=False,
                            script_documents={definition.scenario_id: document}, jokes_enabled=False) == source_texts(
                                (definition.scenario_id,), include_launch_notice=False, jokes_enabled=False)


def test_foreign_scenario_and_nested_playback_commands_are_rejected():
    document, _, _ = edited()
    with pytest.raises(ValueError, match="другой демонстрации"):
        validated_parameter(json.dumps(document), "demo.context-feedback")
    document, edit, _ = edited("demo.cv-practice-edges", 2)
    edit["minimum_seconds"] = 2
    with pytest.raises(ValueError, match="вложенной репликой"):
        validate_script(document)


def test_removed_scene_notes_remain_exportable_without_becoming_executable(tmp_path):
    document, edit, card = edited()
    document["scenes"] = {"removed-scene": edit}
    edit["agent_notes"] = "Заметка из удалённой сцены"
    store = ScriptStore(tmp_path)
    store.path_for(document["scenario_id"]).write_text(json.dumps(document), encoding="utf-8")
    loaded = store.load(document["scenario_id"])
    assert "Заметка из удалённой сцены" in export_agent_brief(loaded)
    with pytest.raises(ValueError, match="неизвестные или удалённые"):
        validate_script(loaded)


def test_archived_result_remains_reviewable_after_owner_removes_result_phase(tmp_path, monkeypatch):
    from dataclasses import replace
    import application_test_lab.demo_authoring as owner
    document, edit, card = edited("demo.canvas-project")
    edit["agent_notes"] = "Проверить результат"
    old_cards = scene_cards(document["scenario_id"])
    monkeypatch.setattr(owner, "scene_cards", lambda _: tuple(
        replace(item, result_text="", result_speech="") if item.key == card.key else item for item in old_cards))
    store = ScriptStore(tmp_path)
    store.path_for(document["scenario_id"]).write_text(json.dumps(document), encoding="utf-8")
    brief = export_agent_brief(store.load(document["scenario_id"]))
    assert edit["result_text"] in brief
    assert edit["agent_notes"] in brief
    with pytest.raises(ValueError, match="Исходная сцена"):
        validate_script(document)


def test_size_limit_checks_the_saved_encoding_before_replacing_file(tmp_path):
    document = empty_script("demo.program-overview")
    for card in scene_cards(document["scenario_id"])[:16]:
        edit = default_scene(card)
        edit.update(title="A", visual_text="B", speech_text="C")
        document["scenes"][card.key] = edit
    remaining = 255_950 - len(json.dumps(document, ensure_ascii=True).encode())
    for edit in document["scenes"].values():
        count = min(16_000, remaining)
        edit["agent_notes"] = "x" * count
        remaining -= count
    assert remaining == 0
    store = ScriptStore(tmp_path)
    with pytest.raises(ValueError, match="256"):
        store.save(document)
    assert not store.path_for(document["scenario_id"]).exists()
    next(iter(document["scenes"].values()))["agent_notes"] = ""
    store.save(document)
    assert store.load(document["scenario_id"]) == document


def test_authored_holds_extend_plan_budget_without_changing_operation_timeouts():
    from application_test_lab.demo_authoring import presentation_allowance
    document, edit, _ = edited()
    parameters = {"demo_script": json.dumps(document), "narration_enabled": False}
    assert presentation_allowance(document["scenario_id"], parameters, 100) == 0
    edit["minimum_seconds"] = 12
    edit["commands"].append({"kind": "pause", "seconds": 18})
    parameters["demo_script"] = json.dumps(document)
    assert presentation_allowance(document["scenario_id"], parameters, 100) == 30
    from ui_common.demo_timing import DemoTiming
    edit["timing"] = {"drag": 2 * DemoTiming().drag}
    parameters["demo_script"] = json.dumps(document)
    assert presentation_allowance(document["scenario_id"], parameters, 100) == pytest.approx(130)
