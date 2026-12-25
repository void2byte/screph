"""The save dialog never offers the recovery document name as a project name."""

from types import SimpleNamespace

import pytest

from screen_selector.selector.application import (
    project_name_prompt,
    project_save_flow_service as save_flow,
)
from screen_selector.selector.application.save_profile_service import (
    SAVE_SCOPE_ASK,
    SAVE_SCOPE_CURRENT,
    SAVE_SCOPE_SUBPROJECT,
    get_default_save_profile,
    save_profile_to_dict,
)


def _handler(path, name, autosave):
    controller = SimpleNamespace(
        current_project_file_path=path,
        current_project_name=name,
        data_manager=SimpleNamespace(get_auto_save_filepath=lambda: str(autosave)),
    )
    return SimpleNamespace(main_window_ref=SimpleNamespace(canvas_controller=controller))


@pytest.fixture
def offered_names(monkeypatch):
    names = []

    def accept(_parent, _title, _label, *, text=""):
        names.append(text)
        return text, True

    monkeypatch.setattr(project_name_prompt, "QInputDialog", SimpleNamespace(getText=accept))
    return names


@pytest.mark.parametrize("scope", [SAVE_SCOPE_CURRENT, SAVE_SCOPE_SUBPROJECT, SAVE_SCOPE_ASK])
def test_restored_autosave_offers_the_next_free_project_name(tmp_path, offered_names, scope):
    autosave = tmp_path / "autosave" / "autosave_session.json"
    autosave.parent.mkdir()
    autosave.write_text("{}", encoding="utf-8")
    (tmp_path / "project_1").mkdir()

    target = save_flow._resolve_save_location_for_profile(
        _handler(str(autosave), "autosave_session", autosave),
        {**save_profile_to_dict(get_default_save_profile()), "save_scope": scope},
        default_project_dir=str(tmp_path),
        default_project_name="my_project",
    )

    assert offered_names == ["project_2"]
    directory = tmp_path / "project_2"
    assert target == (str(directory), "project_2", str(directory / "project_2.json"))


def test_named_project_still_offers_its_own_name(tmp_path, offered_names):
    project = tmp_path / "invoice" / "invoice.json"
    project.parent.mkdir()
    project.write_text("{}", encoding="utf-8")
    handler = _handler(str(project), "invoice", tmp_path / "autosave" / "autosave_session.json")

    assert save_flow.get_project_name_from_user(handler, "my_project") == "invoice"
    assert offered_names == ["invoice"]
