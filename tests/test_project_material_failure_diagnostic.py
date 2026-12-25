import json

import pytest

from screen_selector.selector.persistence.project_package_writer import ProjectPackageWriter


def test_material_failure_keeps_bounded_reference_diagnostic_without_project_payload(caplog):
    writer = object.__new__(ProjectPackageWriter)
    writer.filepath = 'owned/project.json'
    failure = dict(kind='series_image', path='assets/missing.png', owner='element:2',
                   error='x' * 2000, private_payload='not logged')
    payload = {'metadata': {'artifact_validation_report': {
        'error': '', 'missing_artifacts': [failure] * 12,
        'hash_mismatches': [], 'read_errors': [], 'absolute_paths': []}},
        'private_source_text': 'not logged'}
    with pytest.raises(ValueError, match='previous save preserved'):
        writer._require_material_integrity(payload)
    line = next(record.message for record in caplog.records
                if record.message.startswith('Project material validation rejected: '))
    diagnostic = json.loads(line.split(': ', 1)[1])
    assert diagnostic['destination'] == writer.filepath
    assert diagnostic['failure_counts']['missing_artifacts'] == 12
    assert len(diagnostic['failures']['missing_artifacts']) == 8
    assert diagnostic['failures']['missing_artifacts'][0]['path'] == 'assets/missing.png'
    assert len(diagnostic['failures']['missing_artifacts'][0]['error']) == 512
    assert 'private_payload' not in line
    assert 'private_source_text' not in line
