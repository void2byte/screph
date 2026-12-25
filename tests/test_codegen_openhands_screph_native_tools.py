import importlib
import importlib.util
import re
import sys
import types
import uuid
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

from pydantic import BaseModel


def test_workspace_tool_service_imports_and_enforces_policy_without_openhands(
    monkeypatch, tmp_path
):
    """The reusable executor remains loadable when an agent SDK is absent."""

    import builtins

    source = (
        Path(__file__).parents[1]
        / "ide_interaction"
        / "codegen"
        / "agent_core"
        / "workspace_tools.py"
    )
    spec = importlib.util.spec_from_file_location(
        "ide_interaction.codegen.agent_core.workspace_tools_without_sdk", source
    )
    assert spec and spec.loader
    neutral = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, neutral)
    original_import = builtins.__import__

    def reject_openhands(name, *args, **kwargs):
        if name == "openhands" or name.startswith("openhands."):
            raise AssertionError("neutral workspace tools imported OpenHands")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", reject_openhands)
    spec.loader.exec_module(neutral)

    from ide_interaction.agent_handoff_v2.write_policy import WritePolicyEvaluator

    policy = WritePolicyEvaluator.from_payload(
        workspace_root=tmp_path,
        write_policy={
            "roots": ["workspace://"],
            "allow": ["src/**"],
            "deny": [".screph/**"],
        },
    )
    service = neutral.WorkspaceToolService(
        workspace_root=tmp_path,
        write_policy=policy,
    )

    created = service.execute(
        {
            "tool": "file",
            "command": "create",
            "path": "src/main.py",
            "file_text": "print('ok')\n",
        }
    )
    denied = service.execute(
        {
            "tool": "file",
            "command": "create",
            "path": "docs/attack.py",
            "file_text": "unsafe",
        }
    )
    viewed = service.execute({"tool": "file", "command": "view", "path": "src/main.py"})

    assert created.is_error is False
    assert created.data == {
        "command": "create",
        "path": "src/main.py",
        "prev_exist": False,
        "old_content": None,
        "new_content": "print('ok')\n",
        "mutation_applied": True,
    }
    assert denied.is_error is True
    assert denied.error_code == "write_policy_violation"
    assert "outside task allow-list" in denied.text
    assert viewed.data["old_content"] == "print('ok')\n"


def _workspace_temp_dir(prefix: str) -> Path:
    root = Path.cwd() / ".tmp" / f"{prefix}_{uuid.uuid4().hex}"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _camel_to_snake(name: str) -> str:
    s1 = re.sub("(.)([A-Z][a-z]+)", r"\1_\2", name)
    return re.sub("([a-z0-9])([A-Z])", r"\1_\2", s1).lower()


def _import_native_tools_with_fake_openhands(monkeypatch):
    for key in list(sys.modules):
        if key == "openhands" or key.startswith("openhands."):
            monkeypatch.delitem(sys.modules, key, raising=False)
    monkeypatch.delitem(
        sys.modules,
        "ide_interaction.codegen.agent_core.openhands_screph_native_tools",
        raising=False,
    )

    fake_openhands = types.ModuleType("openhands")
    fake_sdk = types.ModuleType("openhands.sdk")
    fake_llm = types.ModuleType("openhands.sdk.llm")
    fake_tool = types.ModuleType("openhands.sdk.tool")
    fake_openhands.sdk = fake_sdk
    fake_sdk.llm = fake_llm
    fake_sdk.tool = fake_tool

    class _TextContent(BaseModel):
        text: str

    class _ImageContent(BaseModel):
        image_urls: list[str]

    class _Action(BaseModel):
        pass

    class _Observation(BaseModel):
        content: list[object] = []
        is_error: bool = False

        @classmethod
        def from_text(cls, text: str, is_error: bool = False, **kwargs):
            return cls(content=[text], is_error=is_error, **kwargs)

        @property
        def text(self) -> str:
            return "".join(
                item if isinstance(item, str) else str(getattr(item, "text", ""))
                for item in self.content
            )

    class _ToolAnnotations(BaseModel):
        title: str | None = None
        readOnlyHint: bool = False
        destructiveHint: bool = True
        idempotentHint: bool = False
        openWorldHint: bool = True

    @dataclass(frozen=True)
    class _DeclaredResources:
        keys: tuple[str, ...]
        declared: bool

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
            if "name" not in cls.__dict__:
                cls.name = _camel_to_snake(cls.__name__).removesuffix("_tool")

    def _register_tool(name, factory):
        return None

    fake_tool.Action = _Action
    fake_tool.DeclaredResources = _DeclaredResources
    fake_tool.Observation = _Observation
    fake_tool.ToolAnnotations = _ToolAnnotations
    fake_tool.ToolDefinition = _ToolDefinition
    fake_tool.ToolExecutor = _ToolExecutor
    fake_tool.register_tool = _register_tool
    fake_llm.TextContent = _TextContent
    fake_llm.ImageContent = _ImageContent

    monkeypatch.setitem(sys.modules, "openhands", fake_openhands)
    monkeypatch.setitem(sys.modules, "openhands.sdk", fake_sdk)
    monkeypatch.setitem(sys.modules, "openhands.sdk.llm", fake_llm)
    monkeypatch.setitem(sys.modules, "openhands.sdk.tool", fake_tool)

    return importlib.import_module(
        "ide_interaction.codegen.agent_core.openhands_screph_native_tools"
    )


def test_screph_file_executor_create_replace_and_undo(monkeypatch):
    module = _import_native_tools_with_fake_openhands(monkeypatch)
    workspace_root = _workspace_temp_dir("test_codegen_native_file")
    executor = module.ScrephFileExecutor(workspace_root=workspace_root)

    create_observation = executor(
        module.ScrephFileAction(
            command="create",
            path="src/main.py",
            file_text="print('hello')\n",
        )
    )

    assert create_observation.is_error is False
    assert (workspace_root / "src" / "main.py").read_text(
        encoding="utf-8"
    ) == "print('hello')\n"

    replace_observation = executor(
        module.ScrephFileAction(
            command="str_replace",
            path="src/main.py",
            old_str="print('hello')\n",
            new_str="print('bye')\n",
        )
    )

    assert replace_observation.is_error is False
    assert (workspace_root / "src" / "main.py").read_text(
        encoding="utf-8"
    ) == "print('bye')\n"

    undo_observation = executor(
        module.ScrephFileAction(command="undo_edit", path="src/main.py")
    )

    assert undo_observation.is_error is False
    assert (workspace_root / "src" / "main.py").read_text(
        encoding="utf-8"
    ) == "print('hello')\n"


def test_file_executor_keeps_undo_history_per_executor(monkeypatch):
    module = _import_native_tools_with_fake_openhands(monkeypatch)
    workspace_root = _workspace_temp_dir("test_codegen_native_file_undo_scope")
    first = module.ScrephFileExecutor(workspace_root=workspace_root)
    second = module.ScrephFileExecutor(workspace_root=workspace_root)
    action = module.ScrephFileAction

    assert not first(
        action(command="create", path="main.py", file_text="created")
    ).is_error
    unavailable = second(action(command="undo_edit", path="main.py"))

    assert unavailable.is_error is True
    assert "No previous edit state" in unavailable.text
    assert not first(action(command="undo_edit", path="main.py")).is_error
    assert not (workspace_root / "main.py").exists()


def test_file_adapter_cannot_be_redirected_by_an_extra_tool_field(monkeypatch):
    module = _import_native_tools_with_fake_openhands(monkeypatch)
    workspace_root = _workspace_temp_dir("test_codegen_native_tool_routing")
    executor = module.ScrephFileExecutor(workspace_root=workspace_root)

    class PermissiveAction:
        command = "view"
        path = "."

        @staticmethod
        def model_dump():
            return {
                "tool": "command",
                "command": "view",
                "path": ".",
            }

    from ide_interaction.codegen.agent_core import workspace_tools

    monkeypatch.setattr(
        workspace_tools,
        "run_workspace_command",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("file adapter dispatched a command")
        ),
    )
    result = executor(PermissiveAction())

    assert result.is_error is False
    assert result.path == "."


def test_screph_file_executor_blocks_mutation_of_dirty_monaco_file(monkeypatch):
    module = _import_native_tools_with_fake_openhands(monkeypatch)
    workspace_root = _workspace_temp_dir("test_codegen_dirty_monaco_guard")
    active_file = workspace_root / "main.py"
    active_file.write_text("print('disk')\n", encoding="utf-8")
    other_file = workspace_root / "other.py"
    other_file.write_text("print('other')\n", encoding="utf-8")
    executor = module.ScrephFileExecutor(
        workspace_root=workspace_root,
        dirty_buffer_guards=[
            {
                "workspace_path": "main.py",
                "document_id": "doc-1",
                "staged_snapshot_path": ".screph_openhands/staged/turn/unsaved/main.py",
            }
        ],
    )

    view = executor(module.ScrephFileAction(command="view", path="main.py"))
    blocked = executor(
        module.ScrephFileAction(
            command="str_replace",
            path="main.py",
            old_str="print('disk')\n",
            new_str="print('agent')\n",
        )
    )
    allowed = executor(
        module.ScrephFileAction(
            command="str_replace",
            path="other.py",
            old_str="print('other')",
            new_str="print('updated')",
        )
    )

    assert view.is_error is False
    assert blocked.is_error is True
    assert blocked.error_code == "dirty_buffer_conflict"
    assert "screph_request_action" in blocked.text
    assert ".screph_openhands/staged/turn/unsaved/main.py" in blocked.text
    assert active_file.read_text(encoding="utf-8") == "print('disk')\n"
    assert allowed.is_error is False
    assert other_file.read_text(encoding="utf-8") == "print('updated')\n"


def test_screph_file_executor_checks_editor_changes_during_request(
    tmp_path, monkeypatch
):
    from ide_interaction.codegen.editor_documents import DocumentStore

    module = _import_native_tools_with_fake_openhands(monkeypatch)
    path = tmp_path / "main.py"
    path.write_text("original", "utf-8")
    store = DocumentStore()
    store.open_document("original", file_path=path, clean=True)
    executor = module.ScrephFileExecutor(workspace_root=tmp_path)
    store.update_active_text("unsaved user change")
    action = module.ScrephFileAction(
        command="str_replace",
        path="main.py",
        old_str="original",
        new_str="agent change",
    )
    blocked = executor(action)
    assert blocked.error_code == "dirty_buffer_conflict"
    assert path.read_text("utf-8") == "original"
    assert store.active_text() == "unsaved user change"
    store.update_active_text("original")
    assert not executor(action).is_error


def test_screph_file_executor_blocks_every_dirty_monaco_tab(monkeypatch):
    module = _import_native_tools_with_fake_openhands(monkeypatch)
    workspace_root = _workspace_temp_dir("test_codegen_dirty_monaco_tabs")
    first = workspace_root / "first.py"
    second = workspace_root / "second.py"
    first.write_text("first", encoding="utf-8")
    second.write_text("second", encoding="utf-8")
    executor = module.ScrephFileExecutor(
        workspace_root=workspace_root,
        dirty_buffer_guards=[
            {"workspace_path": "first.py", "document_id": "first"},
            {"workspace_path": "second.py", "document_id": "second"},
        ],
    )

    first_result = executor(
        module.ScrephFileAction(
            command="str_replace",
            path="first.py",
            old_str="first",
            new_str="changed",
        )
    )
    second_result = executor(
        module.ScrephFileAction(
            command="str_replace",
            path="second.py",
            old_str="second",
            new_str="changed",
        )
    )

    assert first_result.error_code == "dirty_buffer_conflict"
    assert second_result.error_code == "dirty_buffer_conflict"
    assert first.read_text(encoding="utf-8") == "first"
    assert second.read_text(encoding="utf-8") == "second"


def test_screph_file_executor_enforces_v2_task_write_policy(monkeypatch):
    module = _import_native_tools_with_fake_openhands(monkeypatch)
    from ide_interaction.agent_handoff_v2.write_policy import WritePolicyEvaluator

    workspace_root = _workspace_temp_dir("test_codegen_native_file_policy")
    evaluator = WritePolicyEvaluator.from_payload(
        workspace_root=workspace_root,
        write_policy={
            "roots": ["workspace://"],
            "allow": ["main.py", "src/**", "tests/**"],
            "deny": [
                ".git/**",
                ".screph/**",
                "screph_agent_handoff/**",
                "**/agent_handoff/**",
            ],
        },
    )
    executor = module.ScrephFileExecutor(
        workspace_root=workspace_root,
        write_policy=evaluator,
    )

    allowed = executor(
        module.ScrephFileAction(
            command="create",
            path="src/main.py",
            file_text="print('ok')\n",
        )
    )
    denied_handoff = executor(
        module.ScrephFileAction(
            command="create",
            path="screph_agent_handoff/attack.txt",
            file_text="unsafe",
        )
    )
    denied_outside_allow = executor(
        module.ScrephFileAction(
            command="create",
            path="docs/attack.txt",
            file_text="unsafe",
        )
    )
    denied_absolute = executor(
        module.ScrephFileAction(
            command="create",
            path=str(workspace_root / "main.py"),
            file_text="unsafe",
        )
    )
    denied_parent = executor(
        module.ScrephFileAction(
            command="create",
            path="../outside.py",
            file_text="unsafe",
        )
    )
    denied_git_case_variant = executor(
        module.ScrephFileAction(
            command="create",
            path=".GIT/config",
            file_text="unsafe",
        )
    )
    denied_screph = executor(
        module.ScrephFileAction(
            command="create",
            path=".screph/state.json",
            file_text="unsafe",
        )
    )
    denied_undo = executor(
        module.ScrephFileAction(
            command="undo_edit",
            path="screph_agent_handoff/task.json",
        )
    )
    real_dir = workspace_root / "src" / "real"
    real_dir.mkdir(parents=True)
    link_dir = workspace_root / "src" / "link"
    try:
        link_dir.symlink_to(real_dir, target_is_directory=True)
    except OSError:
        denied_symlink = None
    else:
        denied_symlink = executor(
            module.ScrephFileAction(
                command="create",
                path="src/link/escape.py",
                file_text="unsafe",
            )
        )

    assert allowed.is_error is False
    assert denied_handoff.is_error is True
    assert denied_handoff.error_code == "write_policy_violation"
    assert "denied by task policy" in denied_handoff.text
    assert denied_outside_allow.is_error is True
    assert denied_outside_allow.error_code == "write_policy_violation"
    assert "outside task allow-list" in denied_outside_allow.text
    assert denied_absolute.is_error is True
    assert denied_absolute.error_code == "write_policy_violation"
    assert "workspace-relative" in denied_absolute.text
    assert denied_parent.error_code == "write_policy_violation"
    assert "parent path segments" in denied_parent.text
    assert denied_git_case_variant.error_code == "write_policy_violation"
    assert denied_screph.error_code == "write_policy_violation"
    assert denied_undo.error_code == "write_policy_violation"
    if denied_symlink is not None:
        assert denied_symlink.error_code == "write_policy_violation"
        assert "symlink or reparse point" in denied_symlink.text
        assert not (real_dir / "escape.py").exists()
    assert not (workspace_root / "screph_agent_handoff" / "attack.txt").exists()
    assert not (workspace_root / "docs" / "attack.txt").exists()


def test_screph_file_executor_views_workspace_image_for_vision_model(monkeypatch):
    module = _import_native_tools_with_fake_openhands(monkeypatch)
    workspace_root = _workspace_temp_dir("test_codegen_native_image")
    image_path = workspace_root / "assets" / "button.png"
    image_path.parent.mkdir(parents=True)
    image_path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        b"\x00\x00\x00\rIHDR"
        b"\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    )
    executor = module.ScrephFileExecutor(workspace_root=workspace_root)

    observation = executor(
        module.ScrephFileAction(command="view", path="assets/button.png")
    )

    assert observation.is_error is False
    assert observation.path == "assets/button.png"
    assert "available for visual inspection" in observation.content[0].text
    assert observation.content[1].image_urls[0].startswith("data:image/png;base64,")


def test_screph_search_executor_finds_workspace_matches_without_rg(monkeypatch):
    module = _import_native_tools_with_fake_openhands(monkeypatch)
    workspace_root = _workspace_temp_dir("test_codegen_native_search")
    (workspace_root / "src").mkdir(parents=True, exist_ok=True)
    (workspace_root / "src" / "app.py").write_text("print('hello')\n", encoding="utf-8")
    (workspace_root / "README.md").write_text("hello docs\n", encoding="utf-8")
    from ide_interaction.codegen.agent_core import workspace_tools

    from ide_interaction.codegen.agent_core import workspace_search
    monkeypatch.setattr(workspace_search.shutil, "which", lambda _name: None)
    executor = module.ScrephSearchExecutor(workspace_root=workspace_root)
    observation = executor(
        module.ScrephSearchAction(
            pattern="hello",
            path="src",
            include="*.py",
            max_results=10,
        )
    )

    assert observation.is_error is False
    assert observation.matches == [
        {"path": "src/app.py", "line": 1, "text": "print('hello')"}
    ]


def test_screph_workspace_executor_lists_tree(monkeypatch):
    module = _import_native_tools_with_fake_openhands(monkeypatch)
    workspace_root = _workspace_temp_dir("test_codegen_native_workspace")
    (workspace_root / "docs").mkdir(parents=True, exist_ok=True)
    (workspace_root / "docs" / "guide.md").write_text("# Guide\n", encoding="utf-8")
    (workspace_root / "src").mkdir(parents=True, exist_ok=True)
    (workspace_root / "src" / "main.py").write_text("print('ok')\n", encoding="utf-8")

    executor = module.ScrephWorkspaceExecutor(workspace_root=workspace_root)
    observation = executor(
        module.ScrephWorkspaceAction(
            command="tree",
            path=".",
            depth=2,
            max_entries=10,
        )
    )

    assert observation.is_error is False
    assert {item["path"] for item in observation.entries} == {
        "docs",
        "docs/guide.md",
        "src",
        "src/main.py",
    }


def test_read_only_tools_do_not_follow_file_or_directory_links(monkeypatch):
    module = _import_native_tools_with_fake_openhands(monkeypatch)
    workspace_root = _workspace_temp_dir("test_codegen_native_read_links")
    external_root = workspace_root.parent / f"external_{uuid.uuid4().hex}"
    external_root.mkdir(parents=True)
    external_file = external_root / "secret.txt"
    external_file.write_text("external-secret", encoding="utf-8")
    file_link = workspace_root / "secret-link.txt"
    directory_link = workspace_root / "external-link"
    try:
        file_link.symlink_to(external_file)
        directory_link.symlink_to(external_root, target_is_directory=True)
    except OSError:
        pytest = __import__("pytest")
        pytest.skip("filesystem links are unavailable on this host")
    from ide_interaction.codegen.agent_core import workspace_tools

    from ide_interaction.codegen.agent_core import workspace_search
    monkeypatch.setattr(workspace_search.shutil, "which", lambda _name: None)
    file_observation = module.ScrephFileExecutor(workspace_root=workspace_root)(
        module.ScrephFileAction(command="view", path="secret-link.txt")
    )
    search_observation = module.ScrephSearchExecutor(workspace_root=workspace_root)(
        module.ScrephSearchAction(
            pattern="external-secret",
            path=".",
            max_results=10,
        )
    )
    tree_observation = module.ScrephWorkspaceExecutor(workspace_root=workspace_root)(
        module.ScrephWorkspaceAction(
            command="tree",
            path=".",
            depth=3,
            max_entries=20,
        )
    )

    assert file_observation.is_error is True
    assert "symlink or reparse point" in file_observation.text
    assert search_observation.is_error is False
    assert search_observation.matches == []
    assert tree_observation.is_error is False
    assert tree_observation.entries == []


def test_screph_command_executor_uses_owned_powershell_process(monkeypatch):
    module = _import_native_tools_with_fake_openhands(monkeypatch)
    workspace_root = _workspace_temp_dir("test_codegen_native_command")

    executor = module.ScrephCommandExecutor(workspace_root=workspace_root)
    observation = executor(
        module.ScrephCommandAction(
            command="Write-Output ok",
            cwd=".",
            timeout_seconds=5,
        )
    )

    assert observation.is_error is False
    assert observation.shell == "powershell"
    assert observation.exit_code == 0
    assert "ok" in observation.stdout


def test_undo_preserves_external_edit_after_create_and_replace(monkeypatch, tmp_path):
    module = _import_native_tools_with_fake_openhands(monkeypatch)
    executor = module.ScrephFileExecutor(workspace_root=tmp_path)
    action = module.ScrephFileAction
    for command in ("create", "str_replace"):
        path = tmp_path / (command + ".py")
        if command == "str_replace":
            path.write_text("before", encoding="utf-8")
        result = executor(
            action(
                command=command,
                path=path.name,
                file_text="after",
                old_str="before",
                new_str="after",
            )
        )
        assert not result.is_error
        path.write_text("external", encoding="utf-8")
        result = executor(action(command="undo_edit", path=path.name))
        assert result.is_error
        assert result.error_code == "workspace_edit_conflict"
        assert path.read_text(encoding="utf-8") == "external"
        path.write_text("after", encoding="utf-8")
        assert not executor(action(command="undo_edit", path=path.name)).is_error
        assert path.exists() == (command == "str_replace")
