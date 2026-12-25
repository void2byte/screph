"""Explicit repair of a chosen mouse-track XML, with backup and integrity report."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from screph_input.mouse_tracks import MouseTrack, load_mouse_tracks, save_mouse_tracks
from screph_input.track_sampling import paced_samples


def summary(track):
    return {'points': len(track.points), 'duration_ms': track.duration_ms,
            'max_step_px': max(math.dist(a, b) for a, b in zip(track.points, track.points[1:])),
            'max_gap_ms': max(b-a for a, b in zip(track.times, track.times[1:])),
            'duplicate_times': sum(a == b for a, b in zip(track.times, track.times[1:]))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path', type=Path)
    parser.add_argument('--evidence-dir', type=Path, required=True)
    args = parser.parse_args()
    target = args.path.resolve(strict=True)
    evidence = args.evidence_dir.resolve()
    evidence.mkdir(parents=True, exist_ok=False)
    original = target.read_bytes()
    (evidence / target.name).write_bytes(original)
    tracks, repaired, changes = load_mouse_tracks(target), [], []
    for index, track in enumerate(tracks):
        samples = paced_samples(track.points, track.times)
        new = MouseTrack(tuple(point for point, _ in samples),
                         tuple(round(stamp) for _, stamp in samples), track.button_rect)
        new.validate()
        assert (new.points[0], new.points[-1]) == (track.points[0], track.points[-1])
        assert all(a < b for a, b in zip(new.times, new.times[1:]))
        repaired.append(new)
        changes.append({'track_number': index + 1, 'before': summary(track), 'after': summary(new)})
    save_mouse_tracks(target, repaired)
    assert load_mouse_tracks(target) == repaired
    report = {'path': str(target), 'backup': str(evidence / target.name),
              'original_sha256': hashlib.sha256(original).hexdigest(),
              'repaired_sha256': hashlib.sha256(target.read_bytes()).hexdigest(),
              'method': 'Equal ticks coalesced; measured polyline interpolated; intervals extended to pace motion. Missing capture timing is not recoverable.',
              'tracks': changes}
    (evidence / 'repair-report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps({'tracks': len(tracks), 'removed_duplicate_times': sum(row['before']['duplicate_times'] for row in changes),
                      'max_step_before': max(row['before']['max_step_px'] for row in changes),
                      'max_step_after': max(row['after']['max_step_px'] for row in changes),
                      'max_interval_after': max(row['after']['max_gap_ms'] for row in changes),
                      'report': str(evidence / 'repair-report.json')}))


if __name__ == '__main__':
    main()
