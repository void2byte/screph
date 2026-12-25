import json
from types import SimpleNamespace as NS

from screen_selector.selector.ui.info_panel.controllers.inspector_actions.series_capture import (
    resolve_image_series_path,
)


def owner(project=None, session=None):
    return NS(main_window=NS(canvas_controller=NS(current_project_file_path=project),
                            screenshot_manager=NS(session_data_path=session)))


def test_result_descriptor_and_canonical_entry_resolve_the_same_series_image(tmp_path):
    source = tmp_path / 'SCREPH_SOURCE_PROJECT'
    source.mkdir()
    canonical = source / 'demo.json'
    canonical.write_text(json.dumps({'json_role': 'canonical_project'}), encoding='utf-8')
    descriptor = tmp_path / 'demo.json'
    descriptor.write_text(json.dumps({'json_role': 'result_project', 'schema_version': '1.0.0',
        'source_project_ref': 'SCREPH_SOURCE_PROJECT/demo.json'}), encoding='utf-8')
    image = source / 'demo_artifacts' / 'result.png'
    image.parent.mkdir()
    image.write_bytes(b'owned image')
    for entry in (canonical, descriptor):
        assert resolve_image_series_path(owner(str(entry)), 'demo_artifacts/result.png') == str(image)


def test_existing_absolute_series_image_has_priority(tmp_path):
    image = tmp_path / 'result.png'
    image.write_bytes(b'owned image')
    assert resolve_image_series_path(owner(), str(image)) == str(image)


def test_unsaved_series_image_uses_session_relative_and_basename_paths(tmp_path):
    image = tmp_path / 'result.png'
    image.write_bytes(b'owned image')
    controller = owner(session=str(tmp_path))
    assert resolve_image_series_path(controller, 'result.png') == str(image)
    assert resolve_image_series_path(controller, 'old-session/result.png') == str(image)


def test_invalid_project_descriptor_preserves_session_image_fallback(tmp_path):
    descriptor = tmp_path / 'demo.json'
    descriptor.write_text('{invalid', encoding='utf-8')
    image = tmp_path / 'result.png'
    image.write_bytes(b'owned image')
    assert resolve_image_series_path(owner(str(descriptor), str(tmp_path)), 'result.png') == str(image)
