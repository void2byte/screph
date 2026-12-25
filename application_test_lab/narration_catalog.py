"""Exact finite lines of the executors for checking the finished voice-over."""
from .demonstrations import DEMONSTRATIONS
from .demonstration_speech import description_speech, step_speech, result_speech, russian_speech_text
from .guided_tour.scenario import load, select
from .narration import normalized_text, text_key
from .journeys.agent_annotation_texts import DESCRIPTIONS, CLASS_TEXTS
from .feedback_demo.content import DESCRIPTIONS as FEEDBACK_DESCRIPTIONS
from .launch_notice_content import LAUNCH_NOTICE_SPEECH
from .live_setup_content import LIVE_SETUP_SCENES

AGENT_DESCRIPTIONS = (*DESCRIPTIONS.values(), *((text,) for text in CLASS_TEXTS))
ACTION_DESCRIPTIONS = (
    ("В пакет входят изображения, разметка и результаты обработки. Дождёмся сохранения.",),
    ("Screph записывает структуру проекта и связанные файлы. После завершения откроем копию и проверим её содержимое.",),
)


def source_texts(scenario_ids=None, *, include_launch_notice=True, script_documents=None, jokes_enabled=None):
    from .demo_authoring import builtin_script
    selected = None if scenario_ids is None else tuple(scenario_ids)
    if script_documents is not None and not isinstance(script_documents, dict):
        raise ValueError("Unknown edited narration scenarios")
    documents = dict(script_documents or {})
    for identity in (d.scenario_id for d in DEMONSTRATIONS) if selected is None else selected:
        if identity not in documents:
            document = builtin_script(identity)
            if document is not None:
                documents[identity] = document
    sources = _standard_source_texts(selected, include_launch_notice=include_launch_notice,
                                    script_documents=documents)
    if jokes_enabled is False:
        return sources
    # This opt-in authored film has exact speech membership and no humor cards.
    import os
    humor_selected = selected
    if selected is not None and os.environ.get("SCREPH_SHOTCUT_MCP_FILM") == "1":
        from .shotcut_mcp_film import SCENARIO_ID as SHOTCUT_MCP_ID
        humor_selected = tuple(identity for identity in selected if identity != SHOTCUT_MCP_ID)
    from .demo_humor import with_humor
    return with_humor(sources, humor_selected, enabled=jokes_enabled, documents=documents)


def _standard_source_texts(scenario_ids=None, *, include_launch_notice=True, script_documents=None):
    """Exact selected speech, or the complete inventory for authoring tools."""
    selected = None if scenario_ids is None else frozenset(scenario_ids)
    known = {demo.scenario_id for demo in DEMONSTRATIONS}
    import os
    ros_scenes = ()
    plugin_scenes = ()
    shotcut_mcp_scenes = ()
    if os.environ.get("SCREPH_SHOTCUT_MCP_FILM") == "1":
        from .shotcut_mcp_film import SCENARIO_ID as SHOTCUT_MCP_ID, story as shotcut_mcp_story
        known.add(SHOTCUT_MCP_ID)
        if selected is None or SHOTCUT_MCP_ID in selected:
            shotcut_mcp_scenes = tuple(shotcut_mcp_story()[0]["scenes"])
    from .canvas_map_demo import agent_project_film
    agent_project = agent_project_film()
    if agent_project is not None:
        known.add(agent_project.FILM_ID)
    if os.environ.get("SCREPH_PLUGIN_FILM_EXPERIMENTS") == "1":
        from .plugin_authoring_film import FILM_ID
        from .plugin_authoring_film.story import beats as plugin_film_beats
        known.add(FILM_ID)
        if selected is None or FILM_ID in selected:
            plugin_scenes = tuple(plugin_film_beats().values())
    if os.environ.get("SCREPH_ROS_FILM_EXPERIMENTS") == "1":
        from .ros_film import SCENARIO_ID
        from .ros_film.story import screenplay, speech_entries
        known.add(SCENARIO_ID)
        if selected is None or SCENARIO_ID in selected:
            ros_scenes = tuple(dict(speech=row["text"]) for row in speech_entries(screenplay()[0]))
    if selected is not None and selected - known:
        raise ValueError("Unknown narration scenarios: " + ", ".join(sorted(selected - known)))
    if script_documents:
        return _edited_source_texts(selected, script_documents, include_launch_notice)

    def wants(*ids):
        return selected is None or bool(selected.intersection(ids))

    result = {}

    def add(text):
        text = russian_speech_text(normalized_text(text))
        if text:
            result.setdefault(text_key(text), text)

    if include_launch_notice:
        for spoken in LAUNCH_NOTICE_SPEECH:
            add(spoken)

    if agent_project is not None and wants(agent_project.FILM_ID):
        for spoken in agent_project.speech():
            add(spoken)
    for scene in (*ros_scenes, *plugin_scenes, *shotcut_mcp_scenes):
        add(scene["speech"])

    for demo in DEMONSTRATIONS:
        if wants(demo.scenario_id):
            add(demo.speech_text or description_speech(demo.description))
    from .journeys.explorer_demo_content import SCENES as EXPLORER_SCENES
    if wants("demo.explorer-agent"):
        for _title, _visible, spoken in EXPLORER_SCENES.values():
            add(spoken)
    from .program_overview.content import SCENES as OVERVIEW_SCENES
    from .setup_tour.content import SCENES as SETUP_SCENES
    from .documentation_tour.content import SCENES as DOCUMENTATION_SCENES
    from .agent_skills_demo.content import SCENES as SKILLS_SCENES
    from .mcp_practice_demo.content import SCENARIO_ID as MCP_PRACTICE_ID, SCENES as MCP_PRACTICE_SCENES
    from .lighting_demo.content import SCENARIO_ID as LIGHTING_ID, SCENES as LIGHTING_SCENES
    from .cv_graph_demo.content import SCENARIO_ID as GRAPH_ID, SCENES as GRAPH_SCENES
    from .canvas_map_demo.content import SCENARIO_ID as MAP_ID, SCENES as MAP_SCENES
    from .applied_cv_demo.content import DEMONSTRATIONS as APPLIED_CV_DEMONSTRATIONS
    from .applied_learning_demo.content import SCENES as APPLIED_LEARNING_SCENES
    from .applied_code_demo.content import SCENES as APPLIED_CODE_SCENES
    from .applied_capture_demo.content import SCENES as APPLIED_CAPTURE_SCENES
    from .sequence_scene_demo.content import SCENARIO_ID as SCENE_ID, SCENES as SCENE_BOUNDARIES
    from .applied_workspace_demo.content import SCENES as APPLIED_WORKSPACE_SCENES
    for scenario_id, scenes in (
        ("demo.program-overview", OVERVIEW_SCENES),
        ("demo.setup-models-accounts", SETUP_SCENES),
        ("demo.documentation-surfaces", DOCUMENTATION_SCENES),
        ("demo.agent-skills", SKILLS_SCENES),
        (MCP_PRACTICE_ID, MCP_PRACTICE_SCENES),
        (LIGHTING_ID, LIGHTING_SCENES),
        (GRAPH_ID, GRAPH_SCENES),
        (MAP_ID, MAP_SCENES),
        *((item.scenario_id, item.scenes) for item in APPLIED_CV_DEMONSTRATIONS),
        ("demo.applied-learning", APPLIED_LEARNING_SCENES),
        ("demo.applied-code", APPLIED_CODE_SCENES),
        ("demo.applied-capture", APPLIED_CAPTURE_SCENES),
        (SCENE_ID, SCENE_BOUNDARIES),
        ("demo.applied-workspace", APPLIED_WORKSPACE_SCENES),
    ):
        if wants(scenario_id):
            for scene in scenes:
                add(description_speech(scene.speech_text))
    if wants("demo.setup-models-accounts"):
        for scene in LIVE_SETUP_SCENES:
            add(description_speech(scene.narration))
    for demo in DEMONSTRATIONS:
        if not demo.chapter or not wants(demo.scenario_id):
            continue
        story = load(chapter=demo.chapter)
        # Include explicit unavailable explanations in the complete route too.
        steps, visible = select(story, "full" if demo.chapter == "all" else "chapter",
                                demo.chapter, "complete")
        for step in steps:
            if step["id"] in visible:
                add(step_speech(step))
                add(result_speech(step))
        # Every chapter can have its own short narration, not only the base tour.
        steps, visible = select(story, "website", demo.chapter, "connected")
        for step in steps:
            if step["id"] in visible:
                add(step_speech(step, website=True))
                add(result_speech(step))
    if wants("agent.annotation-demo.external"):
        for parts in AGENT_DESCRIPTIONS:
            add(description_speech(parts[-1]))
    if wants("demo.guided-tour", "demo.canvas-project"):
        for parts in ACTION_DESCRIPTIONS:
            add(parts[0])
    from .journeys.canvas_comparison_content import DESCRIPTIONS as COMPARISON_DESCRIPTIONS
    from .journeys.canvas_multiselect_content import DESCRIPTIONS as MULTISELECT_DESCRIPTIONS
    for scenario_id, descriptions in (
        ("demo.canvas-comparison", COMPARISON_DESCRIPTIONS),
        ("demo.canvas-multiselect", MULTISELECT_DESCRIPTIONS),
    ):
        if wants(scenario_id):
            for _key, _title, description in descriptions:
                add(description_speech(description))
    from .journeys.canvas_tool_tours_content import SCENES as TOOL_TOUR_SCENES, scenario_id as tool_tour_id
    for tour, scenes in TOOL_TOUR_SCENES.items():
        if wants(tool_tour_id(tour)):
            for _key, _title, _visible, spoken in scenes:
                add(spoken)
    if wants("demo.context-feedback"):
        for _key, _title, description in FEEDBACK_DESCRIPTIONS:
            add(description_speech(description))
    from .journeys.custom_code_demo import CODE_DESCRIPTIONS
    from .journeys.custom_ai_demo import AI_DESCRIPTIONS
    for scenario_id, descriptions in (
        ("demo.cv-code-method", CODE_DESCRIPTIONS),
        ("demo.cv-ai-method", AI_DESCRIPTIONS),
    ):
        if wants(scenario_id):
            for _key, _title, description in descriptions:
                add(description_speech(description))
    from screen_selector.cv.practice.catalog import EXERCISES
    from screen_selector.cv.practice.demonstration import narration_texts
    for exercise in EXERCISES:
        scenario_id = {"Edges": "demo.cv-practice-edges", "Color": "demo.cv-practice-color",
                       "AdaptiveThreshold": "demo.cv-practice-threshold"}.get(exercise.method_id)
        if scenario_id is None or not wants(scenario_id):
            continue
        texts = narration_texts(exercise)
        add(texts["introduction"])
        add(texts["complete"])
        steps = [("mode", None), ("method", None), ("defaults", None),
                 ("calculate", "first"), ("calculate", "repeat")]
        steps.extend(("parameter", pair) for pair in (*exercise.initial_params, *exercise.changed_params))
        for step in steps:
            add(texts["step"](step))
    return result


def _edited_source_texts(selected, documents, include_launch_notice):
    """Replace authored speech per route; retain shared and variant utterances."""
    from .demo_authoring import default_scene, validate_script
    from .demo_script_catalog import scene_cards
    from .canvas_map_demo import agent_project_film
    known = {demo.scenario_id for demo in DEMONSTRATIONS}
    agent_project = agent_project_film()
    if agent_project is not None:
        known.add(agent_project.FILM_ID)
    if not isinstance(documents, dict) or set(documents) - known:
        raise ValueError("Unknown edited narration scenarios")
    result = {}
    for identity in sorted(known if selected is None else selected):
        original = _standard_source_texts((identity,), include_launch_notice=False)
        document = documents.get(identity)
        if document is None:
            result.update(original)
            continue
        document = validate_script(document)
        if document["scenario_id"] != identity:
            raise ValueError("Narration edits belong to another scenario")
        cards = scene_cards(identity)
        managed_keys = {text_key(text) for card in cards for text in (card.speech_text, card.result_speech) if text}
        result.update({key: text for key, text in original.items() if key not in managed_keys})
        for card in cards:
            effective = document["scenes"].get(card.key, default_scene(card))
            spoken = [effective["speech_text"], effective["result_speech"]]
            spoken.extend(command["speech_text"] for command in effective["commands"]
                          if command["kind"] == "caption")
            for text in spoken:
                text = russian_speech_text(normalized_text(text))
                if text:
                    result[text_key(text)] = text
    if include_launch_notice:
        for text in LAUNCH_NOTICE_SPEECH:
            text = russian_speech_text(text)
            result[text_key(text)] = text
    return result
