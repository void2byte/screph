"""Real file-tool -> request-journal regressions; no SDK, network or model calls."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from ide_interaction.codegen.agent_core import workspace_recovery, workspace_tools
from ide_interaction.codegen.agent_core.workspace_recovery import WorkspaceChangeJournal
from ide_interaction.codegen.agent_core.workspace_tools import WorkspaceToolService


def _record(journal, result):
    payload = json.loads(json.dumps(result.data))
    journal.record_observation(
        tool_name="screph_file",
        observation=SimpleNamespace(is_error=result.is_error, **payload),
    )
    return result


def _prepare(tmp_path, command, newline="\r\n"):
    path = tmp_path / "main.py"
    before = f"agent=0{newline}user=0{newline}# ёж{newline}"
    request = {"tool": "file", "command": command, "path": path.name}
    if command == "create":
        after = before.replace("agent=0", "agent=1")
        request["file_text"] = after
        original = None
    else:
        original = before.encode("utf-8")
        path.write_bytes(original)
        if command == "str_replace":
            after = before.replace("agent=0", "agent=1")
            request.update(old_str="agent=0", new_str="agent=1")
        else:
            after = "extra=1" + newline + before
            request.update(insert_line=0, new_str="extra=1" + newline)
    return path, request, original, after.encode("utf-8")


@pytest.mark.parametrize("command", ["create", "str_replace", "insert"])
@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_exact_tool_and_request_rollback(tmp_path, command, newline):
    path, request, original, after = _prepare(tmp_path, command, newline)
    service = WorkspaceToolService(workspace_root=tmp_path)
    journal = WorkspaceChangeJournal(tmp_path)
    result = _record(journal, service.execute(request))
    assert not result.is_error
    assert result.data["mutation_applied"] is True
    assert path.read_bytes() == after
    rollback = journal.rollback()
    assert rollback.success and rollback.restored_paths == (str(path),)
    assert (path.read_bytes() if path.exists() else None) == original


@pytest.mark.parametrize("command", ["create", "str_replace", "insert"])
def test_external_edit_between_real_actions_is_a_per_file_conflict(tmp_path, command):
    path, request, _original, after = _prepare(tmp_path, command)
    service = WorkspaceToolService(workspace_root=tmp_path)
    journal = WorkspaceChangeJournal(tmp_path)
    assert not _record(journal, service.execute(request)).is_error
    path.write_bytes(after.replace(b"user=0", b"user=1"))
    second = service.execute({"tool": "file", "command": "insert", "path": path.name,
                              "insert_line": 0, "new_str": "second=1\r\n"})
    assert not _record(journal, second).is_error
    expected = path.read_bytes()
    assert b"user=1" in expected
    assert journal.applied_payload()[0]["change_status"] == "history_conflict"
    assert not _record(journal, service.execute({
        "tool": "file", "command": "create", "path": "independent.py", "file_text": "safe",
    })).is_error
    rollback = journal.rollback()
    assert not rollback.success and rollback.conflicts == (str(path),)
    assert path.read_bytes() == expected
    assert not (tmp_path / "independent.py").exists()
    assert journal.rollback_payload(rollback)[0]["change_status"] == "rollback_conflict"


@pytest.mark.parametrize("command", ["create", "str_replace", "insert"])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_external_newline_only_change_after_last_action_blocks_rollback(tmp_path, command, newline):
    path, request, _original, after = _prepare(tmp_path, command, newline)
    service = WorkspaceToolService(workspace_root=tmp_path)
    journal = WorkspaceChangeJournal(tmp_path)
    assert not _record(journal, service.execute(request)).is_error
    external = after.replace(b"\r\n", b"\n") if newline == "\r\n" else after.replace(b"\n", b"\r\n")
    assert external != after
    path.write_bytes(external)
    rollback = journal.rollback()
    assert not rollback.success and rollback.conflicts == (str(path),)
    assert path.read_bytes() == external


@pytest.mark.parametrize("command", ["create", "str_replace", "insert"])
@pytest.mark.parametrize("stage", ["before", "after"])
def test_commit_receipt_survives_failure_and_controls_recovery(tmp_path, monkeypatch, command, stage):
    path, request, original, after = _prepare(tmp_path, command)
    service = WorkspaceToolService(workspace_root=tmp_path)
    journal = WorkspaceChangeJournal(tmp_path)

    def fail(*args, **kwargs):
        raise PermissionError("injected " + stage + " publication")

    with monkeypatch.context() as patch:
        if stage == "before":
            patch.setattr(workspace_tools.os, "link" if command == "create" else "replace", fail)
        else:
            patch.setattr(service, "_push_undo", fail)
        result = _record(journal, service.execute(request))
    assert result.is_error
    assert result.data["mutation_applied"] is (stage == "after")
    assert len(journal.changes()) == (1 if stage == "after" else 0)
    assert (path.read_bytes() if path.exists() else None) == (after if stage == "after" else original)
    if stage == "after":
        assert result.error_code == "workspace_post_commit_failed"
        assert result.data["new_content"].encode("utf-8") == after
        assert result.data["old_content"] == (original.decode("utf-8") if original is not None else None)
        unavailable = service.execute({"tool": "file", "command": "undo_edit", "path": path.name})
        assert unavailable.is_error and unavailable.data["mutation_applied"] is False
    rollback = journal.rollback()
    assert rollback.success
    assert len(rollback.restored_paths) == (1 if stage == "after" else 0)
    assert (path.read_bytes() if path.exists() else None) == original


@pytest.mark.parametrize("command", ["create", "str_replace", "insert"])
def test_writer_failure_after_native_publication_is_not_misreported_as_no_write(tmp_path, monkeypatch, command):
    path, request, original, _after = _prepare(tmp_path, command)
    service = WorkspaceToolService(workspace_root=tmp_path)
    journal = WorkspaceChangeJournal(tmp_path)
    real_write = workspace_tools._write_text

    def fail_after_write(*args, **kwargs):
        real_write(*args, **kwargs)
        assert kwargs["publication"].applied
        raise OSError("injected post-publication failure")

    with monkeypatch.context() as patch:
        patch.setattr(workspace_tools, "_write_text", fail_after_write)
        result = _record(journal, service.execute(request))
    assert result.is_error and result.data["mutation_applied"]
    assert journal.rollback().success
    assert (path.read_bytes() if path.exists() else None) == original


@pytest.mark.parametrize("command", ["create", "str_replace"])
@pytest.mark.parametrize("stage", ["success", "before", "after"])
def test_undo_edit_has_exact_receipt_for_write_and_delete(tmp_path, monkeypatch, command, stage):
    path, request, original, before_undo = _prepare(tmp_path, command)
    service = WorkspaceToolService(workspace_root=tmp_path)
    assert not service.execute(request).is_error
    # The journal sees this undo as its first action, as a fresh request would.
    journal = WorkspaceChangeJournal(tmp_path)
    real_unlink = Path.unlink

    def fail_replace(*args, **kwargs):
        raise PermissionError("injected before undo publication")

    def fail_target_unlink(target, *args, **kwargs):
        if target == path:
            raise PermissionError("injected before undo delete")
        return real_unlink(target, *args, **kwargs)

    class FailingPop(list):
        def pop(self, *args):
            super().pop(*args)
            raise OSError("injected after undo publication")

    with monkeypatch.context() as patch:
        if stage == "before":
            if command == "create":
                patch.setattr(Path, "unlink", fail_target_unlink)
            else:
                patch.setattr(workspace_tools.os, "replace", fail_replace)
        elif stage == "after":
            service._undo_stack[str(path)] = FailingPop(service._undo_stack[str(path)])
        result = _record(journal, service.execute({"tool": "file", "command": "undo_edit", "path": path.name}))
    assert result.is_error is (stage != "success")
    assert result.data["mutation_applied"] is (stage != "before")
    assert (path.read_bytes() if path.exists() else None) == (before_undo if stage == "before" else original)
    if stage != "before":
        assert result.data["old_content"].encode("utf-8") == before_undo
        assert result.data["new_content"] == (original.decode("utf-8") if original is not None else None)
    rollback = journal.rollback()
    assert rollback.success
    assert path.read_bytes() == before_undo


def test_history_conflict_is_sticky_even_when_net_content_returns_to_start(tmp_path):
    path = tmp_path / "main.py"
    path.write_bytes(b"original")
    service = WorkspaceToolService(workspace_root=tmp_path)
    journal = WorkspaceChangeJournal(tmp_path)
    assert not _record(journal, service.execute({"tool": "file", "command": "str_replace",
        "path": path.name, "old_str": "original", "new_str": "first"})).is_error
    path.write_bytes(b"external")
    assert not _record(journal, service.execute({"tool": "file", "command": "str_replace",
        "path": path.name, "old_str": "external", "new_str": "original"})).is_error
    assert len(journal.changes()) == 1
    assert journal.changes()[0].history_conflict
    assert journal.applied_payload()[0]["change_status"] == "history_conflict"
    assert not journal.rollback().success
    assert path.read_bytes() == b"original"


def test_deletion_between_creates_is_an_existence_discontinuity(tmp_path):
    service = WorkspaceToolService(workspace_root=tmp_path)
    journal = WorkspaceChangeJournal(tmp_path)
    request = {"tool": "file", "command": "create", "path": "main.py", "file_text": "same"}
    assert not _record(journal, service.execute(request)).is_error
    path = tmp_path / "main.py"
    path.unlink()
    assert not _record(journal, service.execute(request)).is_error
    assert not journal.rollback().success
    assert path.read_bytes() == b"same"


def test_create_does_not_overwrite_destination_appearing_at_publication(tmp_path, monkeypatch):
    path, request, _original, _after = _prepare(tmp_path, "create")
    service = WorkspaceToolService(workspace_root=tmp_path)
    journal = WorkspaceChangeJournal(tmp_path)
    real_link = workspace_tools.os.link

    def racing_link(source, destination):
        Path(destination).write_bytes(b"external")
        return real_link(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(workspace_tools.os, "link", racing_link)
        result = _record(journal, service.execute(request))
    assert result.is_error and not result.data["mutation_applied"]
    assert not journal.changes()
    assert journal.rollback().success
    assert path.read_bytes() == b"external"


def _sharing_denial(code=32):
    error = PermissionError("injected Windows sharing denial")
    error.winerror = code
    return error


@pytest.mark.skipif(os.name != "nt", reason="Windows sharing-denial retry policy")
@pytest.mark.parametrize("code", [32, 33])
@pytest.mark.parametrize("operation", ["replace", "cleanup"])
def test_atomic_writer_retries_original_staged_file_without_losing_journal(tmp_path, monkeypatch, operation, code):
    path, request, original, after = _prepare(tmp_path, "create" if operation == "cleanup" else "str_replace")
    service = WorkspaceToolService(workspace_root=tmp_path)
    journal = WorkspaceChangeJournal(tmp_path)
    real_replace, real_unlink = workspace_tools.os.replace, Path.unlink
    attempts = []

    def flaky(source, destination=None):
        source = Path(source)
        item = source.lstat()
        attempts.append((source, item.st_dev, item.st_ino))
        if len(attempts) < 3:
            raise _sharing_denial(code)
        return real_replace(source, destination) if operation == "replace" else real_unlink(source)

    with monkeypatch.context() as patch:
        if operation == "replace":
            patch.setattr(workspace_tools.os, "replace", flaky)
        else:
            patch.setattr(Path, "unlink", flaky)
        result = _record(journal, service.execute(request))
    assert not result.is_error and result.data["mutation_applied"]
    assert len(attempts) == 3 and len(set(attempts)) == 1
    assert not list(tmp_path.glob(".*.tmp")) and path.read_bytes() == after
    assert journal.rollback().success
    assert (path.read_bytes() if path.exists() else None) == original


@pytest.mark.skipif(os.name != "nt", reason="Windows sharing-denial retry policy")
def test_permanent_staged_cleanup_failure_preserves_committed_mutation_receipt(tmp_path, monkeypatch):
    path, request, _original, after = _prepare(tmp_path, "create")
    journal = WorkspaceChangeJournal(tmp_path)
    attempts = []

    def denied(temporary, *args, **kwargs):
        attempts.append(temporary)
        raise _sharing_denial()

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", denied)
        result = _record(journal, WorkspaceToolService(workspace_root=tmp_path).execute(request))
    assert 1 < len(attempts) <= 11
    assert result.is_error and result.error_code == "workspace_post_commit_failed"
    assert result.data["mutation_applied"] and path.read_bytes() == after
    assert len(journal.changes()) == 1 and len(list(tmp_path.glob(".*.tmp"))) == 1
    assert journal.rollback().success and not path.exists()


@pytest.mark.parametrize("code", [None, 5])
def test_atomic_writer_does_not_retry_unrelated_permission_failure(tmp_path, monkeypatch, code):
    path, request, original, _after = _prepare(tmp_path, "str_replace")
    attempts = []

    def denied(*args):
        attempts.append(args)
        raise _sharing_denial(code)

    monkeypatch.setattr(workspace_tools.os, "replace", denied)
    result = WorkspaceToolService(workspace_root=tmp_path).execute(request)
    assert result.is_error and not result.data["mutation_applied"]
    assert len(attempts) == 1 and path.read_bytes() == original
    assert not list(tmp_path.glob(".*.tmp"))


@pytest.mark.skipif(os.name != "nt", reason="Windows sharing-denial retry policy")
def test_atomic_retry_rechecks_destination_before_replacing(tmp_path, monkeypatch):
    path, request, _original, _after = _prepare(tmp_path, "str_replace")
    attempts = []

    def racing_replace(*args):
        attempts.append(args)
        path.write_bytes(b"external")
        raise _sharing_denial()

    monkeypatch.setattr(workspace_tools.os, "replace", racing_replace)
    result = WorkspaceToolService(workspace_root=tmp_path).execute(request)
    assert result.error_code == "workspace_edit_conflict" and not result.data["mutation_applied"]
    assert len(attempts) == 1 and path.read_bytes() == b"external"
    assert not list(tmp_path.glob(".*.tmp"))


@pytest.mark.skipif(os.name != "nt", reason="Windows sharing-denial retry policy")
def test_atomic_retry_never_publishes_or_removes_replaced_staging_file(tmp_path, monkeypatch):
    path, request, original, _after = _prepare(tmp_path, "str_replace")
    real_replace = workspace_tools.os.replace
    attempts = []

    def racing_replace(source, destination):
        attempts.append(Path(source))
        real_replace(source, tmp_path / "original-stage")
        Path(source).write_bytes(b"foreign staged content")
        raise _sharing_denial()

    monkeypatch.setattr(workspace_tools.os, "replace", racing_replace)
    result = WorkspaceToolService(workspace_root=tmp_path).execute(request)
    assert result.error_code == "workspace_edit_conflict" and not result.data["mutation_applied"]
    assert len(attempts) == 1 and path.read_bytes() == original
    assert attempts[0].read_bytes() == b"foreign staged content"


@pytest.mark.parametrize("command", ["str_replace", "insert"])
def test_external_write_during_staging_is_not_overwritten(tmp_path, monkeypatch, command):
    path, request, _original, _after = _prepare(tmp_path, command)
    service = WorkspaceToolService(workspace_root=tmp_path)
    journal = WorkspaceChangeJournal(tmp_path)
    real_fsync = workspace_tools.os.fsync

    def racing_fsync(fd):
        real_fsync(fd)
        path.write_bytes(b"external")

    with monkeypatch.context() as patch:
        patch.setattr(workspace_tools.os, "fsync", racing_fsync)
        result = _record(journal, service.execute(request))
    assert result.is_error and result.error_code == "workspace_edit_conflict"
    assert not result.data["mutation_applied"] and not journal.changes()
    assert path.read_bytes() == b"external"


def test_invalid_external_utf8_is_a_byte_conflict_not_replacement_text(tmp_path):
    path, request, _original, after = _prepare(tmp_path, "str_replace")
    service = WorkspaceToolService(workspace_root=tmp_path)
    journal = WorkspaceChangeJournal(tmp_path)
    assert not _record(journal, service.execute(request)).is_error
    external = bytes([255]) + after[1:]
    path.write_bytes(external)
    rollback = journal.rollback()
    assert not rollback.success and rollback.conflicts == (str(path),)
    assert path.read_bytes() == external


def test_dirty_editor_still_blocks_request_rollback(tmp_path):
    from ide_interaction.codegen.editor_documents import DocumentStore

    path, request, _original, after = _prepare(tmp_path, "str_replace")
    service = WorkspaceToolService(workspace_root=tmp_path)
    journal = WorkspaceChangeJournal(tmp_path)
    assert not _record(journal, service.execute(request)).is_error
    store = DocumentStore()
    store.open_document(after.decode("utf-8"), file_path=path, clean=True)
    store.update_active_text("unsaved user edit")
    rollback = journal.rollback()
    assert not rollback.success and rollback.conflicts == (str(path),)
    assert path.read_bytes() == after and store.active_text() == "unsaved user edit"


@pytest.mark.parametrize("command", ["create", "str_replace", "insert"])
def test_cancelled_mutation_does_not_publish(tmp_path, command):
    path, request, original, _after = _prepare(tmp_path, command)
    service = WorkspaceToolService(workspace_root=tmp_path, should_stop=lambda: True)
    journal = WorkspaceChangeJournal(tmp_path)
    result = _record(journal, service.execute(request))
    assert result.is_error and not result.data["mutation_applied"]
    assert not journal.changes()
    assert (path.read_bytes() if path.exists() else None) == original


@pytest.mark.parametrize("command", ["create", "str_replace"])
@pytest.mark.parametrize("external_state", ["missing", "directory"])
def test_undo_preserves_missing_or_replaced_file_as_a_conflict(tmp_path, command, external_state):
    path, request, _original, _after = _prepare(tmp_path, command)
    service = WorkspaceToolService(workspace_root=tmp_path)
    journal = WorkspaceChangeJournal(tmp_path)
    assert not _record(journal, service.execute(request)).is_error
    path.unlink()
    if external_state == "directory":
        path.mkdir()
    result = _record(journal, service.execute({"tool": "file", "command": "undo_edit", "path": path.name}))
    assert result.is_error and result.error_code == "workspace_edit_conflict"
    assert result.data["mutation_applied"] is False
    rollback = journal.rollback()
    assert not rollback.success and rollback.conflicts == (str(path),)
    assert path.exists() is (external_state == "directory")
    assert not path.is_file()


@pytest.mark.parametrize("file_text", ["nul" + chr(0), "too large", chr(0xd800)])
def test_unrecoverable_text_is_rejected_before_publication(tmp_path, monkeypatch, file_text):
    monkeypatch.setattr(workspace_tools, "MAX_TEXT_FILE_BYTES", 8)
    service = WorkspaceToolService(workspace_root=tmp_path)
    journal = WorkspaceChangeJournal(tmp_path)
    result = _record(journal, service.execute({"tool": "file", "command": "create", "path": "main.py", "file_text": file_text}))
    assert result.is_error and result.data["mutation_applied"] is False
    assert not (tmp_path / "main.py").exists()
    assert not journal.changes()


@pytest.mark.parametrize("external", ["content", "same-bytes-replacement", "resolved-path"])
def test_request_rollback_rechecks_target_after_fsync(tmp_path, monkeypatch, external):
    path, request, _before, after = _prepare(tmp_path, "str_replace")
    journal = WorkspaceChangeJournal(tmp_path)
    assert not _record(journal, WorkspaceToolService(workspace_root=tmp_path).execute(request)).is_error
    foreign = tmp_path / "foreign.py"
    foreign.write_bytes(b"unrelated foreign file")
    real_fsync = workspace_recovery.os.fsync
    resolve = journal._resolve_path
    redirected = False

    def racing_fsync(fd):
        nonlocal redirected
        real_fsync(fd)
        if external == "content":
            path.write_bytes(b"external user edit")
        elif external == "same-bytes-replacement":
            foreign.write_bytes(after)
            foreign.replace(path)
        else:
            # A safe synthetic remapping exercises containment invalidation
            # without creating links or touching anything outside this fixture.
            redirected = True

    monkeypatch.setattr(workspace_recovery.os, "fsync", racing_fsync)
    monkeypatch.setattr(journal, "_resolve_path", lambda raw: foreign if redirected else resolve(raw))
    rollback = journal.rollback()
    assert not rollback.success and rollback.conflicts == (str(path),) and not rollback.errors
    assert path.read_bytes() == (b"external user edit" if external == "content" else after)
    if external == "resolved-path":
        assert foreign.read_bytes() == b"unrelated foreign file"
    assert not list(tmp_path.glob(".main.py.*.tmp"))


@pytest.mark.parametrize("stage", ["fsync", "native-publication"])
def test_request_rollback_never_overwrites_externally_recreated_absent_target(tmp_path, monkeypatch, stage):
    path = tmp_path / "main.py"
    journal = WorkspaceChangeJournal(tmp_path)
    journal.record_observation(tool_name="screph_file", observation=SimpleNamespace(
        mutation_applied=True, command="undo_edit", path=path.name,
        prev_exist=True, old_content="original text", new_content=None))
    real_operation = workspace_recovery.os.fsync if stage == "fsync" else workspace_recovery.os.link

    def racing_operation(*args, **kwargs):
        if stage == "fsync":
            result = real_operation(*args, **kwargs)
            path.write_bytes(b"externally recreated file")
            return result
        path.write_bytes(b"externally recreated file")
        return real_operation(*args, **kwargs)

    monkeypatch.setattr(workspace_recovery.os, "fsync" if stage == "fsync" else "link", racing_operation)
    rollback = journal.rollback()
    assert not rollback.success and rollback.conflicts == (str(path),) and not rollback.errors
    assert path.read_bytes() == b"externally recreated file"
    assert not list(tmp_path.glob(".main.py.*.tmp"))


def test_request_rollback_preserves_foreign_replacement_of_staging_file(tmp_path, monkeypatch):
    path, request, _before, after = _prepare(tmp_path, "str_replace")
    journal = WorkspaceChangeJournal(tmp_path)
    assert not _record(journal, WorkspaceToolService(workspace_root=tmp_path).execute(request)).is_error
    matches = journal._matches_after_state
    calls = 0

    def replace_staging(change):
        nonlocal calls
        calls += 1
        if calls == 2:
            staged, = tmp_path.glob(".main.py.*.tmp")
            staged.rename(tmp_path / "original-rollback-stage")
            staged.write_bytes(b"foreign staging file")
        return matches(change)

    monkeypatch.setattr(journal, "_matches_after_state", replace_staging)
    rollback = journal.rollback()
    assert not rollback.success and rollback.conflicts == (str(path),) and not rollback.errors
    assert path.read_bytes() == after
    staged, = tmp_path.glob(".main.py.*.tmp")
    assert staged.read_bytes() == b"foreign staging file"


def test_request_rollback_rechecks_identity_before_removing_created_file(tmp_path, monkeypatch):
    path, request, _before, after = _prepare(tmp_path, "create")
    journal = WorkspaceChangeJournal(tmp_path)
    assert not _record(journal, WorkspaceToolService(workspace_root=tmp_path).execute(request)).is_error
    matches = journal._matches_after_state
    calls = 0

    def replace_before_unlink(change):
        nonlocal calls
        calls += 1
        valid = matches(change)
        if calls == 2:
            foreign = tmp_path / "foreign.py"
            foreign.write_bytes(after)
            foreign.replace(path)
        return valid

    monkeypatch.setattr(journal, "_matches_after_state", replace_before_unlink)
    rollback = journal.rollback()
    assert not rollback.success and rollback.conflicts == (str(path),) and not rollback.errors
    assert path.read_bytes() == after
