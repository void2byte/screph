"""Delivery contracts; synthetic native bytes do not qualify an ELF artifact."""
import json
import hashlib
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from cnc_runtime import distribution, screph_bridge, vision_processor
from ide_interaction.codegen.industrial_package import inspect_industrial_package


EXTENSION = 'cnc_runtime.cpython-312-x86_64-linux-gnu.so'


def payload(root):
    root.mkdir(parents=True, exist_ok=True)
    (root / EXTENSION).write_bytes(b'synthetic native inventory fixture')
    resources = root / 'cnc_runtime'
    resources.mkdir()
    for name in ('requirements.txt', 'LICENSE', 'THIRD_PARTY_NOTICES.md', 'README.md', 'README.en.md', 'README.zh-CN.md'):
        (resources / name).write_text(name, encoding='utf-8')
    (resources / 'assets').mkdir()
    (resources / 'assets' / 'fixture.dat').write_bytes(b'resource')
    return root


def stage_fixture(monkeypatch):
    calls = []
    def stage(name, destination):
        calls.append((name, destination))
        return payload(Path(destination))
    monkeypatch.setitem(sys.modules, 'runtime.native_payload', SimpleNamespace(stage_payload=stage))
    return calls


def test_source_export_preserves_implementation_and_manifest(tmp_path):
    manifest = distribution.export_package(tmp_path / 'source')
    package = inspect_industrial_package(manifest)
    assert package.minimum_python == (3, 12)
    assert package.arguments == ('--host-transport',)
    for name, data in package.files.items():
        if name.startswith('cnc_runtime/'):
            assert data == (Path(distribution.__file__).resolve().parent.parent / name).read_bytes()
    assert EXTENSION not in package.files


def test_native_export_keeps_inventory_validation_without_sources(tmp_path, monkeypatch):
    calls = stage_fixture(monkeypatch)
    monkeypatch.setattr(distribution, '__compiled__', object(), raising=False)
    monkeypatch.setattr(distribution, 'sys', SimpleNamespace(platform='linux'))
    manifest = distribution.export_package(tmp_path / 'native')
    package = inspect_industrial_package(manifest)
    assert calls == [('cnc-runtime', manifest.parent)]
    assert package.identity == 'screph.cnc-runtime'
    assert package.arguments == ('--host-transport',)
    assert package.files[EXTENSION] == b'synthetic native inventory fixture'
    assert package.files['cnc_runtime/assets/fixture.dat'] == b'resource'
    assert [name for name in package.files if name.endswith('.py')] == ['main.py']
    assert b'from cnc_runtime.entry import main' in package.files['main.py']
    assert b'CPython 3.12 on Linux x86_64' in package.files['main.py']


def test_missing_native_payload_does_not_export_sources(tmp_path, monkeypatch):
    monkeypatch.setattr(distribution, '__compiled__', object(), raising=False)
    monkeypatch.setattr(distribution, 'sys', SimpleNamespace(platform='linux'))
    monkeypatch.setitem(sys.modules, 'runtime.native_payload', SimpleNamespace(stage_payload=lambda *args: None))
    with pytest.raises(ValueError, match='native payload is missing'):
        distribution.export_package(tmp_path / 'missing')
    assert not list((tmp_path / 'missing').rglob('*.py'))


def test_windows_compiled_export_retains_source_delivery(tmp_path, monkeypatch):
    calls = stage_fixture(monkeypatch)
    monkeypatch.setattr(distribution, '__compiled__', object(), raising=False)
    monkeypatch.setattr(distribution, 'sys', SimpleNamespace(platform='win32'))
    manifest = distribution.export_package(tmp_path / 'windows-source')
    package = inspect_industrial_package(manifest)
    assert 'cnc_runtime/entry.py' in package.files
    assert EXTENSION not in package.files
    assert calls == []


@pytest.mark.parametrize('module', ['screph_child', 'vision_processor_child'])
def test_source_child_preserves_explicit_python_and_script(module, tmp_path):
    selected = tmp_path / 'selected python'
    command = screph_bridge._child_command(selected, module, ['input', 'output'], tmp_path / 'runtime')
    assert command == [str(selected), '-I', '-B', str(Path(screph_bridge.__file__).with_name(module + '.py')), 'input', 'output']


@pytest.mark.parametrize('module', ['screph_child', 'vision_processor_child'])
def test_native_bootstrap_imports_child_with_isolated_absolute_path(module, tmp_path, monkeypatch):
    # A source stand-in proves bootstrap execution and argv, not native loading.
    # The stand-in is portable Python. The real ABI guard is exercised separately below.
    monkeypatch.setattr(distribution, 'NATIVE_ABI_GUARD', 'import sys')
    root = payload(tmp_path / 'payload with spaces')
    resources = root / 'cnc_runtime'
    (resources / '__init__.py').write_text('')
    (resources / (module + '.py')).write_text('import json,sys\ndef main(): print(json.dumps(sys.argv[1:]))\n')
    monkeypatch.setattr(screph_bridge, '__file__', str(resources / 'screph_bridge.py'))
    command = screph_bridge._child_command(sys.executable, module, ['input with spaces', 'output'], tmp_path / 'unused', native=True)
    assert command[:4] == [sys.executable, '-I', '-B', '-c']
    result = subprocess.run(command, capture_output=True, text=True, check=True, cwd=tmp_path)
    assert json.loads(result.stdout) == ['input with spaces', 'output']
    assert not list(root.rglob('__pycache__'))


def test_application_child_stages_payload_in_owned_directory(tmp_path, monkeypatch):
    calls = stage_fixture(monkeypatch)
    command = screph_bridge._child_command('/selected/python', 'vision_processor_child', ['package', 'processor', 'data'], tmp_path / 'owned runtime', native=True)
    assert calls == [('cnc-runtime', tmp_path / 'owned runtime')]
    assert command[0] == '/selected/python'
    assert repr(str((tmp_path / 'owned runtime').resolve())) in command[4]
    assert 'from cnc_runtime.vision_processor_child import main' in command[4]


@pytest.mark.parametrize('mutation', ["sys.version_info=(3,13)", "sys.platform='win32'", "platform.machine=lambda: 'aarch64'", "sys.implementation=type('Implementation', (), {'name': 'pypy'})()", "sysconfig.get_config_var=lambda name: 'cpython-312-x86_64-linux-musl'"])
def test_native_abi_rejects_incompatible_environment_before_import(mutation):
    code = 'import sys,platform,sysconfig\n' + mutation + '\n' + distribution.NATIVE_ABI_GUARD + '\nraise RuntimeError("must not import payload")'
    result = subprocess.run([sys.executable, '-I', '-B', '-c', code], capture_output=True, text=True)
    assert result.returncode == 78
    assert 'CPython 3.12 on Linux x86_64' in result.stderr
    assert 'must not import payload' not in result.stderr


def test_unapproved_processor_never_stages_or_launches(tmp_path, monkeypatch):
    calls = stage_fixture(monkeypatch)
    monkeypatch.setattr(vision_processor, '__compiled__', object(), raising=False)
    with pytest.raises(ValueError, match='Explicit code approval'):
        vision_processor.Processor(tmp_path, 'digest', {}, sys.executable)
    assert calls == []


def stage_source_standin(monkeypatch):
    """Exercise native dispatch with source workers, never claim ELF execution."""
    calls = []
    monkeypatch.setattr(distribution, 'NATIVE_ABI_GUARD', 'import sys')
    for module in (screph_bridge, vision_processor):
        monkeypatch.setattr(module, 'sys', SimpleNamespace(platform='linux', modules=sys.modules, executable=sys.executable))
    source = Path(screph_bridge.__file__).resolve().parent
    def stage(name, destination):
        root = payload(Path(destination));calls.append(root)
        for name in ('__init__.py', 'screph_child.py', 'screph_bridge.py', 'vision_processor_child.py', 'vision_wire.py'):
            (root / 'cnc_runtime' / name).write_bytes((source / name).read_bytes())
        return root
    monkeypatch.setitem(sys.modules, 'runtime.native_payload', SimpleNamespace(stage_payload=stage))
    return calls


def test_native_processor_dispatch_retains_process_owner_and_cleanup(tmp_path, monkeypatch):
    calls = stage_source_standin(monkeypatch)
    monkeypatch.setattr(vision_processor, '__compiled__', object(), raising=False)
    package = tmp_path / 'processor';package.mkdir()
    code = b'def process(frame, context): return {}\n'
    (package / 'processor.py').write_bytes(code)
    manifest = {'schema': 'cncvision.processor.v1', 'entrypoint': {'module': 'processor', 'callable': 'process'},
                'input': {'shape': [3, 4, 3]}, 'outputs': [],
                'files': [{'path': 'processor.py', 'size': len(code), 'sha256': hashlib.sha256(code).hexdigest()}]}
    (package / 'runtime-vision.json').write_text(json.dumps(manifest))
    processor = vision_processor.Processor(package, vision_processor.inspect_processor(package)[1], {}, sys.executable, True, required=())
    try:
        assert processor.tree.process is processor.process
        assert processor.process.args[:4] == [sys.executable, '-I', '-B', '-c']
        assert calls == [processor.base / 'runtime']
        assert calls[0].exists()
    finally:
        processor.close()
    assert processor.process.poll() is not None
    assert not calls[0].exists()


@pytest.mark.parametrize('native', [False, True])
def test_cv_child_executes_approved_snapshot_and_cleans_runtime(tmp_path, monkeypatch, native):
    calls = stage_source_standin(monkeypatch)
    if native:
        monkeypatch.setattr(screph_bridge, '__compiled__', object(), raising=False)
    package = tmp_path / 'cv';package.mkdir()
    contents = {'__init__.py': b'', 'pipeline.py': b'''import numpy as np
def run(frame):
    h,w=frame.shape[:2]
    return {"schema_version":"1.0.0","source":{"roi":[0,0,w,h],"shape":list(frame.shape)},
            "ports":{"mask":{"kind":"mask","state":"present","coordinate_space":"base_roi","units":"px",
                             "roi_offset":[0,0],"value":np.full((h,w),255,np.uint8)}}}
'''}
    for name, code in contents.items():
        (package / name).write_bytes(code)
    manifest = {'json_role': 'cv_code_manifest', 'schema_version': '2.0.0',
                'entrypoint': {'module': 'pipeline', 'callable': 'run'}, 'input': {'shape': [3, 4, 3]},
                'files': [{'path': name, 'size': len(code), 'sha256': hashlib.sha256(code).hexdigest()} for name, code in contents.items()]}
    (package / 'manifest.json').write_text(json.dumps(manifest))
    digest = screph_bridge.inspect_package(package)[1]
    frame = np.zeros((3, 4, 3), np.uint8)
    with pytest.raises(ValueError, match='Подтвердите'):
        screph_bridge.run_package(package, 'mask', frame, digest)
    assert calls == []
    with pytest.raises(ValueError, match='Схема изменена'):
        screph_bridge.run_package(package, 'mask', frame, 'changed digest', True)
    assert calls == []
    result = screph_bridge.run_package(package, 'mask', frame, digest, True)
    np.testing.assert_array_equal(result, np.full((3, 4), 255, np.uint8))
    assert len(calls) == int(native)
    assert all(not root.exists() for root in calls)
