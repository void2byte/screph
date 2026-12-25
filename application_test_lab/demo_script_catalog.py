"""Finite catalog of editable scenes from the active demonstration sources."""
from dataclasses import asdict, dataclass
from functools import lru_cache
from hashlib import sha256
import json
from .demonstration_speech import russian_speech_text


@dataclass(frozen=True)
class SceneCard:
    key: str
    title: str
    visual_text: str
    speech_text: str
    action: str
    source: str
    result_text: str = ""
    result_speech: str = ""
    commands_supported: bool = True
    narration_after_action: bool = False

    def __post_init__(self):
        object.__setattr__(self, "speech_text", russian_speech_text(self.speech_text))
        object.__setattr__(self, "result_speech", russian_speech_text(self.result_speech))

    @property
    def source_hash(self):
        return sha256(json.dumps(asdict(self), ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def scene_cards(scenario_id: str) -> tuple[SceneCard, ...]:
    if scenario_id in {"experimental.intro-film-parts", "experimental.intro-film-agent-code",
                       "experimental.intro-film-agent-replay"}:
        import os
        if os.environ.get("SCREPH_INTRO_FILM_EXPERIMENTS") != "1":
            raise ValueError(f"Неизвестная демонстрация: {scenario_id}")
        from .intro_film.story import beats
        from .intro_film.content import PARTS_SCENES, CODE_SCENES, LEARNING_SCENES
        source = "application_test_lab/intro_film/content.py"
        scenes = {"experimental.intro-film-parts": PARTS_SCENES,
                  "experimental.intro-film-agent-code": CODE_SCENES,
                  "experimental.intro-film-agent-replay": LEARNING_SCENES}[scenario_id]
        cards = [SceneCard(row.surface, row.title, row.narration, row.speech_text,
                           row.surface, source) for row in scenes]
        cards.extend(SceneCard(row.surface, row.title, row.narration, row.speech_text,
                               row.surface, "experiments/intro_film/screenplay.json")
                     for row in beats(scenario_id))
        return tuple(cards)
    if scenario_id == "experimental.agent-project-film":
        from .canvas_map_demo import agent_project_film
        film = agent_project_film()
        if film is None:
            raise ValueError(f"Неизвестная демонстрация: {scenario_id}")
        return film.scene_cards()
    if scenario_id == "experimental.ros-quick-demo":
        import os
        if os.environ.get("SCREPH_ROS_FILM_EXPERIMENTS") != "1":
            raise ValueError(f"Неизвестная демонстрация: {scenario_id}")
        from .ros_quick.speech import document
        return tuple(SceneCard(key, texts[0], texts[0], " ".join(texts), key,
                               "experiments/ros_quick/speech.json")
                     for key, texts in document()["scenes"].items())
    if scenario_id == "experimental.ros-film":
        import os
        if os.environ.get("SCREPH_ROS_FILM_EXPERIMENTS") != "1":
            raise ValueError(f"Неизвестная демонстрация: {scenario_id}")
        from .ros_film.story import screenplay
        return tuple(SceneCard("ros-film-" + row["id"], row["title"], row["screenText"],
                               row["speech"], row["callback"], "experiments/ros_film/screenplay.json",
                               narration_after_action=bool(row.get("narrationAfterAction")))
                     for row in screenplay()[0]["scenes"])
    return _standard_scene_cards(scenario_id)


@lru_cache(maxsize=64)
def _standard_scene_cards(scenario_id: str) -> tuple[SceneCard, ...]:
    from .demonstrations import DEMONSTRATIONS
    definition = next((item for item in DEMONSTRATIONS if item.scenario_id == scenario_id), None)
    if definition is None:
        raise ValueError(f"Неизвестная демонстрация: {scenario_id}")
    cards = [SceneCard("introduction", definition.title, definition.description,
                       definition.speech_text or definition.description,
                       "introduction", "application_test_lab/demonstrations.py")]
    if definition.chapter:
        from .guided_tour.scenario import load, select
        from .demonstration_speech import step_speech, result_speech
        story = load(chapter=definition.chapter)
        steps, _visible = select(story, "full" if definition.chapter == "all" else "chapter", definition.chapter)
        source = ("application_test_lab/guided_tour/scenario.ru.json" if definition.chapter == "all" else
                  f"application_test_lab/guided_tour/{definition.chapter}_story.py")
        for step in steps:
            cards.append(SceneCard(step["id"], step["title"], step["narration"], step_speech(step),
                                   "\n".join(step["actions"]), source,
                                   step["success_on_screen"], result_speech(step),
                                   narration_after_action=step.get("narration_phase") == "after_action"))
    else:
        cards.extend(_route_cards(scenario_id))
    if len({card.key for card in cards}) != len(cards):
        raise ValueError(f"Повторный ключ сцены: {scenario_id}")
    return tuple(cards)


def _route_cards(scenario_id):
    from .program_overview.content import SCENES as overview
    from .setup_tour.content import SCENES as setup
    from .documentation_tour.content import SCENES as documentation
    from .agent_skills_demo.content import SCENES as skills
    from .mcp_practice_demo.content import SCENARIO_ID as mcp_practice_id, SCENES as mcp_practice
    from .lighting_demo.content import SCENARIO_ID as lighting_id, SCENES as lighting
    from .cv_graph_demo.content import SCENARIO_ID as graph_id, SCENES as graph
    from .canvas_map_demo.content import SCENARIO_ID as map_id, SCENES as project_map
    from .applied_cv_demo.content import DEMONSTRATIONS as applied_cv
    from .applied_learning_demo.content import SCENES as applied_learning
    from .applied_code_demo.content import SCENES as applied_code
    from .applied_capture_demo.content import SCENES as applied_capture
    from .sequence_scene_demo.content import SCENARIO_ID as scene_id, SCENES as scene_boundaries
    from .applied_workspace_demo.content import SCENES as applied_workspace
    collections = {
        "demo.program-overview": (overview, "program_overview"),
        "demo.setup-models-accounts": (setup, "setup_tour"),
        "demo.documentation-surfaces": (documentation, "documentation_tour"),
        "demo.agent-skills": (skills, "agent_skills_demo"),
        mcp_practice_id: (mcp_practice, "mcp_practice_demo"),
        lighting_id: (lighting, "lighting_demo"),
        graph_id: (graph, "cv_graph_demo"),
        map_id: (project_map, "canvas_map_demo"),
        **{item.scenario_id: (item.scenes, "applied_cv_demo") for item in applied_cv},
        "demo.applied-learning": (applied_learning, "applied_learning_demo"),
        "demo.applied-code": (applied_code, "applied_code_demo"),
        "demo.applied-capture": (applied_capture, "applied_capture_demo"),
        scene_id: (scene_boundaries, "sequence_scene_demo"),
        "demo.applied-workspace": (applied_workspace, "applied_workspace_demo"),
    }
    if scenario_id in collections:
        scenes, module = collections[scenario_id]
        return [SceneCard(scene.surface, scene.title, scene.narration, scene.speech_text,
                          scene.surface, f"application_test_lab/{module}/content.py") for scene in scenes]
    from .journeys.canvas_tool_tours_content import SCENES as tool_tours, tour_of
    if scenario_id.startswith("demo.canvas-profile-"):
        tour = tour_of(scenario_id)
        return [SceneCard(f"{tour}.{key}", title, visible, spoken, key,
                          "application_test_lab/journeys/canvas_tool_tours_content.py")
                for key, title, visible, spoken in tool_tours[tour]]
    from .journeys.canvas_comparison_content import DESCRIPTIONS as comparison
    from .journeys.canvas_multiselect_content import DESCRIPTIONS as multiselect
    from .feedback_demo.content import DESCRIPTIONS as feedback
    from .journeys.custom_code_demo import CODE_DESCRIPTIONS as code
    from .journeys.custom_ai_demo import AI_DESCRIPTIONS as ai
    tuples = {
        "demo.canvas-comparison": (comparison, "journeys/canvas_comparison_content.py"),
        "demo.canvas-multiselect": (multiselect, "journeys/canvas_multiselect_content.py"),
        "demo.context-feedback": (feedback, "feedback_demo/content.py"),
        "demo.cv-code-method": (code, "journeys/custom_code_demo.py"),
        "demo.cv-ai-method": (ai, "journeys/custom_ai_demo.py"),
    }
    if scenario_id in tuples:
        descriptions, path = tuples[scenario_id]
        return [SceneCard(key, title, text, text, key, "application_test_lab/" + path,
                          commands_supported=key != "code.editor") for key, title, text in descriptions]
    if scenario_id == "agent.annotation-demo.external":
        from .journeys.agent_annotation_texts import DESCRIPTIONS
        return [SceneCard(key, title, text, text, key,
                          "application_test_lab/journeys/agent_annotation_texts.py")
                for key, (title, text) in DESCRIPTIONS.items()]
    if scenario_id == "demo.explorer-agent":
        from .journeys.explorer_demo_content import SCENES
        return [SceneCard(key, title, visual, spoken, key,
                          "application_test_lab/journeys/explorer_demo_content.py")
                for key, (title, visual, spoken) in SCENES.items()]
    if scenario_id.startswith("demo.cv-practice-"):
        return _practice_cards(scenario_id)
    raise ValueError(f"Не описаны сцены демонстрации: {scenario_id}")


def _practice_cards(scenario_id):
    from screen_selector.cv.practice.catalog import EXERCISES
    from screen_selector.cv.practice.demonstration import narration_texts
    method = {"demo.cv-practice-edges": "Edges", "demo.cv-practice-color": "Color",
              "demo.cv-practice-threshold": "AdaptiveThreshold"}[scenario_id]
    exercise = next(item for item in EXERCISES if item.method_id == method)
    texts = narration_texts(exercise)
    source = "screen_selector/cv/practice/demonstration.py"
    cards = [SceneCard("practice", "Практическое сравнение", texts["introduction"],
                       texts["introduction"], "practice", source)]
    steps = [("mode", None), ("method", None), ("defaults", None)]
    steps.extend(("parameter", pair) for pair in exercise.initial_params)
    steps.append(("calculate", "first"))
    steps.extend(("parameter", pair) for pair in exercise.changed_params)
    steps.append(("calculate", "repeat"))
    for index, step in enumerate(steps):
        text = texts["step"](step)
        cards.append(SceneCard(f"practice.step.{index}", text.split(".", 1)[0], text, text,
                               str(step), source, commands_supported=False))
    cards.append(SceneCard("practice.complete", "Результат сравнения", texts["complete"],
                           texts["complete"], "complete", source, commands_supported=False))
    return cards
