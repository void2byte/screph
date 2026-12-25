from pathlib import Path
from types import SimpleNamespace

from ide_interaction.codegen.agent_core import (
    build_attachment_contexts,
    build_diagnostics_bundle_context,
    build_current_file_context,
    build_runtime_debug_context,
    build_selection_context,
    build_unsaved_buffer_context,
)


def test_build_request_context_adapters_extract_current_file_selection_and_unsaved_buffer(tmp_path):
    file_path = tmp_path / "main.py"
    snapshot = SimpleNamespace(
        document_id="doc-42",
        file_path=str(file_path),
        uri="file:///tmp/main.py",
        language="python",
        dirty=True,
        saved_text="print('saved')",
        current_text="print('current')",
        selection=SimpleNamespace(start=1, end=6, selected_text="rint("),
    )

    current_file = build_current_file_context(
        active_snapshot=snapshot,
        fallback_file_path=None,
    )
    selection = build_selection_context(
        active_snapshot=snapshot,
        selected_code="fallback-selection",
    )
    unsaved_buffer = build_unsaved_buffer_context(
        active_snapshot=snapshot,
        fallback_file_path=None,
        current_code="fallback-current",
    )

    assert current_file is not None
    assert current_file.file_path == str(file_path)
    assert current_file.language == "python"
    assert current_file.exists_on_disk is False
    assert selection is not None
    assert selection.start == 1
    assert selection.end == 6
    assert selection.selected_text == "rint("
    assert unsaved_buffer is not None
    assert unsaved_buffer.document_id == "doc-42"
    assert unsaved_buffer.dirty is True
    assert unsaved_buffer.current_text == "print('current')"
    assert unsaved_buffer.saved_text == "print('saved')"


def test_build_unsaved_buffer_context_falls_back_to_current_code_without_snapshot():
    buffer = build_unsaved_buffer_context(
        active_snapshot=None,
        fallback_file_path=str(Path("main.py")),
        current_code="print('x')",
    )

    assert buffer is not None
    assert buffer.file_path == "main.py"
    assert buffer.current_text == "print('x')"
    assert buffer.saved_text == ""
    assert buffer.dirty is False


def test_build_runtime_debug_context_maps_summary_and_clips_log_tail():
    class _Manager:
        def collect_active_debug_context(self, *, max_log_chars=4000):
            return {
                "runner_id": "python_runner",
                "display_name": "Python",
                "path": "script.py",
                "log_path": "runtime.log",
                "is_running": False,
                "log_tail": "x" * 20,
            }

    context = build_runtime_debug_context(
        manager=_Manager(),
        summary={
            "state": "error",
            "current_step": "step-1",
            "last_warning": "warn",
            "last_error": "boom",
            "error_count": 3,
            "duration_s": 12.4,
        },
        max_log_chars=10,
    )

    assert context is not None
    assert context.runner_id == "python_runner"
    assert context.display_name == "Python"
    assert context.script_path == "script.py"
    assert context.log_path == "runtime.log"
    assert context.is_running is False
    assert context.state == "error"
    assert context.current_step == "step-1"
    assert context.last_warning == "warn"
    assert context.last_error == "boom"
    assert context.error_count == 3
    assert context.duration_s == 12.4
    assert context.log_tail == ("x" * 10) + "\n..."


def test_build_diagnostics_bundle_context_maps_report_summary_and_files():
    class _Manager:
        def load_diagnostics_bundle(self, bundle_dir):
            return {
                "bundle_dir": str(bundle_dir),
                "bundle_name": "bundle-1",
                "report": {
                    "created_at": "2026-04-22T10:00:00Z",
                    "script_path": "script.py",
                    "log_path": "runtime.log",
                    "summary": {
                        "state": "error",
                        "current_step": "step-2",
                        "last_error": "boom",
                    },
                },
                "summary_text": "y" * 20,
                "files": ["report.json", "summary.txt", "runtime.log"],
            }

    context = build_diagnostics_bundle_context(
        manager=_Manager(),
        bundle_path=Path("bundle"),
        max_summary_chars=12,
    )

    assert context is not None
    assert context.bundle_name == "bundle-1"
    assert context.created_at == "2026-04-22T10:00:00Z"
    assert context.script_path == "script.py"
    assert context.log_path == "runtime.log"
    assert context.state == "error"
    assert context.current_step == "step-2"
    assert context.last_error == "boom"
    assert context.summary_text == ("y" * 12) + "\n..."
    assert context.files == ("report.json", "summary.txt", "runtime.log")


def test_build_attachment_contexts_include_relative_and_stale_flags(tmp_path):
    workspace_root = tmp_path / "workspace"
    workspace_root.mkdir()
    inside = workspace_root / "notes.txt"
    inside.write_text("hello world", encoding="utf-8")
    outside = tmp_path / "external.bin"
    outside.write_bytes(b"\x00\x01")

    contexts = build_attachment_contexts(
        attachment_paths=(inside, outside),
        workspace_root=workspace_root,
        stale_paths=(outside,),
        max_preview_chars=5,
    )

    assert len(contexts) == 2
    assert contexts[0].name == "notes.txt"
    assert contexts[0].relative_path == "notes.txt"
    assert contexts[0].exists_on_disk is True
    assert contexts[0].is_text is True
    assert contexts[0].stale is False
    assert contexts[0].preview_text == "hello\n..."
    assert contexts[1].name == "external.bin"
    assert contexts[1].relative_path is None
    assert contexts[1].exists_on_disk is True
    assert contexts[1].is_text is False
    assert contexts[1].stale is True
    assert contexts[1].preview_text == ""
