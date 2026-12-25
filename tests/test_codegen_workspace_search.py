"""Bounded search against real files and real owned subprocesses; no LLM/GUI.

The command-port fixture is NOT qualification of the ripgrep binary/regex engine.
"""
from pathlib import Path
from types import SimpleNamespace
import json
import os
import shutil
import stat
import subprocess
import sys
import threading
import time

import pytest

from ide_interaction.codegen.agent_core import workspace_search as search
from ide_interaction.codegen.agent_core import workspace_search_process as process
from ide_interaction.codegen.agent_core.workspace_tools import WorkspaceToolService


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "a.txt").write_text("HELLO\nhello\n" + "hit\n" * 500, encoding="utf-8")
    return root


def request(root, **kw):
    return WorkspaceToolService(workspace_root=root).execute({"tool": "search", "pattern": "hit", **kw})


@pytest.fixture
def python_backend(monkeypatch):
    monkeypatch.setattr(search.shutil, "which", lambda name: None)


@pytest.fixture
def rg_transport(monkeypatch, tmp_path):
    script = tmp_path / "synthetic_rg_transport.py"
    script.write_text(r"""
import json, os, pathlib, re, sys, time
pattern, paths, sensitive = sys.argv[1], json.loads(sys.argv[2]), sys.argv[3] == 'True'
pid_file = pathlib.Path('.search-test-pid.tmp')
pid_file.write_text(str(os.getpid()), encoding='ascii')
pid_file.replace('.search-test-pid')
if pattern == '__hang__':
    time.sleep(20)
    raise SystemExit(0)
if pattern == '__error__':
    sys.stderr.write('injected native I/O failure\n')
    raise SystemExit(2)
if pattern == '__stderr__':
    sys.stderr.write('x' * 100000 + ' diagnostic-tail')
    raise SystemExit(2)
if pattern == '__malformed__':
    sys.stdout.buffer.write(b'foreign.txt\x001: nope\n')
    raise SystemExit(0)
if pattern == '__flood__':
    for i in range(1, 1000000):
        sys.stdout.buffer.write((paths[0]+'\0'+str(i)+': hit\n').encode('utf-8'))
        sys.stdout.buffer.flush()
        time.sleep(.0001)
    raise SystemExit(0)
if pattern == '__long__':
    sys.stdout.buffer.write((paths[0]+'\0'+'1:'+'x'*1000000+'\n').encode('utf-8'))
    raise SystemExit(0)
try:
    regex = re.compile(pattern, 0 if sensitive else re.IGNORECASE)
except re.error as error:
    sys.stderr.write('regex parse error: '+str(error))
    raise SystemExit(2)
found = False
for path in paths:
    for n, line in enumerate(pathlib.Path(path).read_text(encoding='utf-8').splitlines(), 1):
        if regex.search(line):
            found = True
            sys.stdout.buffer.write((path+'\0'+str(n)+':'+line+'\n').encode('utf-8'))
raise SystemExit(0 if found else 1)
""".replace('r_PLACEHOLDER', ''), encoding="utf-8")
    calls = []
    monkeypatch.setattr(search.shutil, "which", lambda name: sys._base_executable)
    def command(executable, pattern, case_sensitive, paths):
        calls.append((executable, pattern, case_sensitive, list(paths)))
        return [sys._base_executable, "-u", str(script), pattern, json.dumps(paths), str(case_sensitive)]
    monkeypatch.setattr(search, "_rg_command", command)
    return calls


def assert_reaped(root, result):
    import psutil
    pid = int((root / '.search-test-pid').read_text())
    assert not psutil.pid_exists(pid)
    assert result.data['process_cleanup'] == 'reaped_and_closed'
    assert result.data['process_cleanup_error'] == ''


def test_python_selected_only_when_rg_missing_and_case_include_path(workspace, python_backend, monkeypatch):
    monkeypatch.setattr(process.subprocess, 'Popen', lambda *a, **k: pytest.fail('unexpected subprocess'))
    (workspace / 'src').mkdir()
    (workspace / 'src' / 'hello.py').write_text('HELLO\nhello\n', encoding='utf-8')
    result = request(workspace, pattern='HELLO', path='src', include='*.py')
    assert not result.is_error and result.data['backend'] == 'python'
    assert result.data['fallback_reason'] == 'rg_not_found'
    assert [r['line'] for r in result.data['matches']] == [1, 2]
    assert {r['path'] for r in result.data['matches']} == {'src/hello.py'}
    assert len(request(workspace, pattern='HELLO', path='src/hello.py', case_sensitive=True).data['matches']) == 1


def test_real_process_selection_and_no_matches(workspace, rg_transport):
    result = request(workspace, pattern='not present')
    assert rg_transport and result.data['backend'] == 'rg' and not result.is_error
    assert result.data['matches'] == [] and result.data['scan_complete']
    assert not result.data['fallback_reason'] and 'No matches found.' in result.text
    assert_reaped(workspace, result)


@pytest.mark.parametrize('pattern,code', [('__error__','search_rg_failed'), ('[','search_rg_failed'),
                                         ('__malformed__','search_output_invalid')])
def test_native_error_is_never_hidden_by_python(workspace, rg_transport, monkeypatch, pattern, code):
    monkeypatch.setattr(search.re, 'compile', lambda *a, **k: pytest.fail('rg error fell back to Python'))
    result = request(workspace, pattern=pattern)
    assert result.is_error and result.error_code == code
    assert not result.data['scan_complete'] and result.data['backend'] == 'rg'
    assert_reaped(workspace, result)


def test_native_launch_error_not_fallback(workspace, monkeypatch):
    monkeypatch.setattr(search.shutil, 'which', lambda name: 'missing-rg.exe')
    def fail(*a, **k): raise PermissionError('injected executable denial')
    monkeypatch.setattr(process.subprocess, 'Popen', fail)
    result = request(workspace)
    assert result.is_error and result.error_code == 'search_launch_failed'
    assert 'injected executable denial' in result.text and result.data['backend'] == 'rg'
    assert not result.data['fallback_reason']


def test_python_invalid_regex_and_missing_path_are_not_no_matches(workspace, python_backend):
    result = request(workspace, pattern='[')
    assert result.is_error and result.error_code == 'search_invalid_regex'
    result = request(workspace, path='absent')
    assert result.is_error and 'No matches' not in result.text


def test_python_stops_matching_early_and_does_not_read_following_file(workspace, python_backend, monkeypatch):
    original = search._read_text
    read = []
    def observe(path, *args):
        read.append(path.name)
        return original(path, *args)
    monkeypatch.setattr(search, '_read_text', observe)
    (workspace/'second.txt').write_text('hit\n' * 500)
    result = request(workspace, path='a.txt', max_results=2)
    assert read == ['a.txt']
    assert len(result.data['matches']) == 2 and result.data['truncated']
    assert result.data['stop_reason'] == 'max_results' and not result.data['scan_complete']


@pytest.mark.parametrize('limit,expected,truncated', [(1,1,True), (500,120,True)])
def test_rg_stops_flood_and_reaps_owned_process(workspace, rg_transport, limit, expected, truncated):
    result = request(workspace, pattern='__flood__', max_results=limit)
    assert not result.is_error and len(result.data['matches']) == expected
    assert result.data['truncated'] is truncated and not result.data['scan_complete']
    assert_reaped(workspace, result)


def test_exact_limit_without_extra_match_is_complete(workspace, python_backend):
    result = request(workspace, pattern='hello', max_results=2)
    assert len(result.data['matches']) == 2 and not result.data['truncated']
    assert result.data['scan_complete']


@pytest.mark.parametrize('reason', ['cancelled','timeout'])
def test_running_rg_cancel_timeout_reaps_child(workspace, rg_transport, monkeypatch, reason):
    if reason == 'timeout':
        monkeypatch.setattr(search, 'DEFAULT_SEARCH_TIMEOUT_SECONDS', 1.0)
    callback = (lambda: (workspace/'.search-test-pid').exists()) if reason == 'cancelled' else None
    result = WorkspaceToolService(workspace_root=workspace, should_stop=callback).execute(
        {'tool':'search','pattern':'__hang__'})
    assert result.is_error and result.error_code == ('search_cancelled' if reason=='cancelled' else 'search_timeout')
    assert result.data['stop_reason'] == reason and not result.data['scan_complete']
    assert_reaped(workspace,result)


def test_cancel_before_start_has_no_process(workspace, monkeypatch):
    monkeypatch.setattr(process.subprocess,'Popen',lambda *a,**k: pytest.fail('started cancelled search'))
    result = WorkspaceToolService(workspace_root=workspace,should_stop=lambda:True).execute({'tool':'search','pattern':'hit'})
    assert result.error_code=='search_cancelled' and result.data['process_cleanup']=='not_started'


@pytest.mark.parametrize('reason',['cancelled','timeout'])
def test_python_cooperative_checkpoints_stop_during_scan(workspace, python_backend, monkeypatch, reason):
    cancel = threading.Event()
    original = search._read_text
    def delayed(*a):
        content=original(*a)
        if reason=='timeout': time.sleep(.04)
        else: cancel.set()
        return content
    monkeypatch.setattr(search,'_read_text',delayed)
    if reason=='timeout': monkeypatch.setattr(search,'DEFAULT_SEARCH_TIMEOUT_SECONDS',.02)
    result=WorkspaceToolService(workspace_root=workspace,should_stop=cancel.is_set).execute({'tool':'search','pattern':'hit'})
    assert result.is_error and result.data['stop_reason']==reason
    assert not result.data['scan_complete'] and result.data['matches']==[]


def test_pruning_precedes_descent_and_reparse_entries_are_not_followed(workspace, python_backend, monkeypatch):
    for name in search.SKIP_DIR_NAMES:
        (workspace/name).mkdir()
        (workspace/name/'hidden.txt').write_text('hit')
    reparse = workspace/'junction'
    reparse.mkdir(); (reparse/'outside.txt').write_text('hit')
    original_lstat, original_scandir = Path.lstat, os.scandir
    visited=[]
    def lstat(path):
        info=original_lstat(path)
        if path==reparse:
            return SimpleNamespace(st_mode=info.st_mode,st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
        return info
    def scandir(path):
        visited.append(Path(path))
        assert Path(path).name not in search.SKIP_DIR_NAMES and Path(path)!=reparse
        return original_scandir(path)
    monkeypatch.setattr(Path,'lstat',lstat)
    monkeypatch.setattr(search.os,'scandir',scandir)
    result=request(workspace,pattern='not here')
    assert not result.is_error and result.data['matches']==[]
    assert visited == [workspace]


def test_read_permission_failure_is_explicit(workspace, python_backend, monkeypatch):
    original=Path.open
    def fail(path,*a,**k):
        if path.name=='a.txt': raise PermissionError('injected read denial')
        return original(path,*a,**k)
    monkeypatch.setattr(Path,'open',fail)
    result=request(workspace)
    assert result.is_error and result.error_code=='search_io_error'
    assert 'injected read denial' in result.text


def test_long_native_line_and_stderr_are_bounded(workspace, rg_transport):
    result=request(workspace,pattern='__long__')
    assert not result.is_error and result.data['truncated']
    assert len(result.data['matches'][0]['text'])==search.MAX_PREVIEW_CHARS
    assert len(result.text)<18050
    result=request(workspace,pattern='__stderr__')
    assert result.is_error and result.data['stderr_truncated']
    assert len(result.data['stderr'])<=process.STDERR_CHARS
    assert result.data['stderr'].endswith('diagnostic-tail')


def test_output_budget_applies_to_structured_data_too(workspace, python_backend):
    (workspace/'a.txt').write_text(('hit'+'x'*900+'\n')*100)
    result=request(workspace,max_results=120)
    assert not result.is_error and result.data['stop_reason']=='output_limit'
    assert len(result.data['matches'])<20 and len(result.text)<18050


def test_binary_invalid_utf8_and_oversize_are_eligible_skips(workspace, python_backend):
    (workspace/'bin').write_bytes(b'hello\0hello')
    (workspace/'invalid').write_bytes(b'hello\xff')
    (workspace/'big').write_bytes(b'h'*(search.MAX_TEXT_BYTES+1))
    result=request(workspace,pattern='hello')
    assert not result.is_error and result.data['skipped_files']==3
    assert {item['path'] for item in result.data['matches']}=={'a.txt'}


def test_rg_argv_is_explicit_safe_and_case_flag_is_not_smart_case():
    argv=search._rg_command('rg.exe','-hello',False,['dir/x:y.txt','sp ace.py'])
    assert argv[-4:]==['-hello','--','./dir/x:y.txt','./sp ace.py']
    assert '--ignore-case' in argv and '--no-config' in argv and '--no-follow' in argv
    assert '--smart-case' not in argv and '-g' not in argv


def test_parser_keeps_paths_with_colons_and_handles_chunk_boundaries():
    report=search.SearchReport()
    collector=search._Matches(report,10,18000)
    parser=search._RgLines(collector,{'x:y/данные.py'})
    for c in 'x:y/данные.py\0'+'12: привет: мир\n': parser.feed(c)
    parser.finish()
    assert report.matches==[{'path':'x:y/данные.py','line':12,'text':'привет: мир'}]


@pytest.mark.skipif(shutil.which('rg') is None,reason='No ripgrep executable in this process PATH; no downloads permitted')
def test_installed_ripgrep_binary(workspace):
    result=request(workspace,pattern='HELLO')
    assert not result.is_error and result.data['backend']=='rg'
    assert [item['line'] for item in result.data['matches']]==[1,2]
