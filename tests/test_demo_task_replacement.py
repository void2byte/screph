"""The catalog gesture must never answer another dialog or a changed draft."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from application_test_lab.applied_cv_demo import task_replacement
from screen_selector.cv.task_catalog.builtins import build_builtin_task_catalog
from screen_selector.cv.task_catalog.service import TaskCatalogService


def catalog():
    return SimpleNamespace(
        task_box=SimpleNamespace(currentData=lambda: "cv.segment_by_color"),
        recipe_box=SimpleNamespace(
            currentData=lambda: "cv.recipe.segment_by_color.hsv", currentText=lambda: "HSV"
        ),
        parameters_widget=SimpleNamespace(values=lambda: {"h_max": 25}),
        tr=lambda text: text,
    )


@pytest.mark.parametrize("changed", [None, "parent", "title", "text", "buttons", "visible"])
def test_catalog_answer_matches_only_exact_native_replacement(monkeypatch, changed):
    widget = catalog()
    expected = task_replacement.QMessageBox.StandardButton

    class Box:
        StandardButton = expected

        def isVisible(self):
            return changed != "visible"

        def parentWidget(self):
            return object() if changed == "parent" else widget

        def windowTitle(self):
            return "other question" if changed == "title" else "Заменить черновик цепочки?"

        def text(self):
            return ("different recipe" if changed == "text" else
                    "Текущая цепочка обработки будет заменена рецептом «HSV». Продолжить?")

        def standardButtons(self):
            return expected.Yes if changed == "buttons" else expected.Yes | expected.No

    monkeypatch.setattr(task_replacement, "QMessageBox", Box)
    assert task_replacement.is_catalog_confirmation(Box(), widget) is (changed is None)
    assert not task_replacement.is_catalog_confirmation(None, widget)


def test_replacement_scope_captures_draft_parameters_and_recipe():
    service = TaskCatalogService(build_builtin_task_catalog())
    draft = service.create_native_draft(
        "cv.segment_by_color", recipe_id="cv.recipe.segment_by_color.hsv"
    )
    widget = catalog()
    editor = SimpleNamespace(get_spec=lambda: draft)
    captured = task_replacement.catalog_scope(widget, editor)
    original = deepcopy(captured)
    draft.steps[0].params["h_max"] = 8
    assert captured == original
    assert task_replacement.catalog_scope(widget, editor) != captured
    draft.steps[0].params["h_max"] = original["pipeline"]["steps"][0]["params"]["h_max"]
    widget.recipe_box.currentData = lambda: "other-recipe"
    assert task_replacement.catalog_scope(widget, editor) != captured
    widget.recipe_box.currentData = lambda: original["recipe_id"]
    widget.parameters_widget.values = lambda: {"h_max": 8}
    assert task_replacement.catalog_scope(widget, editor) != captured
