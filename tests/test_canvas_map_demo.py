"""The project map lesson: one route for the check and the demonstration, texts, material."""
import re
import sys
from types import SimpleNamespace

import pytest

from application_test_lab.canvas_map_demo import content
from application_test_lab.canvas_map_demo.flowers import IMAGES, LESSON, MISSED, SPECIES


def test_functional_route_has_no_presentation_parameters_or_holds(qapp, tmp_path):
    from application_test_lab.canvas_map_demo.workflow import FUNCTIONAL_ID, MapLessonExecution, functional_route
    from application_test_lab.catalog import scenario_catalog
    from application_test_lab.registry import create_execution
    definition = next(item for item in scenario_catalog() if item.scenario_id == FUNCTIONAL_ID)
    assert {item.name for item in definition.parameters} == {"screenshots"}
    assert not definition.default_selected
    execution = create_execution(FUNCTIONAL_ID, SimpleNamespace(workspace_root=tmp_path),
                                 parameters={"screenshots": True})
    assert isinstance(execution, MapLessonExecution)
    assert execution.journey is functional_route
    execution.deleteLater()


def test_demonstration_shows_every_functional_step_with_narration():
    from application_test_lab.canvas_map_demo.content import SCENARIO_ID, SCENES
    from application_test_lab.canvas_map_demo.route import FlowerNavigation
    from application_test_lab.demo_script_catalog import scene_cards
    from application_test_lab.demonstrations import DEMONSTRATIONS
    from application_test_lab.narration import text_key
    from application_test_lab.narration_catalog import source_texts
    assert tuple(scene.surface for scene in SCENES) == FlowerNavigation.STEPS
    assert all(callable(getattr(FlowerNavigation, "scene_" + step)) for step in FlowerNavigation.STEPS)
    assert sum(item.scenario_id == SCENARIO_ID for item in DEMONSTRATIONS) == 1
    cards = scene_cards(SCENARIO_ID)
    assert tuple(card.key for card in cards[1:]) == FlowerNavigation.STEPS
    texts = source_texts((SCENARIO_ID,), include_launch_notice=False)
    assert all(card.speech_text and text_key(card.speech_text) in texts for card in cards)


def test_demonstration_execution_reuses_the_functional_navigation(qapp, tmp_path):
    from application_test_lab.canvas_map_demo.content import SCENARIO_ID
    from application_test_lab.canvas_map_demo.execution import MapDemoExecution
    from application_test_lab.catalog import scenario_catalog
    from application_test_lab.registry import create_execution
    definition = next(item for item in scenario_catalog() if item.scenario_id == SCENARIO_ID)
    execution = create_execution(SCENARIO_ID, SimpleNamespace(workspace_root=tmp_path),
                                 parameters={item.name: item.default for item in definition.parameters})
    assert isinstance(execution, MapDemoExecution)
    execution.deleteLater()


def test_lesson_material_is_bundled_and_the_missed_photograph_stays_on_the_map():
    from utils.app_paths import get_resource_file
    root = get_resource_file(*IMAGES)
    names = [f"{item.key}-{shot.number:03d}.jpg" for item in SPECIES for shot in item.shots]
    assert len(names) == len(set(names)) == 40
    assert all((root / name).is_file() for name in names)
    for item in SPECIES:
        for shot in item.shots:
            left, top, right, bottom = shot.bounds(1000, 1000)
            assert 0 <= left < right <= 1000 and 0 <= top < bottom <= 1000
    lesson = next(item for item in SPECIES if item.key == LESSON)
    # The map keeps a frame without markup only within two steps of the open one.
    assert [shot.number for shot in lesson.shots].index(MISSED) == 2


def test_the_catalogue_works_without_the_modules_of_the_agent_project_film(monkeypatch, tmp_path):
    from application_test_lab import canvas_map_demo
    from application_test_lab.catalog import scenario_catalog
    from application_test_lab.demo_script_catalog import scene_cards
    from application_test_lab.narration_catalog import source_texts
    from application_test_lab.registry import create_execution
    monkeypatch.setenv("SCREPH_AGENT_PROJECT_FILM", "1")
    monkeypatch.delattr(canvas_map_demo, "bot_film", raising=False)
    monkeypatch.setitem(sys.modules, "application_test_lab.canvas_map_demo.bot_film", None)
    assert not [item for item in scenario_catalog() if "agent-project" in item.scenario_id]
    assert source_texts()
    for identity in ("experimental.agent-project-workflow", "experimental.agent-project-film"):
        with pytest.raises(ValueError):
            create_execution(identity, SimpleNamespace(workspace_root=tmp_path))
    with pytest.raises(ValueError):
        scene_cards("experimental.agent-project-film")


@pytest.mark.parametrize("locale", ("en-US", "zh-CN"))
def test_the_lesson_has_every_text_in_the_narration_languages(locale):
    from application_test_lab.narration_catalog import source_texts
    from application_test_lab.narration_locales import localized_catalogue
    speech = localized_catalogue(source_texts((content.SCENARIO_ID,), include_launch_notice=False,
                                              jokes_enabled=False), locale)
    assert speech["total"] == len(content.SCENES) + 1 and not speech["unavailable"]
    assert not [text for text in (*content.CARDS[locale], *speech["texts"].values())
                if re.search("[а-яё]", text, re.IGNORECASE)]


@pytest.mark.parametrize("language", ("en_US", "zh_CN"))
def test_lesson_labels_are_in_the_interface_catalogues(language):
    from PySide6.QtCore import QTranslator

    from application_test_lab.canvas_map_demo.flowers import SPECIES
    catalogue = QTranslator()
    assert catalogue.load(f"i18n/{language}_auto.qm")
    labels = [content.TITLE, content.INTRO, "образец"]
    labels += [text for scene in content.SCENES for text in (scene.title, scene.narration)]
    labels += [text for item in SPECIES for text in (item.folder, item.flower)]
    assert not [text for text in labels if not catalogue.translate("ApplicationTestLabCatalog", text)]
