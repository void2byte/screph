"""Which names a project can have, and names of its results before they are published."""

import hashlib
import pytest

from project_core.paths import MAX_PROJECT_NAME_BYTES, ProjectNameProblem, project_name_problem
from screen_selector.selector.persistence import result_project_adapter as adapter


@pytest.mark.parametrize("name", [
    "orders", "Заказы", "订单", "Заказы смены", "Смена (копия) [2]", "Отчёт № 7, 50 %",
    "v1.2 beta", "Ж" * (MAX_PROJECT_NAME_BYTES // 2),
])
def test_a_project_name_becomes_file_names_unchanged(tmp_path, name):
    assert project_name_problem(name) is None
    paths = adapter.paths_for_result_project(tmp_path / name, name)
    adapter.prepare_source_project(paths, language_code="ru_RU")
    paths.source_project_path.write_text("{}", encoding="utf-8")
    assert [item.name for item in tmp_path.iterdir()] == [name]
    assert paths.source_project_path.stem == paths.result_project_path.stem == name


@pytest.mark.parametrize(("name", "problem"), [
    ("", ProjectNameProblem.EMPTY),
    ("  ", ProjectNameProblem.EMPTY),
    ("a/b", ProjectNameProblem.FORBIDDEN_CHARACTER),
    ("..\\up", ProjectNameProblem.FORBIDDEN_CHARACTER),
    ("Итог?", ProjectNameProblem.FORBIDDEN_CHARACTER),
    ("two\nlines", ProjectNameProblem.FORBIDDEN_CHARACTER),
    ("half\ud800", ProjectNameProblem.FORBIDDEN_CHARACTER),
    ("Заказы.", ProjectNameProblem.BAD_ENDING),
    ("..", ProjectNameProblem.BAD_ENDING),
    ("CON", ProjectNameProblem.RESERVED),
    ("com1.old", ProjectNameProblem.RESERVED),
])
def test_a_name_no_file_can_have_is_refused(tmp_path, name, problem):
    assert project_name_problem(name) is problem
    with pytest.raises(ValueError):
        adapter.paths_for_result_project(tmp_path, name)


def test_the_length_limits_a_new_name_but_not_a_saved_project(tmp_path):
    name = "x" * (MAX_PROJECT_NAME_BYTES + 1)
    assert project_name_problem(name) is ProjectNameProblem.TOO_LONG
    assert adapter.paths_for_result_project(tmp_path, name).source_project_path.stem == name


@pytest.mark.parametrize("names", [
    ("main.py", "main.py"),
    ("main.py", "MAIN.py"),
    ("cv_methods/package", "cv_methods/package/method.py"),
    ("cv_methods/package/method.py", "cv_methods/package"),
    ("main.py", "../outside.py"),
])
def test_invalid_later_declared_name_cannot_publish(tmp_path, monkeypatch, names):
    paths = adapter.paths_for_result_project(tmp_path / "result", "project")
    adapter.prepare_source_project(paths, language_code="en_US")
    paths.source_project_path.write_text('{"json_role":"canonical_project"}', encoding="utf-8")
    sources = []
    for index, name in enumerate(names):
        source = paths.source_root / f"source_{index}.py"
        data = f"content {index}".encode()
        source.write_bytes(data)
        sources.append(adapter.ResultSourceFile(source, name, hashlib.sha256(data).hexdigest()))
    previous = {p.relative_to(paths.result_root): p.read_bytes()
                for p in paths.result_root.rglob("*") if p.is_file()}

    def premature_recovery(*args):
        raise AssertionError("Result recovery/publication started before name validation")

    monkeypatch.setattr(adapter, "_recover_result_transactions", premature_recovery)
    with pytest.raises(ValueError, match="Unsafe managed result path"):
        adapter.rebuild_result_project(paths, source_files=iter(sources), language_code="en_US")
    assert {p.relative_to(paths.result_root): p.read_bytes()
            for p in paths.result_root.rglob("*") if p.is_file()} == previous
    assert not list(paths.result_root.glob(".screph-result-txn-*"))
