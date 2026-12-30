"""Opt-in paired Win32 traces. Only relative mouse positions and clocks leave the test window."""
import json
import os
from pathlib import Path
import random
import sys

import pytest

from screph_input.input_devices import motion, protocol, track_preparation
from tests import bench_input_window as bench
from tests.input_safety_test_support import isolated_input_safety


class TracePointer(bench.WindowPointer):
    fixed_recording = None

    def _select_prepared_track(self, distance):
        if self.fixed_recording is None:
            self.selected = super()._select_prepared_track(distance)
        else:
            source = self._tracks[self.fixed_recording - 1]
            self.selected = next(t for t in self._prepared_database.tracks if t.source is source)
        return self.selected

    def _run_pointer_path(self, commands, start, target):
        self.plan = commands
        return super()._run_pointer_path(commands, start, target)


def _trace(owner, pointer, distance, index, vector):
    dx, dy = vector
    receiver = pointer.receiver
    start = ((receiver.width - dx) // 2, (receiver.height - dy) // 2)
    target = start[0] + dx, start[1] + dy
    # Reset just the simulated pointer between independent trials.
    receiver.position = start
    row = bench.measure(owner, pointer, 'move', target, start, index, distance)
    path = pointer.paths[0]
    samples = [((t - path['replay']) / 1e6, x - start[0], y - start[1])
               for t, _, (x, y) in receiver.events]
    assert samples and all(a[0] < b[0] for a, b in zip(samples, samples[1:]))
    assert not pointer.plan.transitions and pointer.plan.confined_monitor is not None
    assert not row['load_ms']
    commands = pointer.plan.commands
    assert (sum(c[0] for c in commands), sum(c[1] for c in commands)) == vector
    source = pointer.selected.source
    number = next(i for i, t in enumerate(pointer._tracks, 1) if t is source)
    return dict(index=index, track=number, distance=distance, delta=vector, factor=row['factor'],
                max_step=pointer.free_move_max_step,
                source_duration=source.duration_ms, commands=commands, samples=samples,
                first_ms=row['paths_ms'][0]['first'], error_px=row['error_px'],
                replay_ms=(path['settling'] - path['replay']) / 1e6,
                joined=pointer.last_movement_diagnostic['joined_samples'])


@pytest.mark.skipif(sys.platform != 'win32', reason='Requires a Win32 message loop')
def test_window_trajectories(isolated_input_safety, tmp_path, monkeypatch):
    count = int(os.environ.get('SCREPH_BENCH_COUNT', '100'))
    assert count > 0
    baseline = os.environ.get('SCREPH_BENCH_BASELINE')
    if baseline:
        recorded = [json.loads(line) for line in Path(baseline).read_text('utf-8').splitlines()]
        assert len(recorded) >= 3 * count
    out = Path(os.environ.get('SCREPH_BENCH_OUTPUT', tmp_path / 'trajectories.jsonl'))
    # The optional reference clock only changes this fixture's settings snapshot.
    if 'SCREPH_BENCH_DURATION' in os.environ:
        factor = float(os.environ['SCREPH_BENCH_DURATION'])
        assert 0 < factor <= 1
        load = bench.load_input_emulation_settings
        monkeypatch.setattr(bench, 'load_input_emulation_settings',
                            lambda **kw: dict(load(**kw), mouse_move_duration=factor))
    left, top, width, height = next(m['rect'] for m in bench.desktop.list_monitors() if m['is_primary'])
    assert (left, top) == (0, 0) and width >= 1200 and height >= 900
    assert motion.current_motion() is None
    receiver = bench.Receiver(width, height, (width // 2, height // 2))
    directions = ((5, 0), (4, 3), (-3, 4), (-4, -3), (3, -4),
                  (-5, 0), (-4, 3), (3, 4), (4, -3), (-3, -4))
    with out.open('x', encoding='utf-8') as stream, bench.hidden_target(receiver) as (native, target):
        pointer = TracePointer(receiver, native, target)
        if os.environ.get('SCREPH_BENCH_DIRECT') == '1':
            pointer.free_move_max_step = protocol.DIRECT_MOVE_MAX_STEP
        owner = bench.TimedActions(emulator=pointer, track_preparation=track_preparation.start_track_preparation())
        state = random.getstate()
        try:
            owner.prepare_admission(deadline=bench.monotonic() + 30)
            for i in range(count):
                for j, distance in enumerate((100, 500, 1000)):
                    vector = tuple(v * (distance // 5) for v in directions[(i + 3 * j) % len(directions)])
                    index = 3 * i + j + 1
                    if baseline:
                        ref = recorded[index - 1]
                        assert ref['index'] == index and tuple(ref['delta']) == vector and ref['track'] > 0
                        pointer.fixed_recording = ref['track']
                    row = _trace(owner, pointer, distance, index, vector)
                    if baseline:
                        assert row['track'] == ref['track'] and row['source_duration'] == ref['source_duration']
                    print(json.dumps(row, separators=(',', ':')), file=stream, flush=True)
                if (i + 1) % 10 == 0 or i + 1 == count:
                    print(f'{3 * (i + 1)} trajectories, duration factor {row["factor"]:.5g}', flush=True)
        finally:
            random.setstate(state)
            owner.close()
