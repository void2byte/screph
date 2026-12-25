import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from ide_interaction.codegen.agent_core import (
    CodegenChatRequest,
    CodegenOpenDocumentContext,
    CodegenUnsavedBufferContext,
)
from ide_interaction.codegen.agent_core.openhands_backend import (
    OpenHandsCodegenChatBackend,
)
from ide_interaction.codegen.agent_core.staged_artifacts import (
    StagedArtifactLimitError,
    StagedArtifactLimits,
    StagedArtifactManager,
)


def test_staged_artifacts_are_request_scoped_bounded_and_cleaned(tmp_path):
    workspace = tmp_path / "workspace"
    source = tmp_path / "attachment.txt"
    source.write_text("12345", encoding="utf-8")
    limits = StagedArtifactLimits(
        max_attachment_bytes=5,
        max_attachments_total_bytes=5,
        max_retained_turns=2,
        max_age_seconds=10,
    )
    old = StagedArtifactManager(
        workspace_root=workspace,
        turn_id="old-turn",
        limits=limits,
    )
    old_stamp = time.time() - 60
    os.utime(old.turn_root, (old_stamp, old_stamp))

    current = StagedArtifactManager(
        workspace_root=workspace,
        turn_id="current-turn",
        limits=limits,
    )
    staged = current.stage_attachment(source, index=1)

    assert current.workspace_relative(staged) == (
        ".screph_openhands/staged/current-turn/attachments/01_attachment.txt"
    )
    assert staged.read_text(encoding="utf-8") == "12345"
    assert not old.turn_root.exists()

    too_large = tmp_path / "too-large.txt"
    too_large.write_text("123456", encoding="utf-8")
    with pytest.raises(StagedArtifactLimitError, match="exceeds 5 bytes"):
        current.stage_attachment(too_large, index=1)


def test_diagnostics_stage_only_declared_files_and_redact_secrets(tmp_path):
    workspace = tmp_path / "workspace"
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "report.txt").write_text(
        "Authorization: Bearer abcdef\napi_key=secret-value\nsk-1234567890abcdef",
        encoding="utf-8",
    )
    (bundle / "undeclared.txt").write_text("must not copy", encoding="utf-8")
    manager = StagedArtifactManager(
        workspace_root=workspace,
        turn_id="diagnostics-turn",
    )

    target, files = manager.stage_diagnostics_bundle(
        bundle_dir=bundle,
        files=("report.txt",),
        bundle_name="runtime-bundle",
    )

    assert [path.name for path in files] == ["report.txt"]
    assert not (target / "undeclared.txt").exists()
    staged_text = files[0].read_text(encoding="utf-8")
    assert "abcdef" not in staged_text
    assert "secret-value" not in staged_text
    assert "sk-1234567890abcdef" not in staged_text
    assert staged_text.count("[REDACTED]") == 3


def test_dirty_monaco_buffer_is_workspace_readable_for_openhands(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    backend = OpenHandsCodegenChatBackend(
        project_json=None,
        output_dir=None,
        settings_manager=object(),
    )
    request = CodegenChatRequest(
        system_prompt="sys",
        user_message="inspect unsaved buffer",
        workspace_root=workspace,
        unsaved_buffer=CodegenUnsavedBufferContext(
            document_id="doc-1",
            file_path=str(workspace / "main.py"),
            dirty=True,
            current_text="print('unsaved')\n",
            saved_text="print('saved')\n",
        ),
    )

    prepared = backend._prepare_workspace_request(
        request,
        SimpleNamespace(
            workspace_root=workspace,
            staging_root=workspace / ".screph_openhands" / "staged",
        ),
    )

    assert prepared.unsaved_buffer is not None
    access_path = str(prepared.unsaved_buffer.workspace_access_path or "")
    assert access_path.endswith(f"/{request.turn_id}/unsaved/active_main.py")
    assert (workspace / Path(access_path)).read_text(encoding="utf-8") == (
        "print('unsaved')\n"
    )
    message = backend._compose_workspace_message(prepared)
    assert f"unsaved_buffer_workspace_path: {access_path}" in message


def test_all_dirty_monaco_tabs_are_staged_with_distinct_paths(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    backend = OpenHandsCodegenChatBackend(
        project_json=None,
        output_dir=None,
        settings_manager=object(),
    )
    request = CodegenChatRequest(
        system_prompt="sys",
        user_message="inspect open tabs",
        workspace_root=workspace,
        open_documents=(
            CodegenOpenDocumentContext(
                document_id="doc-main",
                file_path=str(workspace / "main.py"),
                dirty=True,
                active=True,
                current_text="main dirty",
            ),
            CodegenOpenDocumentContext(
                document_id="doc-other",
                file_path=str(workspace / "nested" / "main.py"),
                dirty=True,
                active=False,
                current_text="other dirty",
            ),
        ),
    )

    prepared = backend._prepare_workspace_request(
        request,
        SimpleNamespace(
            workspace_root=workspace,
            staging_root=workspace / ".screph_openhands" / "staged",
        ),
    )

    access_paths = [
        str(item.workspace_access_path or "")
        for item in prepared.open_documents
    ]
    assert len(set(access_paths)) == 2
    assert all(path for path in access_paths)
    assert (workspace / access_paths[0]).read_text(encoding="utf-8") == "main dirty"
    assert (workspace / access_paths[1]).read_text(encoding="utf-8") == "other dirty"
    guards = backend._dirty_buffer_write_guards(
        prepared,
        SimpleNamespace(workspace_root=workspace),
    )
    assert {item["workspace_path"] for item in guards} == {
        "main.py",
        "nested/main.py",
    }
