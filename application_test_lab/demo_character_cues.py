"""Curated semantic beats in current demo scripts; no random gesture routing."""

# (scene, source boundary, action). A result beat means the original scene
# action finished; only scenes that already check a result use success gestures.
SCENE_CUES = {
    "demo.program-overview": (("workspace", "before", "explain"), ("lighting_compare", "after", "compare"), ("conclusion", "before", "bow")),
    "demo.setup-models-accounts": (("model_roles", "before", "think"), ("api_budget", "before", "wait"), ("readiness", "after", "nod")),
    "demo.context-feedback": (("proposal", "before", "explain"), ("return", "after", "bow")),
    "demo.agent-skills": (("roles", "before", "compare"), ("runtime_probe", "wait", "wait")),
    "demo.documentation-surfaces": (("history", "before", "think"), ("processing-graph", "after", "explain")),
    "demo.canvas-project": (("GT-021", "after", "nod"), ("GT-026", "before", "think")),
    "demo.canvas-multiselect": (("toggle", "after", "nod"), ("single", "before", "explain")),
    "demo.canvas-profile-screph": (("screph.select", "after", "nod"),),
    "demo.canvas-profile-click_create": (("click_create.select", "after", "peace"),),
    "demo.guided-tour": (("GT-032", "before", "explain"), ("GT-042", "after", "compare"), ("GT-060", "wait", "coffee")),
    "demo.video-import": (("GT-401", "wait", "wait"), ("GT-402", "after", "nod")),
    "demo.screen-capture": (("GT-303", "wait", "wait"), ("GT-304", "after", "nod")),
    "demo.screen-capture-codex": (("GT-403", "wait", "wait"), ("GT-404", "after", "thumbs_up")),
    "demo.canvas-comparison": (("compare", "after", "compare"), ("restore", "after", "nod")),
    "demo.processing-panel": (("GT-902", "before", "explain"), ("GT-905", "wait", "think")),
    "demo.cv-lighting": (("lighting_compare", "after", "compare"), ("lighting_auto", "wait", "think")),
    "demo.applied-capture": (("capture.record", "wait", "wait"), ("capture.result", "after", "thumbs_up")),
    "demo.sequence-scene-boundaries": (("scene_compare", "after", "compare"), ("scene_experiment", "before", "think")),
    "demo.applied-coins": (("coins.adjust", "before", "think"), ("coins.result", "after", "success")),
    "demo.applied-color": (("color.stages", "before", "explain"), ("color.result", "after", "thumbs_up")),
    "demo.applied-document": (("document.ocr", "wait", "search"), ("document.result", "after", "nod")),
    "demo.applied-learning": (("applied-learning.candidate", "wait", "coffee"), ("applied-learning.runtime", "after", "nod")),
    "demo.applied-code": (("applied-code.runtime", "wait", "think"), ("applied-code.csv", "after", "thumbs_up")),
    "demo.applied-workspace": (("workspace.logging", "before", "explain"), ("workspace.voice", "before", "listen")),
    "demo.cv-methods": (("GT-203", "after", "compare"), ("GT-207", "after", "nod")),
    "demo.cv-practice-edges": (("practice", "before", "explain"), ("practice.complete", "after", "compare")),
    "demo.cv-practice-color": (("practice", "before", "explain"), ("practice.complete", "after", "compare")),
    "demo.cv-practice-threshold": (("practice", "before", "explain"), ("practice.complete", "after", "compare")),
    "demo.cv-pipeline": (("GT-503", "before", "explain"), ("GT-505", "after", "nod")),
    "demo.datasets": (("GT-104", "before", "think"), ("GT-108", "after", "thumbs_up")),
    "demo.cv-code-method": (("code.contract", "before", "explain"), ("code.run", "wait", "coffee")),
    "demo.cv-ai-method": (("ai.configure", "before", "think"), ("ai.run", "wait", "nervous")),
    "demo.project-code": (("GT-603", "wait", "nervous_smoke"), ("GT-605", "after", "thumbs_up")),
    "agent.annotation-demo.external": (("review", "before", "search"), ("saved", "after", "thumbs_up")),
    "demo.explorer-agent": (("replay", "wait", "coffee"), ("runtime", "before", "think"), ("result", "after", "thumbs_up")),
}


def scene_cue(scenario_id, scene, phase):
    return next((action for key, boundary, action in SCENE_CUES.get(scenario_id, ())
                 if key == scene and boundary == phase), None)


def queue_scene_cue(execution, scene, phase):
    companion = getattr(execution, "demonstration_character", None)
    if companion is None:
        return
    if companion.director.score.has_scene(scene):
        return
    action = scene_cue(execution.scenario_id, scene, phase)
    if action is None:
        return
    # An explicitly authored character score owns that scene. Default accents
    # never replace a developer's recorded performance.
    from .demo_authoring import scene_edit
    edit = scene_edit(execution, scene)
    if edit is not None and any(gesture["kind"] in {"character", "character_action", "zoom"}
                                for gesture in edit.get("gestures", ())):
        return
    companion.scene_actions.queue(scene, phase, action)
