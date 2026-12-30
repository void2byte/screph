"""Opt-in WinAPI comparison. Only the hidden window receives pointer events."""
import os
import sys
import statistics
import pytest

from screph_input import parse_area
from screph_input.input_devices import track_preparation
from tests import bench_input_window as bench
from tests.input_safety_test_support import isolated_input_safety


@pytest.mark.skipif(sys.platform != 'win32', reason='Requires the Win32 message loop')
def test_window_avoidance(isolated_input_safety):
    _, _, width, height = next(m['rect'] for m in bench.desktop.list_monitors() if m['is_primary'])
    start, target = (80, 260), (580, 260)
    assert width >= 640 and height >= 540
    receiver = bench.Receiver(width, height, start)
    cases = {
        'window': (240, 190, 170, 140),
        'circle': dict(shape='circle', center=(330, 260), radius=80),
        'polygon': dict(shape='polygon', points=((230, 160), (395, 175), (405, 325), (345, 297), (286, 355))),
        'chicane': [(194, 0, 60, 315), (385, 205, 55, height - 205)],
        'wall': (250, 0, 114, height),
    }
    count = int(os.environ.get('SCREPH_BENCH_COUNT', '4'))
    with bench.hidden_target(receiver) as (native, handle):
        device = bench.WindowPointer(receiver, native, handle)
        owner = bench.TimedActions(emulator=device, track_preparation=track_preparation.start_track_preparation())
        try:
            owner.prepare_admission(deadline=bench.monotonic() + 30)
            for name, avoid in cases.items():
                obstacles = [parse_area(a) for a in (avoid if isinstance(avoid, list) else [avoid])]
                times = []
                errors = []
                for i in range(count):
                    begin, end = (start, target) if i % 2 == 0 else (target, start)
                    receiver.position = begin
                    receiver.events.clear()
                    device.paths.clear()
                    then = bench.stamp()
                    owner.move_to(*end, avoid=avoid)
                    assert len(device.paths) == 1
                    times.append((device.paths[0]['first'] - then) / 1e6)
                    errors.append(max(abs(receiver.position[j] - end[j]) for j in (0, 1)))
                    assert errors[-1] <= 1
                    assert not device.held
                    inside = [p for _, _, p in receiver.events if any(a.contains(p) for a in obstacles)]
                    if name == 'wall':
                        assert inside and max(y for _, y in inside) <= 2
                    else:
                        assert not inside, (name, inside[:4])
                print(name, count, 'first move median (ms)', round(statistics.median(times), 2),
                      'max final error (px)', max(errors))
        finally:
            owner.close()
