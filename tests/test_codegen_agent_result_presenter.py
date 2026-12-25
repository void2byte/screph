from ide_interaction.codegen.gui.agent_result_presenter import (
    CodegenAgentResultPresenter,
)


class _Activity:
    def __init__(self):
        self.plan_calls = []
        self.steps_calls = []

    def replace_plan_from_response(self, message, *, steps):
        self.plan_calls.append((message, steps))

    def replace_steps(self, steps):
        self.steps_calls.append(steps)


def _presenter():
    activity = _Activity()
    state = {
        "chat": [],
        "refreshes": 0,
        "metrics": [],
        "changes": [],
        "assistant": [],
        "materials": [],
    }

    def append_chat(role, text, **kwargs):
        state["chat"].append((role, text, kwargs))

    def refresh():
        state["refreshes"] += 1

    def store(message, mode):
        state["materials"].append((message, mode))
        return "Ответ Builder (agent)"

    presenter = CodegenAgentResultPresenter(
        activity=activity,
        translate=lambda text: text,
        append_chat=append_chat,
        refresh_action_requests=refresh,
        append_runtime_metrics=state["metrics"].append,
        record_workspace_changes=state["changes"].append,
        add_assistant_message=state["assistant"].append,
        store_large_response=store,
    )
    return presenter, activity, state


def test_agent_result_presenter_projects_tasks_requests_and_response():
    presenter, activity, state = _presenter()
    timeline = [
        {
            "kind": "task_update",
            "command": "plan",
            "tool_name": "task_tracker",
            "tasks": [
                {"title": "Inspect", "status": "done"},
                {"title": "Patch", "status": "in_progress", "notes": "main.py"},
            ],
        },
        {
            "kind": "tool_result",
            "tool_name": "screph_file",
            "summary": "write failed",
            "is_error": True,
        },
    ]
    payload = {
        "text": "Completed",
        "timeline": timeline,
        "llm_metrics": {"usage": {"total_tokens": 10}},
        "pending_action_requests": [
            {
                "request": {
                    "request_id": "req-1",
                    "title": "Confirm capture",
                    "target": "user",
                    "prompt": "Capture now?",
                }
            }
        ],
    }

    presenter.present(payload)

    assert state["refreshes"] == 1
    assert state["assistant"] == ["Completed"]
    assert state["metrics"] == [{"usage": {"total_tokens": 10}}]
    assert state["changes"] == [payload]
    assert activity.steps_calls[0][0]["summary"] == "Inspect"
    assert activity.steps_calls[0][1]["status"] == "in_progress"
    assert any(kwargs.get("kind") == "action_request" for _, _, kwargs in state["chat"])
    assert any(kwargs.get("kind") == "task_update" for _, _, kwargs in state["chat"])
    assert any(kwargs.get("kind") == "tool_result_error" for _, _, kwargs in state["chat"])
    assert any(
        role == "Шаги плана" and "список шагов плана" in text
        for role, text, _kwargs in state["chat"]
    )


def test_agent_result_presenter_stores_large_response_as_material():
    presenter, _, state = _presenter()

    presenter.present({"text": "```python\nprint('ok')\n```", "mode": "agent"})

    assert state["assistant"] == ["```python\nprint('ok')\n```"]
    assert state["materials"] == [("```python\nprint('ok')\n```", "agent")]
    assert state["chat"][-2][1].endswith("Ответ Builder (agent)")
    assert state["chat"][-1][1] == "```python\nprint('ok')\n```"
    assert state["chat"][-1][2]["kind"] == "final_answer"
