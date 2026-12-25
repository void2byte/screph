"""User task profiles select knowledge; transport roles retain their authority."""
from enum import Enum


class TaskKind(str, Enum):
    PROGRAM = "program"
    CODE = "code"


def task_kind_for_agent(agent: str) -> TaskKind:
    if agent == "assistant":
        return TaskKind.PROGRAM
    if agent == "code":
        return TaskKind.CODE
    raise ValueError("Unknown internal skill consumer role")


def skill_agent_for_task(task_kind: TaskKind | str) -> str:
    return "code" if TaskKind(task_kind) is TaskKind.CODE else "assistant"


def task_kind_for_competence(competence: str) -> TaskKind:
    return TaskKind.CODE if competence == "codegen" else TaskKind.PROGRAM


__all__ = ["TaskKind", "task_kind_for_agent", "skill_agent_for_task", "task_kind_for_competence"]
