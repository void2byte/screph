"""The small scene series must survive checkout and optional resource delivery."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import tomllib

import pytest

from application_test_lab.distribution import missing_demo_assets
from application_test_lab.sequence_scene_demo import fixture
from utils import app_paths


REPO_ROOT = Path(__file__).resolve().parents[1]
RELATIVE = fixture.RELATIVE_ROOT.as_posix()
FILES = ('manifest.json', 'ground_truth.json', 'NOTICE.md',
         *(f'frame_{index:02d}.png' for index in range(1, 14)))


@pytest.fixture(scope='module')
def indexed_scene_source(tmp_path_factory):
    """Use Git blobs, so ignored developer files cannot make this test pass."""
    paths = tuple(f'{RELATIVE}/{name}' for name in (*FILES, '.gitattributes'))
    tracked = subprocess.run(['git', 'ls-files', '--', RELATIVE], cwd=REPO_ROOT,
                             capture_output=True, text=True, check=True).stdout.splitlines()
    assert set(paths) <= set(tracked), 'Every teaching resource must be tracked'
    root = tmp_path_factory.mktemp('scene-checkout')
    subprocess.run(['git', 'checkout-index', f'--prefix={root.as_posix()}/', '--', *paths],
                   cwd=REPO_ROOT, capture_output=True, text=True, check=True)
    source = root / RELATIVE
    assert {path.name for path in source.iterdir()} == set(FILES) | {'.gitattributes'}
    fixture.verify_fixture(source)
    return source


@pytest.fixture
def component(tmp_path, indexed_scene_source):
    root = tmp_path / 'installed'
    shutil.copytree(indexed_scene_source, root / RELATIVE)
    definition = json.loads((REPO_ROOT / 'application_test_lab/distribution.json').read_text('utf-8'))
    assert RELATIVE in definition['directories']
    # Isolate the new resource contract; unrelated teaching fixtures are untouched.
    definition['directories'] = [RELATIVE]
    definition['files'] = []
    (root / 'application_test_lab/distribution.json').write_text(json.dumps(definition), 'utf-8')
    for name, data in (('canvas_project', {'files': {}}), ('agent_annotation', {'images': []})):
        folder = root / 'application_test_lab/fixtures' / name
        folder.mkdir()
        (folder / 'manifest.json').write_text(json.dumps(data), 'utf-8')
    assert missing_demo_assets(root) == ()
    return root


@pytest.mark.build_tooling
def test_package_and_nuitka_declarations_materialize_the_complete_series(tmp_path, indexed_scene_source):
    build = json.loads((REPO_ROOT / 'scripts/nuitka_build_manifest.json').read_text('utf-8'))
    entry = next(row for row in build['targets']['main']['data_dirs']
                 if row['source'].replace('\\', '/') == RELATIVE)
    assert entry['target'].replace('\\', '/') == RELATIVE
    target = tmp_path / 'main.dist' / entry['target'].replace('\\', '/')
    shutil.copytree(indexed_scene_source, target)
    fixture.verify_fixture(target)
    with (REPO_ROOT / 'pyproject.toml').open('rb') as stream:
        package = tomllib.load(stream)['tool']['setuptools']['package-data']['application_test_lab']
    package_root = REPO_ROOT / 'application_test_lab'
    declared = {path.relative_to(REPO_ROOT).as_posix()
                for pattern in package for path in package_root.glob(pattern) if path.is_file()}
    assert {f'{RELATIVE}/{name}' for name in FILES} <= declared


@pytest.mark.parametrize('filename', FILES)
def test_partial_component_reports_each_missing_scene_file(component, filename):
    (component / RELATIVE / filename).unlink()
    assert f'{RELATIVE}/{filename}' in missing_demo_assets(component)


@pytest.mark.parametrize('bad_path', ['../frame_01.png', '/frame_01.png',
                                     'C:/elsewhere/frame_01.png', r'..\frame_01.png'])
@pytest.mark.parametrize('field', ['frame', 'ground_truth'])
def test_bad_manifest_path_is_rejected_before_asset_copy(component, bad_path, field):
    path = component / RELATIVE / 'manifest.json'
    manifest = json.loads(path.read_text('utf-8'))
    if field == 'frame':
        manifest['frames'][0]['file'] = bad_path
    else:
        manifest['ground_truth_file'] = bad_path
    path.write_text(json.dumps(manifest), 'utf-8')
    assert missing_demo_assets(component)
    with pytest.raises(AssertionError):
        fixture.verify_fixture(path.parent)


def test_manifest_cannot_hide_a_missing_frame(component):
    path = component / RELATIVE / 'manifest.json'
    manifest = json.loads(path.read_text('utf-8'))
    manifest['frames'].pop()
    manifest['frame_count'] -= 1
    path.write_text(json.dumps(manifest), 'utf-8')
    (path.parent / 'frame_13.png').unlink()
    assert missing_demo_assets(component)


def test_frame_directory_is_not_an_installed_image(component):
    path = component / RELATIVE / 'frame_07.png'
    path.unlink()
    path.mkdir()
    assert f'{RELATIVE}/frame_07.png' in missing_demo_assets(component)


def _snapshot(root):
    return {path.relative_to(root).as_posix():
            (sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
            for path in root.rglob('*') if path.is_file()}


@pytest.mark.parametrize('runtime', ['source', 'frozen', 'compiled'])
def test_source_and_packaged_roots_copy_read_only_without_fallback(
        component, indexed_scene_source, tmp_path, monkeypatch, runtime):
    monkeypatch.setattr(app_paths.sys, 'frozen', runtime == 'frozen', raising=False)
    monkeypatch.delattr(app_paths.sys, '__compiled__', raising=False)
    monkeypatch.delattr(app_paths, '__compiled__', raising=False)
    if runtime == 'source':
        monkeypatch.setattr(app_paths, '__file__', str(component / 'utils/app_paths.py'))
    else:
        executable = component / 'Screph.exe'
        executable.write_bytes(b'isolated executable path marker')
        if app_paths.current_platform() == 'windows':
            from utils.packaged_layout import write_packaged_layout
            write_packaged_layout(component, layout='standalone')
        monkeypatch.setattr(app_paths.sys, 'executable', str(executable))
        if runtime == 'compiled':
            monkeypatch.setattr(app_paths, '__compiled__', True, raising=False)
            monkeypatch.setattr(fixture, '__compiled__', True, raising=False)
        def no_developer_fallback():
            pytest.fail('Installed resources must not resolve through a developer checkout')
        monkeypatch.setattr(app_paths, 'get_project_root', no_developer_fallback)
        with pytest.raises(RuntimeError, match='source checkout'):
            fixture.write_fixture()

    cwd = tmp_path / 'unrelated-cwd'
    shutil.copytree(indexed_scene_source, cwd / RELATIVE)
    monkeypatch.chdir(cwd)
    assert app_paths.get_resource_root() == component
    assert fixture.fixture_root() == component / RELATIVE
    assert missing_demo_assets() == ()
    before = _snapshot(component)
    manifest, truth, paths = fixture.copy_fixture(tmp_path / 'lesson-workspace/inputs')
    assert len(paths) == 13 and truth['boundary_frames'] == [4, 9]
    assert [sha256(path.read_bytes()).hexdigest() for path in paths] == [
        frame['sha256'] for frame in manifest['frames']]
    assert _snapshot(component) == before

    # Both cwd and the real developer checkout still contain this frame.
    # Missing installed input must fail, never silently read either copy.
    (component / RELATIVE / 'frame_07.png').unlink()
    assert f'{RELATIVE}/frame_07.png' in missing_demo_assets()
    with pytest.raises(FileNotFoundError):
        fixture.copy_fixture(tmp_path / 'second-lesson/inputs')
    assert not (tmp_path / 'second-lesson').exists()
