from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from ide_interaction.codegen.agent_core.conversation_replay import (
    CodegenConversationIdentity,
    ConversationReplayError,
    load_codegen_conversation_turns,
)
from ide_interaction.codegen.gui.conversation_replay_controller import (
    CodegenConversationReplayController,
)


def _identity(tmp_path: Path) -> CodegenConversationIdentity:
    return CodegenConversationIdentity(
        session_id="session-1",
        conversation_id="11111111-1111-1111-1111-111111111111",
        persistence_dir=tmp_path / "conversations",
    )


def _write_turn(
    identity: CodegenConversationIdentity,
    *,
    turn_id: str,
    outcome: str = "success",
) -> Path:
    target = identity.observability_dir / f"{turn_id}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(
            {
                "schema": "screph.codegen.agent.turn.v1",
                "recorded_at": "2026-08-20T10:00:00+00:00",
                "conversation_id": identity.conversation_id,
                "turn_id": turn_id,
                "outcome": outcome,
                "tool_policy": "edit",
                "steps": [
                    {
                        "kind": "tool",
                        "tool_name": "screph_file",
                        "summary": "Changed main.py",
                        "status": "done",
                    }
                ],
                "timeline": [
                    {
                        "kind": "tool_result",
                        "tool_name": "screph_file",
                        "summary": "main.py updated",
                    }
                ],
                "usage": {"total_tokens": 42},
                "cost": {"usd": 0.01},
                "workspace_changes": [{"file_path": "main.py"}],
                "recovery": {},
            }
        ),
        encoding="utf-8",
    )
    return target


def test_conversation_replay_reads_current_strict_turn_contract(tmp_path: Path) -> None:
    identity = _identity(tmp_path)
    first = _write_turn(identity, turn_id="turn-1")
    second = _write_turn(identity, turn_id="turn-2", outcome="failed")
    os.utime(first, ns=(1_000_000_000, 1_000_000_000))
    os.utime(second, ns=(2_000_000_000, 2_000_000_000))

    turns = load_codegen_conversation_turns(identity)

    assert [turn.payload["turn_id"] for turn in turns] == ["turn-1", "turn-2"]
    assert turns[-1].payload["outcome"] == "failed"


def test_conversation_replay_rejects_mismatched_artifact_identity(
    tmp_path: Path,
) -> None:
    identity = _identity(tmp_path)
    target = _write_turn(identity, turn_id="turn-1")
    payload = json.loads(target.read_text(encoding="utf-8"))
    payload["conversation_id"] = "22222222-2222-2222-2222-222222222222"
    target.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ConversationReplayError, match="identity mismatch"):
        load_codegen_conversation_turns(identity)


class _Activity:
    def __init__(self) -> None:
        self.plan_steps = []
        self.steps = []

    def replace_plan_from_response(self, _text, *, steps):
        self.plan_steps = list(steps)

    def replace_steps(self, steps, *, reveal=False):
        self.steps = list(steps)
        self.reveal = reveal


class _Label:
    def setText(self, value):
        self.text = value

    def setToolTip(self, value):
        self.tooltip = value


def test_conversation_replay_controller_surfaces_identity_resume_and_latest_turn(
    tmp_path: Path,
) -> None:
    identity = _identity(tmp_path)
    turn = _write_turn(identity, turn_id="turn-1")
    activity = _Activity()
    chat = []
    statuses = []
    focus_calls = []
    controller = CodegenConversationReplayController(
        activity=activity,
        translate=lambda text: text,
        append_chat=lambda *args, **kwargs: chat.append((args, kwargs)),
        set_status=lambda *args, **kwargs: statuses.append((args, kwargs)),
        focus_composer=lambda: focus_calls.append(True),
        identity=identity,
    )
    label = _Label()

    controller.initialize(label)
    controller.resume()
    replayed = controller.replay_latest()

    assert identity.conversation_id in label.tooltip
    assert str(identity.persistence_dir) in label.tooltip
    assert focus_calls == [True]
    assert replayed is True
    assert activity.steps[0]["tool_name"] == "screph_file"
    assert activity.reveal is True
    assert any(kwargs.get("kind") == "conversation_resume" for _, kwargs in chat)
    replay_entries = [
        (args, kwargs)
        for args, kwargs in chat
        if kwargs.get("kind") == "conversation_replay"
    ]
    assert replay_entries[0][1]["meta"]["artifact_path"] == str(turn.resolve())
    assert statuses[-1][1]["color"] == "green"
