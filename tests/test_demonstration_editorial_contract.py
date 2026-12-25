"""Narration-time focus remains read-only, finite and honest about visibility."""
from types import SimpleNamespace

import pytest

from application_test_lab.program_overview import focus


class Target:
    def __init__(self, name, visible=True):
        self.name, self.visible = name, visible

    def objectName(self):
        return self.name

    def isVisible(self):
        return self.visible


def drain(iterator):
    yielded = []
    while True:
        try:
            yielded.append(next(iterator))
        except StopIteration as result:
            return yielded, result.value


def test_empty_focus_does_not_access_product_controls():
    assert drain(focus.show_focus(SimpleNamespace(), ())) == ([], [])


def test_focus_order_and_visibility_evidence(monkeypatch):
    targets = {key: Target(key) for key in ("processing_scope", "explicit_run")}
    monkeypatch.setattr(focus, "resolve_target", lambda selector, key: targets[key])
    def point(target):
        yield target.name
    ex = SimpleNamespace(selector=object(), navigation=SimpleNamespace(_point=point))
    yielded, evidence = drain(focus.show_focus(ex, tuple(targets)))
    assert yielded == list(targets)
    assert evidence == [{"target": key, "object_name": key} for key in targets]


@pytest.mark.parametrize("key", ["processing_scope", "explicit_run", "voice_annotation", "voice_task", "structure_tabs"])
def test_finite_bindings_resolve_the_product_control(key):
    target = Target(key)
    selector = SimpleNamespace(
        cv_panel_widget=SimpleNamespace(apply_to_full_image_chk=target, apply_now_btn=target),
        tools_panel=SimpleNamespace(voice_annotate_btn=target, agent_voice_task_btn=target),
        info_panel_widget=SimpleNamespace(element_tree_tabs=SimpleNamespace(tabBar=lambda: target)),
    )
    assert focus.resolve_target(selector, key) is target


def test_unknown_target_is_rejected_before_accessing_selector():
    with pytest.raises(ValueError, match="Unknown overview focus target"):
        focus.resolve_target(SimpleNamespace(), "__dict__")


@pytest.mark.parametrize("target, message", [(None, "unavailable"), (Target("hidden", False), "hidden")])
def test_missing_or_hidden_control_is_not_successful_focus(monkeypatch, target, message):
    monkeypatch.setattr(focus, "resolve_target", lambda selector, key: target)
    def point(widget):
        yield "navigation"
    ex = SimpleNamespace(selector=object(), navigation=SimpleNamespace(_point=point))
    with pytest.raises(RuntimeError, match=message):
        drain(focus.show_focus(ex, ("explicit_run",)))


def test_navigation_failure_propagates(monkeypatch):
    monkeypatch.setattr(focus, "resolve_target", lambda selector, key: Target(key))
    def point(target):
        raise RuntimeError("not in visible viewport")
        yield  # Keep the same generator boundary as the real navigation.
    ex = SimpleNamespace(selector=object(), navigation=SimpleNamespace(_point=point))
    with pytest.raises(RuntimeError, match="not in visible viewport"):
        drain(focus.show_focus(ex, ("explicit_run",)))


def test_overview_declares_only_supported_focus_targets():
    pytest.importorskip("PySide6")
    from application_test_lab.program_overview.content import SCENES
    from application_test_lab.setup_tour.content import SCENES as SETUP_SCENES
    assert len({scene.surface for scene in SCENES}) == len(SCENES)
    assert all(set(scene.focus) <= focus.FOCUS_KEYS for scene in (*SCENES, *SETUP_SCENES))
    assert all(not scene.focus for scene in SETUP_SCENES)


def test_practice_text_inventory_covers_every_scripted_step():
    pytest.importorskip("PySide6")
    from screen_selector.cv.practice.catalog import EXERCISES
    from screen_selector.cv.practice.demonstration import narration_texts
    for exercise in EXERCISES:
        texts = narration_texts(exercise)
        assert texts["introduction"] and texts["complete"]
        for action in ("mode", "method", "defaults"):
            assert texts["step"]((action, None))
        for phase in ("first", "repeat"):
            assert texts["step"](("calculate", phase))
        for pair in (*exercise.initial_params, *exercise.changed_params):
            rendered = texts["step"](("parameter", pair))
            assert rendered and "{value}" not in rendered
            assert pair[0] not in rendered
