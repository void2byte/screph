"""Immutable copies of projects actually authored by the Canvas demonstration."""
from __future__ import annotations

import json
from pathlib import Path
from shutil import copyfile

from .fixtures import CASES
from .io_utils import digest, write_json
from .project_code_evidence import inspect_delivery, owned_file

FORMAT = 'screph.canvas-demo-project.v1'
LATEST = 'latest-canvas-demo-project.json'
from utils.app_paths import get_resource_file
BUNDLED = get_resource_file('application_test_lab', 'fixtures', 'canvas_project', 'manifest.json')


def freeze_project(descriptor: Path, images: Path, cv_records: dict,
                   destination: Path, *, provenance: dict) -> Path:
    """Archive verified source and delivery bytes, never editor sessions or a solution."""
    delivery = inspect_delivery(descriptor.resolve(strict=True), cv_records)
    source = delivery['root']
    destination.mkdir(parents=True, exist_ok=False)
    project = destination / 'project'
    # The owner enumerates canonical artifacts and delivered CV modules. Add
    # the other readable result-project documents without copying local state.
    paths = set(delivery['hashes'])
    paths.update(name for name in ('START_HERE.md', 'PROJECT.md', 'FILES.md', '.screph-result.json')
                 if (source / name).is_file())
    hashes = {}
    for relative in sorted(paths):
        original = owned_file(source, relative)
        target = project / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        copyfile(original, target)
        hashes['project/' + relative] = digest(target.read_bytes())
    for case in CASES:
        relative = f'project/test-images/{case}.png'
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        copyfile(owned_file(images, case + '.png'), target)
        hashes[relative] = digest(target.read_bytes())
    manifest = destination / 'manifest.json'
    write_json(manifest, dict(format=FORMAT, descriptor='project/' + descriptor.name,
                             files=hashes, cv_records=cv_records, provenance=provenance))
    validate_snapshot(manifest)
    return manifest


def validate_snapshot(manifest: Path, *, native_payload: dict[str, bytes] | None = None) -> dict:
    manifest = manifest.resolve(strict=True)
    document = json.loads(manifest.read_text(encoding='utf-8'))
    if document.get('format') != FORMAT or not isinstance(document.get('files'), dict):
        raise ValueError('Неизвестный формат сохранённого примера Canvas')
    root = manifest.parent
    files = document['files']
    if not files or document.get('descriptor') not in files:
        raise ValueError('В копии отсутствует описание проекта')
    for relative, expected in files.items():
        parts = Path(relative).parts
        if (not parts or parts[0] != 'project' or '..' in parts
                or Path(relative).is_absolute() or '\\' in relative):
            raise ValueError('Файл копии находится вне проекта')
        path = owned_file(root, relative)
        if path.is_symlink() or digest(path.read_bytes()) != expected:
            raise ValueError('Сохранённый пример изменён: ' + relative)
    actual = {p.relative_to(root).as_posix() for p in (root / 'project').rglob('*') if p.is_file()}
    if actual != set(files):
        raise ValueError('Состав сохранённого примера изменён')
    if ({'project/main.py', 'project/find_object.py'} & files.keys()
            or any(p.startswith('project/agent-output/') for p in files)):
        raise ValueError('Сохранённый пример уже содержит решение агента')
    inspect_delivery(owned_file(root, document['descriptor']), document['cv_records'], native_payload=native_payload)
    return document


def publish_latest(workspace: Path, manifest: Path) -> None:
    from utils.file_publication import write_json_atomic
    relative = manifest.resolve(strict=True).relative_to(workspace.resolve()).as_posix()
    write_json_atomic(workspace / LATEST, dict(manifest=relative,
                                             sha256=digest(manifest.read_bytes())), overwrite=True)


def select_snapshot(workspace: Path, configured: str = '') -> Path:
    if configured.strip():
        return Path(configured).expanduser().resolve(strict=True)
    pointer = workspace / LATEST
    if pointer.is_file():
        record = json.loads(pointer.read_text(encoding='utf-8'))
        manifest = owned_file(workspace, record['manifest'])
        if digest(manifest.read_bytes()) != record['sha256']:
            raise ValueError('Изменён индекс последнего сохранённого проекта Canvas')
        return manifest
    return BUNDLED


def copy_snapshot(manifest: Path, destination: Path) -> tuple[Path, dict]:
    """Each Code demonstration gets a fresh workspace; the source stays unchanged."""
    document = validate_snapshot(manifest)
    source = manifest.resolve(strict=True).parent
    destination.mkdir(parents=True, exist_ok=False)
    for relative in document['files']:
        target = destination / Path(relative).relative_to('project')
        target.parent.mkdir(parents=True, exist_ok=True)
        copyfile(owned_file(source, relative), target)
        if digest(target.read_bytes()) != document['files'][relative]:
            raise ValueError('Не удалось скопировать сохранённый проект: ' + relative)
    return destination / Path(document['descriptor']).relative_to('project'), document
