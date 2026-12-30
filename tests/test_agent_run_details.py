"""The person reads the settings of a CV run from its journal record, not from the editor."""

from PySide6.QtWidgets import QWidget

from ai_agent.ui.agent_run_details import AgentRunDetails, run_changes, run_rows
from screen_selector.cv.pipeline.method_graph_ui.adapters import pipeline_spec_to_graph_spec
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
from screen_selector.cv.pipeline.registry import get_step_definitions

from tests.test_cv_apply_recipe_transport import _capture_graph_request
from tests.test_cv_run_journal import _Owner, _square_request, application  # noqa: F401


def _record(monkeypatch, request):
    owner = _Owner(monkeypatch, "coordinator")
    owner.panel.revision = request.context_revision
    assert owner.submit(request)
    owner.wait_idle()
    record = owner.jobs.runs.read(owner.panel.mw, request.run_id)
    owner.panel.deleteLater()
    return record


def test_steps_are_named_as_in_the_editor_and_the_lost_data_is_marked(monkeypatch):
    spec = PipelineSpec(steps=[StepSpec(id="gamma", type="preprocess_gamma", params={"gamma": 0.5}),
                               StepSpec(id="edges", type="canny", params={})])
    definitions = get_step_definitions()
    gamma = next(param for param in definitions["preprocess_gamma"].params if param.name == "gamma")
    for graph in (None, pipeline_spec_to_graph_spec(spec)):
        rows = run_rows(_record(monkeypatch, _capture_graph_request(graph, pipeline_spec=spec)), "Схема")
        rows = [row for row in rows if row.params]
        assert ("gamma", gamma.label, "0.5" + gamma.suffix) in rows[0].params and rows[0].state == "выполнен"
        assert (rows[1].state, rows[1].trouble) == ("пустой результат", True) and not rows[0].trouble


def test_one_method_without_a_scheme_has_one_row(monkeypatch):
    rows = run_rows(_record(monkeypatch, _square_request()), "Границы")
    assert len(rows) == 1 and rows[0].title == "Границы"


def test_a_method_that_is_gone_and_a_long_value_are_still_listed(monkeypatch):
    record = _record(monkeypatch, _square_request())
    record["mode"] = "Gone method"
    record["recipe"]["params"] = {"text": "x" * 5000, "deep": {"a": [1, None, "ж"]}, "none": None}
    assert run_rows(record, "") == [("", "", "", False, [
        ("text", "text", "x" * 199 + "…"), ("deep", "deep", '{"a": [1, null, "ж"]}'), ("none", "none", "—")])]
    record["recipe"] = {"cv_mode": "general", "complete": False, "steps": [
        {"id": "s", "type": "gone_step", "enabled": True}]}  # too large a recipe loses its parameters
    assert run_rows(record, "") == [("s", "gone_step", "не выполнялся", False, [])]
    record["recipe"] = None  # refused before there was a request
    assert run_rows(record, "Порог") == [("", "Порог", "", False, [])]


def test_the_record_is_read_when_the_person_unfolds_it(monkeypatch):
    spec = PipelineSpec(steps=[StepSpec(id="gamma", type="preprocess_gamma", params={"gamma": 0.5}, enabled=False),
                               StepSpec(id="edges", type="canny", params={})])
    record = _record(monkeypatch, _capture_graph_request(None, pipeline_spec=spec))
    window = QWidget()
    details = AgentRunDetails(window)
    asked = []

    def read():
        asked.append(True)
        return answers[-1]

    answers = [(record, "")]
    details.set_run("Схема", read, lambda: (None, ""))
    assert not asked and details.tree.isHidden()
    details.toggle.click()
    details.toggle.click()
    details.toggle.click()
    assert len(asked) == 1 and details.tree.topLevelItemCount() == 2 and not details.tree.isHidden()
    assert details.tree.topLevelItem(0).text(1) == "выключен"
    answers.append(({**record, "outcome": "running", "steps": [], "problem_step": None}, ""))
    details.read_again()
    assert details.tree.topLevelItem(1).text(1) == ""  # it has not ended, so nothing is said about its steps
    answers.append(({**record, "recipe": {**record["recipe"], "complete": False}}, ""))
    details.read_again()
    assert "не вошли" in details.note.text()
    answers.append((None, "Параметры этого запуска больше не хранятся."))
    details.set_run("Схема", read, lambda: (None, ""))
    assert not details.toggle.isChecked()
    details.toggle.click()
    assert details.tree.isHidden() and "не хранятся" in details.note.text() and not details.note.isHidden()
    details.close_run()
    assert details.isHidden() and not details.note.text()
    window.deleteLater()


def _chain(*steps, complete=True, **now):
    recipe = {"cv_mode": "general", "complete": complete, "steps": [
        {"id": key, "type": kind, "enabled": enabled, "params": params} for key, kind, enabled, params in steps]}
    return {"recipe": recipe, "mode": "", "ui_mode": "pipeline", "method": "Схема",
            "same_recipe": False, "same_source": True, **now}


_GAMMA = ("gamma", "preprocess_gamma", True, {"gamma": 0.5})
_EDGES = ("edges", "canny", True, {"old": 1})


def _ran(*steps, **recipe):
    record = {"mode": "", "outcome": "done", "problem_step": None, "steps": [], "error": None}
    return {**record, "recipe": {**_chain(*steps)["recipe"], **recipe}}


def test_what_the_editor_holds_instead():
    now = _chain(("gamma", "preprocess_gamma", False, {"gamma": 0.7, "new": 2}), ("more", "canny", True, {"a": 3}))
    changes = run_changes(_ran(_GAMMA, _EDGES), now)
    assert changes.cells.keys() == {
        ("gamma", ""), ("gamma", "gamma"), ("gamma", "new"), ("edges", ""), ("more", ""), ("more", "a")}
    assert changes.cells["gamma", ""] == "выключен" and changes.cells["gamma", "gamma"].startswith("0.7")
    assert changes.added.keys() == {("gamma", "new"), ("more", ""), ("more", "a")}
    assert "параметров: 2, шагов: 3" in changes.summary


def test_nothing_is_called_equal_that_was_not_compared():
    same = _chain(_GAMMA, same_recipe=True)
    assert run_changes(_ran(_GAMMA), same) == ({}, {}, "Настройки в редакторе те же.")
    assert "Источник" in run_changes(_ran(_GAMMA), {**same, "same_source": False}).summary
    assert "не все значения" in run_changes(_ran(_GAMMA, complete=False), same).summary
    assert "порядок или связи" in run_changes(_ran(_GAMMA), _chain(_GAMMA)).summary
    other = {**same, "recipe": {"cv_mode": "general", "complete": True, "params": {}}, "mode": "OCR", "method": "OCR"}
    assert run_changes(_ran(_GAMMA), {**other, "same_recipe": False}) == (
        {}, {}, "Сейчас в редакторе: OCR. По параметрам не сравнить.")
    more = _chain(("gamma", "preprocess_gamma", True, {"gamma": 0.5, "more": 1}))
    assert not run_changes(_ran(_GAMMA, complete=False), more).cells  # perhaps it was only not recorded
    less = _chain(("gamma", "preprocess_gamma", True, {}), complete=False)
    assert not run_changes(_ran(_GAMMA), less).cells
    long = [_chain(("gamma", "preprocess_gamma", True, {"text": "x" * 300 + end})) for end in "ab"]
    changes = run_changes({**_ran(), "recipe": long[0]["recipe"]}, long[1])
    assert changes.cells == {("gamma", "text"): "другое значение"}


def test_an_edit_leaves_the_rows_of_the_run_in_place(application):  # noqa: F811
    window = QWidget()
    details = AgentRunDetails(window)
    answers, asked = [(_chain(_GAMMA, _EDGES, same_recipe=True), "")], []

    def compare():
        asked.append(True)
        return answers[-1]

    details.set_run("Схема", lambda: (_ran(_GAMMA, _EDGES), ""), compare)
    details.compare_again()
    assert not asked  # nobody looks at it
    details.toggle.click()
    tree = details.tree
    assert tree.isColumnHidden(2) and "те же" in details.comparison.text()
    gamma, edges = tree.topLevelItem(0), tree.topLevelItem(1)
    edges.setExpanded(False)
    tree.setCurrentItem(gamma.child(0))
    answers.append((_chain(("gamma", "preprocess_gamma", True, {"gamma": 0.7}),
                           ("edges", "canny", True, {"old": 1, "new": 2}), ("more", "canny", True, {"a": 3})), ""))
    details.compare_again()
    assert not tree.isColumnHidden(2) and gamma.child(0).text(2).startswith("0.7")
    assert tree.currentItem() is gamma.child(0) and not edges.isExpanded()
    assert (tree.topLevelItem(2).text(2), edges.child(1).text(2)) == ("добавлен", "2")
    more = tree.topLevelItem(2)
    details.compare_again()
    assert tree.topLevelItem(2) is more
    answers.append((None, "Открыт другой элемент."))
    details.compare_again()
    assert tree.isColumnHidden(2) and tree.topLevelItemCount() == 2 and edges.childCount() == 1
    assert details.comparison.text() == "Открыт другой элемент." and gamma.child(0).text(2) == ""
    details.toggle.click()
    count = len(asked)
    details.compare_again()
    assert len(asked) == count and details.comparison.isHidden()
    window.deleteLater()
