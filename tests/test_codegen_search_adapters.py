"""Actual Codex adapter and installed OpenHands DTO/executor, without model calls."""
import threading
import time
from types import SimpleNamespace

import pytest

from test_codegen_workspace_search import workspace, rg_transport, python_backend, assert_reaped
from ide_interaction.codegen.agent_core.contracts import CodegenChatRequest
from ide_interaction.codegen.agent_core.codex_tools import CodegenCodexTools
from ide_interaction.codegen.agent_core.workspace_recovery import WorkspaceChangeJournal
from ide_interaction.codegen.agent_core.workspace_search_control import SearchCancellationLease, search_cancellation


def test_actual_openhands_search_result_preserves_diagnostics_roundtrip(workspace, python_backend):
    from ide_interaction.codegen.agent_core.openhands_screph_native_tools import (
        ScrephSearchAction, ScrephSearchExecutor, ScrephSearchObservation)
    result = ScrephSearchExecutor(workspace_root=workspace)(ScrephSearchAction(pattern='['))
    saved = ScrephSearchObservation.model_validate_json(result.model_dump_json())
    assert saved.is_error and saved.error_code == 'search_invalid_regex'
    assert saved.backend == 'python' and saved.fallback_reason == 'rg_not_found'
    assert not saved.scan_complete and saved.matches == []


def test_native_openhands_search_polls_live_turn_cancellation(workspace, rg_transport):
    from ide_interaction.codegen.agent_core.openhands_screph_native_tools import ScrephSearchAction, ScrephSearchExecutor
    conversation = SimpleNamespace(state=SimpleNamespace(execution_status='running'))
    lease = SearchCancellationLease(conversation, lambda: (workspace/'.search-test-pid').exists())
    try:
        result = ScrephSearchExecutor(workspace_root=workspace)(ScrephSearchAction(pattern='__hang__'), conversation)
    finally:
        lease.close()
    assert result.is_error and result.error_code == 'search_cancelled'
    assert result.cancelled and result.process_cleanup == 'reaped_and_closed'
    import psutil
    assert not psutil.pid_exists(int((workspace/'.search-test-pid').read_text()))


def test_codex_close_revokes_active_search_and_does_not_journal_a_write(workspace, rg_transport):
    journal = WorkspaceChangeJournal(workspace, request_id='search-only-test')
    tools = CodegenCodexTools(request=CodegenChatRequest(system_prompt='test', user_message='test',
        workspace_root=workspace, tool_policy='read_only'), context={}, workspace_root=workspace,
        write_policy=None, dirty_buffer_guards=(), journal=journal)
    output, failures = [], []
    def run():
        try: output.append(tools.call_tool('screph_search', {'pattern':'__hang__'}))
        except Exception as error: failures.append(error)
    thread = threading.Thread(target=run)
    thread.start()
    try:
        deadline=time.monotonic()+10
        while not (workspace/'.search-test-pid').exists() and thread.is_alive() and time.monotonic()<deadline:
            time.sleep(.01)
        assert (workspace/'.search-test-pid').exists()
        tools.close()
    finally:
        tools.close()
        thread.join(5)
    assert not thread.is_alive() and not failures
    assert output[0].is_error and 'search_cancelled' in output[0].content[0]['text']
    assert journal.changes() == () or journal.changes() == []
    import psutil
    assert not psutil.pid_exists(int((workspace/'.search-test-pid').read_text()))


def test_search_cancellation_is_scoped_and_revoked_callable_cannot_resume():
    a = SimpleNamespace(state=SimpleNamespace(execution_status='running'))
    b = SimpleNamespace(state=SimpleNamespace(execution_status='running'))
    first = SearchCancellationLease(a, lambda:False)
    second = SearchCancellationLease(b, lambda:False)
    try:
        old = search_cancellation(a)
        assert not old() and not search_cancellation(b)()
        first.close()
        assert old() and not search_cancellation(b)()
        resumed = SearchCancellationLease(a, lambda:False)
        try:
            assert old() and not search_cancellation(a)()
        finally: resumed.close()
    finally:
        first.close(); second.close()


def test_native_sdk_pause_is_honoured_without_local_host_callback(workspace, python_backend):
    from ide_interaction.codegen.agent_core.openhands_screph_native_tools import ScrephSearchAction, ScrephSearchExecutor
    conversation = SimpleNamespace(state=SimpleNamespace(execution_status='paused'))
    result = ScrephSearchExecutor(workspace_root=workspace)(ScrephSearchAction(pattern='hit'), conversation)
    assert result.cancelled and result.error_code == 'search_cancelled' and not result.matches
