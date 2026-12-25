"""Film disk admission and explicit recording; no GUI or media processes."""
import json
from types import SimpleNamespace

import pytest

from experiments.intro_film import run_film, show_plan


@pytest.fixture
def film_receipt(tmp_path, monkeypatch):
    monkeypatch.setenv("SCREPH_INTRO_FILM_EXPERIMENTS", "1")
    report = tmp_path / "source-report.json"
    report.write_text(json.dumps({"plan": {"parameters": {
        show_plan.PARTS: {"input_paths_file": str(tmp_path / "inputs.json")}}}}), "utf-8")
    verification = tmp_path / "verification"
    verification.mkdir()
    (verification / "native-report.json").write_text(json.dumps({"report": str(report)}), "utf-8")
    monkeypatch.setattr(show_plan, "ROOT", tmp_path)


def test_show_does_not_record_without_explicit_request(film_receipt):
    default = show_plan.build_plan()
    recorded = show_plan.build_plan(record_video=True)
    assert default.scenario_ids == recorded.scenario_ids
    for identity in default.scenario_ids:
        assert default.parameters[identity]["record_video"] is False
        assert recorded.parameters[identity]["record_video"] is True
        assert default.parameters[identity]["narration_enabled"] is True


@pytest.mark.parametrize("record_video", [False, True])
def test_space_check_uses_session_volume_and_preserves_reporting_reserve(tmp_path, monkeypatch, record_video):
    checked = []
    required = run_film.SHOW_RESERVE_BYTES + (run_film.RECORDING_FRAME_BUDGET_BYTES if record_video else 0)
    def usage(path):
        checked.append(path)
        return SimpleNamespace(free=required)
    monkeypatch.setattr(run_film.shutil, "disk_usage", usage)
    session = tmp_path / "missing-parent" / "new-session"
    result = run_film.check_session_space(session, record_video=record_video)
    assert checked == [tmp_path.resolve()]
    assert result["required_bytes"] == required
    assert not session.parent.exists()
    monkeypatch.setattr(run_film.shutil, "disk_usage", lambda _: SimpleNamespace(free=required-1))
    with pytest.raises(ValueError, match="Insufficient disk space"):
        run_film.check_session_space(session, record_video=record_video)


@pytest.mark.parametrize("flags", [[], ["--record-video"]])
def test_disk_full_refuses_before_plan_assets_or_application_launch(tmp_path, monkeypatch, flags):
    monkeypatch.setattr(run_film.shutil, "disk_usage", lambda _: SimpleNamespace(free=0))
    def unexpected(**kwargs):
        pytest.fail("Disk admission must precede preparation and GUI launch")
    monkeypatch.setattr(show_plan, "build_plan", unexpected)
    session = tmp_path / "new-session"
    with pytest.raises(ValueError, match="Insufficient disk space"):
        run_film.main(["--session-root", str(session), *flags])
    assert not session.exists()
