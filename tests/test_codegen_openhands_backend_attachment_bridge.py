from pathlib import Path
from types import SimpleNamespace

from ide_interaction.codegen.agent_core import (
    CodegenAttachmentContext,
    CodegenChatRequest,
)
from ide_interaction.codegen.agent_core.openhands_backend import OpenHandsCodegenChatBackend

_SETTINGS_MANAGER = object()


def test_prepare_workspace_request_rewrites_attachment_paths_to_workspace_access(tmp_path):
    backend = OpenHandsCodegenChatBackend(
        project_json=None,
        output_dir=None,
        settings_manager=_SETTINGS_MANAGER,
    )
    workspace_root = tmp_path / "workspace"
    workspace_root.mkdir(parents=True, exist_ok=True)
    external_file = tmp_path / "external.txt"
    external_file.write_text("hello", encoding="utf-8")

    request = CodegenChatRequest(
        system_prompt="sys",
        user_message="user",
        workspace_root=workspace_root,
        attachment_paths=(external_file,),
        attachment_contexts=(
            CodegenAttachmentContext(
                path=str(external_file),
                name="external.txt",
                exists_on_disk=True,
                is_text=True,
                size_bytes=5,
                preview_text="hello",
            ),
        ),
        preferred_backend="openhands",
    )

    prepared = backend._prepare_workspace_request(
        request,
        SimpleNamespace(
            workspace_root=workspace_root,
            staging_root=workspace_root / ".screph_openhands" / "staged",
        ),
    )

    assert prepared is not request
    expected_path = Path(
        f".screph_openhands/staged/{request.turn_id}/attachments/01_external.txt"
    )
    assert prepared.attachment_paths == (expected_path,)
    assert prepared.attachment_contexts[0].workspace_access_path == expected_path.as_posix()
    assert prepared.attachment_contexts[0].access_mode == "staged_copy"


def test_prepare_workspace_request_deduplicates_workspace_attachment_paths(tmp_path):
    backend = OpenHandsCodegenChatBackend(
        project_json=None,
        output_dir=None,
        settings_manager=_SETTINGS_MANAGER,
    )
    workspace_root = tmp_path / "workspace"
    workspace_root.mkdir(parents=True, exist_ok=True)
    shared_path = ".screph_openhands/staged/turn/attachments/01_shared.txt"

    request = CodegenChatRequest(
        system_prompt="sys",
        user_message="user",
        workspace_root=workspace_root,
        attachment_paths=(Path(shared_path), Path(shared_path)),
        attachment_contexts=(
            CodegenAttachmentContext(
                path=str(workspace_root / "a.txt"),
                name="a.txt",
                workspace_access_path=shared_path,
                access_mode="staged_copy",
            ),
            CodegenAttachmentContext(
                path=str(workspace_root / "b.txt"),
                name="b.txt",
                workspace_access_path=shared_path,
                access_mode="staged_copy",
            ),
        ),
        preferred_backend="openhands",
    )

    backend._stage_attachment_contexts = lambda request, runtime_paths: request.attachment_contexts

    prepared = backend._prepare_workspace_request(
        request,
        SimpleNamespace(
            workspace_root=workspace_root,
            staging_root=workspace_root / ".screph_openhands" / "staged",
        ),
    )

    assert prepared.attachment_paths == (Path(shared_path),)
