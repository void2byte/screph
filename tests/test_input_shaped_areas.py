"""Native shape membership and delivery through the public input path."""
import random
import pytest

from automation_runtime.input_areas import parse_area
from screph_input import actuation
from screph_input.input_devices import mouse_operations
from tests.test_automation_input_actions import input_owner, fast_typing


def test_circle_sampling_stays_inside_clickable_disk():
    area = parse_area(dict(shape='circle', center=(907, 787), radius=19))
    points = {area.sample() for _ in range(1000)}
    assert len(points) > 50
    assert all((x-907)**2+(y-787)**2 <= 19**2 for x,y in points)
    assert not area.contains((932, 805))
    assert not area.contains((907, 762))


def test_concave_polygon_and_holes_exclude_pixels_even_when_centre_is_outside(monkeypatch):
    spec = dict(shape='polygon', points=((0,0),(20,0),(20,4),(4,4),(4,20),(0,20)),
                holes=(((1,1),(3,1),(3,3),(1,3)), ((30,30),(40,30),(40,40),(30,40))))
    area = parse_area(spec)
    assert area.contains(area.representative_point())
    monkeypatch.setattr(mouse_operations.random, 'random', lambda: 0)
    monkeypatch.setattr(mouse_operations.random, 'gauss', lambda *args: 0)
    # Every central candidate is outside the L. The bounded span draw succeeds.
    for _ in range(300):
        x,y = area.sample()
        assert 0 <= x < 20 and 0 <= y < 20 and (x < 4 or y < 4)
        assert not (1 <= x < 3 and 1 <= y < 3)


def test_negative_desktop_translation_keeps_shape_and_membership():
    area = parse_area(dict(shape='circle', center=(907,787), radius=19))
    moved = area.translated(-1641,579)
    assert moved.to_spec() == dict(shape='circle', center=(-734,1366), radius=19)
    for _ in range(50):
        x,y = moved.sample()
        assert area.contains((x+1641,y-579))


def test_recording_preserves_shape_and_uses_an_interior_point():
    spec = dict(shape='polygon', points=((0,0),(20,0),(20,4),(4,4),(4,20),(0,20)))
    recorder = actuation.RecordingGuiActuator()
    point = recorder.click_area(spec,button='left',clicks=1,interval=0,pause_before=0,pause_after=0)
    assert parse_area(spec).contains(point)
    assert recorder.records[0].payload['area']['shape'] == 'polygon'
    spec['points'] = ()
    assert recorder.records[0].payload['area']['points']


@pytest.mark.parametrize('operation', ['click', 'move', 'drag'])
def test_live_facade_uses_shape_through_selected_input_owner(input_owner, monkeypatch, operation):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)
    live = actuation.LiveGuiActuator(); live._api = owner
    spec = dict(shape='circle', center=(20,30), radius=6)
    if operation == 'click':
        point = live.click_area(spec,pause_before=0,pause_after=0)
    elif operation == 'move':
        point = live.move_to_area(spec,pause_after=0)
    else:
        # Drag preparation selects both endpoints with the same shape sampler.
        points = []
        def sample(area):
            point = mouse_operations.parse_area(area).sample(); points.append(point); return point
        monkeypatch.setattr('screph_input.input_devices.actions._get_random_point_in_area', sample)
        with pytest.raises(RuntimeError, match='after endpoint planning'):
            monkeypatch.setattr(owner, '_action', lambda *args: (_ for _ in ()).throw(RuntimeError('after endpoint planning')))
            live.drag_from_to(spec,spec)
        assert len(points) == 2 and all(parse_area(spec).contains(p) for p in points)
        return
    assert parse_area(spec).contains(point)


@pytest.mark.parametrize('spec', [dict(shape='circle',center=(0,0),radius=0),
    dict(shape='polygon',points=((0,0),(1,0),(2,0))), dict(shape='unknown')])
def test_invalid_shape_rejected_before_device_preparation(input_owner, spec):
    owner, device, _ = input_owner
    with pytest.raises((ValueError, KeyError)):
        owner.click_in_area(spec)
    assert not device.events
