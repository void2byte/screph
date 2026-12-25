"""A real local AVI/OpenCV plus pure contracts. Not a Windows GUI qualification."""
from copy import deepcopy
from types import SimpleNamespace as NS
import ast
from pathlib import Path

import cv2
import numpy as np
import pytest

from application_test_lab.guided_tour.video_import import (
    COUNT, EVENT, FPS, SIZE, _ModalClick, frame_pixels, make_video, marker,
    pixels_hash, verify_binding,
)
from application_test_lab.guided_tour.video_import_story import document
from application_test_lab.guided_tour.scenario import select, validate


@pytest.mark.parametrize('seed', [0, 73129, 2147483647])
def test_real_avi_writer_decoder_repeatability(tmp_path, seed):
    a = make_video(tmp_path / 'one.avi', seed, lambda: None)
    b = make_video(tmp_path / 'two.avi', seed, lambda: None)
    assert a == b  # The same environment: identical file, pixels and metadata.
    assert len(set(a['frame_rgb_sha256'])) == COUNT
    assert (tmp_path / 'one.avi').read_bytes()[:4] == b'RIFF'
    capture = cv2.VideoCapture(str(tmp_path / 'one.avi'))
    try:
        assert capture.set(cv2.CAP_PROP_POS_FRAMES, EVENT)
        ok, image = capture.read()
        assert ok and marker(image) == EVENT
        assert pixels_hash(cv2.cvtColor(image, cv2.COLOR_BGR2RGB)) == a['frame_rgb_sha256'][EVENT]
        # The target crossed the control line rather than just changing the number in the title.
        assert float(image[195:215, 299:307].mean()) < 60
        assert float(image[195:215, 336:344].mean()) < 60
    finally:
        capture.release()


def test_writer_does_not_overwrite(tmp_path):
    path = tmp_path / 'existing.avi'
    path.write_bytes(b'keep')
    with pytest.raises(FileExistsError):
        make_video(path, 1, lambda: None)
    assert path.read_bytes() == b'keep'


def test_cancellation_releases_file(tmp_path):
    class Cancelled(Exception):
        pass
    def checkpoint():
        raise Cancelled()
    path = tmp_path / 'cancel.avi'
    with pytest.raises(Cancelled):
        make_video(path, 1, checkpoint)
    if path.exists():
        path.unlink()  # On Windows it additionally checks that there is no open writer handle.


def binding(path):
    spec = NS(kind='video_file', path=str(path), frame_count=COUNT, fps=FPS,
              width=SIZE[0], height=SIZE[1], duration_seconds=COUNT / FPS,
              source_start_frame=0, segment_frame_count=0,
              asset_id='a', asset_revision_id='r', clip_id='c')
    requests = [dict(source_path=str(path), global_frame_index=i, local_frame_index=i,
                     clip_id='c', asset_id='a', asset_revision_id='r') for i in range(COUNT)]
    return spec, requests


def test_exact_binding(tmp_path):
    path = tmp_path / 'x.avi'
    verify_binding(*binding(path), path)


@pytest.mark.parametrize('fault', ['path', 'fps', 'count', 'size', 'clip', 'asset', 'revision', 'order', 'kind'])
def test_invalid_binding_rejected(tmp_path, fault):
    path = tmp_path / 'x.avi'
    spec, requests = binding(path)
    if fault == 'path': requests[EVENT]['source_path'] = str(tmp_path / 'other.avi')
    elif fault == 'fps': spec.fps = 4
    elif fault == 'count': spec.frame_count -= 1
    elif fault == 'size': spec.width -= 1
    elif fault == 'clip': requests[EVENT]['clip_id'] = 'other'
    elif fault == 'asset': requests[EVENT]['asset_id'] = 'other'
    elif fault == 'revision': requests[EVENT]['asset_revision_id'] = 'other'
    elif fault == 'kind': spec.kind = 'image_folder'
    else: requests[EVENT]['local_frame_index'] += 1
    with pytest.raises(AssertionError):
        verify_binding(spec, requests, path)


def test_modal_click_pause_preserves_pending_action():
    # Explicit policy probe: Qt is not replaced with a fake successful GUI.
    click = object.__new__(_ModalClick)
    click.busy = click.done = click.cancelled = False
    click.last = 0.0
    click.waiting = (lambda: False, 'animation', 2.0)
    click.c = NS(t=NS(clock=NS(paused=True)))
    click.tick()
    assert click.waiting[2] > 2.0


def test_modal_click_cancel_does_not_advance():
    effects = []
    def flow():
        effects.append('action')
        yield None
    click = object.__new__(_ModalClick)
    click.flow, click.busy = flow(), False
    click.timer = NS(stop=lambda: effects.append('timer stopped'))
    click.stop()
    assert effects == ['timer stopped']


def test_story_matches_existing_runner():
    story = document()
    validate(story)
    for preset in ('chapter', 'screenshots', 'website'):
        steps, visible = select(story, preset, 'video_import', 'connected')
        assert [s['id'] for s in steps] == ['GT-401', 'GT-402']
        assert len(visible) == 2
        assert all(s['duration_s'] == s['website_s'] and len(s['narration']) < 240 for s in steps)


def test_adapter_never_injects_frames_or_replaces_import_dialogs():
    import application_test_lab.guided_tour.video_import as module
    tree = ast.parse(Path(module.__file__).read_text('utf-8'))
    calls = {node.func.attr for node in ast.walk(tree)
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)}
    assert not calls & {'add_frame', 'set_frames_from_list', 'cache_external_frame',
                        'set_image_source', 'set_base_image', 'replace_media_sources',
                        'setCurrentIndex', 'setValue', 'sleep', 'qWait', 'mouseClick', 'accept'}
    assert {'_type_widget', '_click_widget', '_choose_widget', 'avoid',
            'request_external_thumbnail_frame'} <= calls
