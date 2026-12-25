import importlib
import shutil
import sys
import types
import uuid
from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel


def _workspace_temp_dir(prefix: str) -> Path:
    root = Path.cwd() / ".tmp" / f"{prefix}_{uuid.uuid4().hex}"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _import_screph_tools_with_fake_openhands(monkeypatch):
    for key in list(sys.modules):
        if key == "openhands" or key.startswith("openhands."):
            monkeypatch.delitem(sys.modules, key, raising=False)
    monkeypatch.delitem(
        sys.modules,
        "ide_interaction.codegen.agent_core.openhands_screph_tools",
        raising=False,
    )

    fake_openhands = types.ModuleType("openhands")
    fake_sdk = types.ModuleType("openhands.sdk")
    fake_tool = types.ModuleType("openhands.sdk.tool")
    fake_openhands.sdk = fake_sdk
    fake_sdk.tool = fake_tool

    class _Action(BaseModel):
        pass

    class _Observation(BaseModel):
        content: list[str] = []
        is_error: bool = False

        @classmethod
        def from_text(cls, text: str, is_error: bool = False, **kwargs):
            return cls(content=[text], is_error=is_error, **kwargs)

    class _ToolAnnotations(BaseModel):
        title: str | None = None
        readOnlyHint: bool = False
        destructiveHint: bool = True
        idempotentHint: bool = False
        openWorldHint: bool = True

    class _ToolExecutor:
        @classmethod
        def __class_getitem__(cls, item):
            return cls

    class _ToolDefinition(BaseModel):
        name: ClassVar[str] = ""

        @classmethod
        def __class_getitem__(cls, item):
            return cls

        def __init_subclass__(cls, **kwargs):
            super().__init_subclass__(**kwargs)
            if not getattr(cls, "name", ""):
                cls.name = cls.__name__.replace("Tool", "").lower()

    def _register_tool(name, factory):
        return None

    fake_tool.Action = _Action
    fake_tool.Observation = _Observation
    fake_tool.ToolAnnotations = _ToolAnnotations
    fake_tool.ToolDefinition = _ToolDefinition
    fake_tool.ToolExecutor = _ToolExecutor
    fake_tool.register_tool = _register_tool

    monkeypatch.setitem(sys.modules, "openhands", fake_openhands)
    monkeypatch.setitem(sys.modules, "openhands.sdk", fake_sdk)
    monkeypatch.setitem(sys.modules, "openhands.sdk.tool", fake_tool)

    return importlib.import_module(
        "ide_interaction.codegen.agent_core.openhands_screph_tools"
    )


def test_screph_context_tool_returns_unsaved_buffer_snapshot(monkeypatch):
    module = _import_screph_tools_with_fake_openhands(monkeypatch)

    executor = module.ScrephContextExecutor(
        workspace_root=Path.cwd(),
        context={
            "workspace_root": str(Path.cwd()),
            "unsaved_buffer": {
                "document_id": "doc-1",
                "file_path": "main.py",
                "dirty": True,
                "current_text": "print('changed')\n",
                "saved_text": "print('saved')\n",
            },
        },
    )

    observation = executor(module.ScrephContextAction(command="get_unsaved_buffer"))

    assert observation.command == "get_unsaved_buffer"
    assert observation.payload["document_id"] == "doc-1"
    assert observation.payload["file_path"] == "main.py"
    assert observation.payload["dirty"] is True
    assert observation.payload["current_text"] == "print('changed')\n"
    assert observation.payload["saved_text"] == "print('saved')\n"


def test_screph_context_tool_returns_all_open_monaco_documents(monkeypatch):
    module = _import_screph_tools_with_fake_openhands(monkeypatch)
    executor = module.ScrephContextExecutor(
        workspace_root=Path.cwd(),
        context={
            "open_documents": [
                {
                    "document_id": "doc-1",
                    "file_path": "main.py",
                    "dirty": True,
                    "active": True,
                    "workspace_access_path": ".screph_openhands/staged/turn/unsaved/main.py",
                },
                {
                    "document_id": "doc-2",
                    "file_path": "helper.py",
                    "dirty": False,
                    "active": False,
                },
            ]
        },
    )

    observation = executor(
        module.ScrephContextAction(command="get_open_documents")
    )

    assert observation.payload["count"] == 2
    assert observation.payload["documents"][0]["dirty"] is True
    assert observation.payload["documents"][1]["file_path"] == "helper.py"


def test_screph_context_tool_lists_staged_attachments(monkeypatch):
    module = _import_screph_tools_with_fake_openhands(monkeypatch)

    executor = module.ScrephContextExecutor(
        workspace_root=Path.cwd(),
        context={
            "attachments": [
                {
                    "name": "note.txt",
                    "workspace_access_path": ".screph_openhands/attachments/01_note.txt",
                    "access_mode": "staged_copy",
                    "preview_text": "hello",
                }
            ]
        },
    )

    observation = executor(module.ScrephContextAction(command="list_attachments"))

    assert observation.command == "list_attachments"
    assert observation.payload["count"] == 1
    assert observation.payload["attachments"][0]["name"] == "note.txt"
    assert (
        observation.payload["attachments"][0]["workspace_access_path"]
        == ".screph_openhands/attachments/01_note.txt"
    )
    assert observation.payload["attachments"][0]["access_mode"] == "staged_copy"
    assert observation.payload["attachments"][0]["preview_text"] == "hello"


def test_screph_context_tool_returns_project_handoff(monkeypatch):
    module = _import_screph_tools_with_fake_openhands(monkeypatch)
    expected = {
        "schema": "screph.agent_project_handoff.v1",
        "documents": {"canonical_project": "project.json"},
        "visual_evidence_policy": "inspect_when_needed",
    }
    executor = module.ScrephContextExecutor(
        workspace_root=Path.cwd(),
        context={"project_handoff": expected},
    )

    observation = executor(
        module.ScrephContextAction(command="get_project_handoff")
    )

    assert observation.payload == expected
