import json
from types import SimpleNamespace

import pytest

from application_test_lab.journeys.codex import enforce_native_budget, prompt_preflight
from application_test_lab.journeys.base import PrerequisiteUnavailable
from application_test_lab.model_budget import ModelLimits
from application_test_lab.plans import RunPlan


def test_native_plan_is_explicit_and_uses_existing_budget():
    assert RunPlan(("code.codex.external",)).validated().model_limits.total_tokens == 0


def test_native_preview_is_admitted_only_within_the_local_reservation():
    limits = ModelLimits(total_tokens=32_000)
    enforce_native_budget({"visible_input_reservation": 100}, limits)
    with pytest.raises(PrerequisiteUnavailable, match="no model request was sent"):
        enforce_native_budget({"visible_input_reservation": 40000}, limits)


def test_native_preview_has_no_local_reservation_ceiling_by_default():
    enforce_native_budget({"visible_input_reservation": 4_000_000}, ModelLimits())


def test_prompt_preflight_cannot_submit_an_agent_turn(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from application_test_lab.journeys import codex
    calls = []
    monkeypatch.setattr(codex.runtime, "runtime_lock", nullcontext)
    monkeypatch.setattr(codex.runtime, "selected_executable", lambda _: tmp_path / "codex.exe")
    monkeypatch.setattr(codex.runtime, "probe", lambda _: "0.159.2")
    monkeypatch.setattr(codex.runtime, "child_environment", lambda: {})
    (tmp_path / ".screph-result.json").write_text("{}", encoding="utf-8")
    def run(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=0, stdout=json.dumps([{"type": "message", "content": [
            {"type": "input_text", "text": "# AGENTS.md instructions\nproject-only"},
            {"type": "input_text", "text": "<skills_instructions>\nexample (file: /skill/SKILL.md)"},
        ]}]).encode())
    monkeypatch.setattr(codex.subprocess, "run", run)
    result = prompt_preflight(object(), tmp_path, "model", "inspect", 100)
    assert calls[0][1:3] == ["debug", "prompt-input"]
    assert "exec" not in calls[0] and "app-server" not in calls[0]
    assert 'project_root_markers=[".screph-result.json", ".git"]' in calls[0]
    assert not result["model_request_sent"] and not result["complete_request_metered"]
    assert result["visible_input_reservation"] > 100
    assert result["project_instructions_bytes"] > 0 and result["skill_catalog_entries"] == 1
    assert "project-only" not in json.dumps(result)
