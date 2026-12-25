"""Availability of the optional educational resources installed beside Screph."""
from __future__ import annotations

import json
from pathlib import Path

from utils.app_paths import get_resource_root


_SEQUENCE_SCENES = 'application_test_lab/fixtures/sequence_scenes'


def _sequence_scene_files(root: Path) -> tuple[str, ...]:
    """Read the fixed teaching series without importing its CV generator."""
    relative = f'{_SEQUENCE_SCENES}/manifest.json'
    manifest = (root / relative).resolve()
    if not manifest.is_relative_to(root) or not manifest.is_file():
        return (relative,)
    data = json.loads(manifest.read_text('utf-8'))
    frames = data['frames']
    if (data['schema_version'] != 1
            or data['fixture_id'] != 'sequence-scenes-pier-night-mountains-v1'
            or data['frame_count'] != 13 or len(frames) != 13
            or data['ground_truth_file'] != 'ground_truth.json'
            or any(row['index'] != index or row['file'] != f'frame_{index + 1:02d}.png'
                   for index, row in enumerate(frames))):
        raise ValueError('Invalid sequence scene asset manifest')
    names = ['manifest.json', data['ground_truth_file'], 'NOTICE.md']
    names.extend(row['file'] for row in frames)
    return tuple(f'{_SEQUENCE_SCENES}/{name}' for name in names)


def missing_demo_assets(resource_root: Path | None = None) -> tuple[str, ...]:
    root = Path(resource_root or get_resource_root()).resolve()
    try:
        definition = json.loads((root / 'application_test_lab/distribution.json').read_text('utf-8'))
        if definition['format'] != 'screph.demonstrations.distribution.v1':
            raise ValueError('Unknown demonstration distribution')
        directories = list(definition['directories'])
        files = list(definition['files'])
        # Missing speech can be acquired before playback. Teaching images and
        # projects still belong to the installed optional component.
        for relative, field in (
            ('application_test_lab/fixtures/canvas_project/manifest.json', 'files'),
            ('application_test_lab/fixtures/agent_annotation/manifest.json', 'images'),
        ):
            manifest = root / relative
            if not manifest.is_file():
                files.append(relative)
                continue
            data = json.loads(manifest.read_text('utf-8'))[field]
            names = data if field == 'files' else (row['file'] for row in (data.values() if field == 'clips' else data))
            files.extend((Path(relative).parent / name).as_posix() for name in names)
        if _SEQUENCE_SCENES in directories:
            files.extend(_sequence_scene_files(root))
        missing = []
        for relative in directories:
            path = (root / relative).resolve()
            if not path.is_relative_to(root) or not path.is_dir():
                missing.append(relative)
        for relative in files:
            path = (root / relative).resolve()
            if not path.is_relative_to(root) or not path.is_file():
                missing.append(relative)
        return tuple(missing)
    except (OSError, ValueError, KeyError, TypeError):
        return ('application_test_lab/distribution.json or resource manifest',)
