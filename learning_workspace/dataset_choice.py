"""Small GUI value used to select a task-specific Learning draft."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class DatasetChoice:
    database_path: str
    draft_id: str
    name: str
    task_ref: str
    description: str = ""
    is_correction: bool = False
    correction_sample_count: int = 0

    @property
    def tooltip(self) -> str:
        return "\n".join(part for part in (self.description, self.draft_id) if part)


__all__ = ["DatasetChoice"]
