"""Settings read failures must not grant file access or schedule cleanup."""

import pytest

from ide_interaction import project_handoff_choice
from ide_interaction.agent_handoff_v2 import retention, service
from ide_interaction.agent_handoff_v2.control_store import ControlStore
from tests.test_agent_handoff_v2 import _canonical_payload, _write_project


POLICY = "agent_handoff.project_file_policy"
ASK = "agent_handoff.ask_project_file_policy"
STRATEGY = "agent_handoff.default_projection_strategy"
BACKGROUND = "agent_handoff.retention_background_enabled"
LIMIT = "agent_handoff.retention_max_workspace_mib"


class Settings:
    def __init__(self, fail_at=None, *, background=True):
        self.fail_at = fail_at
        self.values = {POLICY: {"copy_categories": ["images"]}, ASK: False, BACKGROUND: background}
        self.reads = []

    def get_setting(self, key, default=None, expected_type=None):
        if key.startswith("agent_handoff."):
            self.reads.append((key, expected_type))
        if key == self.fail_at:
            if expected_type is not None:
                raise TypeError("conversion failed")
            return default
        return self.values.get(key, default)


@pytest.mark.parametrize("fail_at", [POLICY, ASK, None])
def test_remembered_choice_stops_on_failed_read(monkeypatch, fail_at):
    settings = Settings(fail_at)
    monkeypatch.setattr(project_handoff_choice, "ProjectHandoffChoiceDialog",
                        lambda *_: pytest.fail("unexpected dialog"))
    choice = project_handoff_choice.choose_project_file_policy(settings)
    assert choice == (None if fail_at else {"copy_categories": ["images"]})
    assert settings.reads == ([(POLICY, dict)] if fail_at == POLICY else [(POLICY, dict), (ASK, bool)])


@pytest.mark.parametrize("fail_at", [POLICY, STRATEGY])
def test_failed_handoff_preferences_stop_before_delivery(tmp_path, monkeypatch, fail_at):
    settings = Settings(fail_at)
    if fail_at == POLICY:
        monkeypatch.setattr(service, "ensure_current_generation", lambda *_args, **_kw: pytest.fail("published"))
    monkeypatch.setattr(service, "resolve_codegen_target_profile", lambda **kw: pytest.fail("prepared delivery"))
    with pytest.raises(TypeError, match="conversion failed"):
        service.prepare_agent_handoff(
            workspace=tmp_path, canonical_project_path=_write_project(tmp_path),
            adapter_profile_id="screph_code", objective="Test project access.", settings_manager=settings,
        )
    assert settings.reads == ([(POLICY, dict)] if fail_at == POLICY else [(POLICY, dict), (STRATEGY, str)])


def test_project_document_profile_does_not_read_global_strategy(tmp_path):
    settings = Settings(STRATEGY)
    payload = _canonical_payload()
    payload["save_profile"] = {
        "result_project": {"agent_documents": {"enabled": True, "use_for_agent_handoff": True}}
    }
    preparation = service.prepare_agent_handoff(
        workspace=tmp_path, canonical_project_path=_write_project(tmp_path, payload),
        adapter_profile_id="generic_manual_bundle", objective="Read the project",
        project_file_policy={"copy_categories": []}, settings_manager=settings,
        control_store=ControlStore(tmp_path / "handoff.sqlite3"),
    )
    assert preparation.projection_strategy_id == "simplified_documents"
    assert settings.reads == []


@pytest.mark.parametrize("fail_at, background", [(BACKGROUND, True), (LIMIT, True), (None, False), (None, True)])
def test_retention_settings_only_control_cleanup(tmp_path, monkeypatch, fail_at, background):
    settings = Settings(fail_at, background=background)
    store = ControlStore(tmp_path / "control.sqlite3")
    monkeypatch.setattr(service, "ControlStore", lambda: store)
    scheduled = []
    monkeypatch.setattr(retention, "schedule_background_retention", lambda **kw: scheduled.append(kw))
    preparation = service.prepare_agent_handoff(
        workspace=tmp_path, canonical_project_path=_write_project(tmp_path),
        adapter_profile_id="screph_code", objective="Test cleanup.", settings_manager=settings,
        project_file_policy={"copy_categories": []}, projection_strategy_id="indexed_bundle",
    )
    assert preparation.published.manifest.project_files["policy"] == {"copy_categories": []}
    assert settings.reads[0] == (BACKGROUND, bool)
    if not background or fail_at == BACKGROUND:
        assert settings.reads == [(BACKGROUND, bool)]
    else:
        assert settings.reads.count((LIMIT, int)) == 1
        assert all(key.startswith("agent_handoff.retention_") and kind is int for key, kind in settings.reads[1:])
    if fail_at or not background:
        assert not scheduled
    else:
        assert scheduled == [{"policy": retention.RetentionPolicy(), "control_store": store}]
