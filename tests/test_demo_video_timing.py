"""Real FFmpeg regressions for sparse/dense VFR timestamps and MP4 metadata."""
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import wave

import pytest

from application_test_lab.guided_tour import encode as encode_module
from application_test_lab.guided_tour.io_utils import rgba_png
from utils.ffmpeg_runtime import resolve_ffmpeg_executable


def _recording(root: Path, durations: list[float], *, viewport=(32, 24)) -> dict:
    (root / 'frames').mkdir()
    frames = []
    for index, duration in enumerate(durations):
        name = f'frames/{index:06}.png'
        gray = 40 + index * 5
        (root / name).write_bytes(rgba_png(*viewport, bytes([gray, gray, gray, 255])
                                         * (viewport[0] * viewport[1])))
        frames.append({'file': name, 'duration': duration})
    manifest = {'format': 'screph.tour-movie.v1', 'writer_status': 'passed',
                'viewport': list(viewport), 'frames': frames}
    (root / 'movie.json').write_text(json.dumps(manifest), encoding='utf-8')
    (root / 'tour-report.json').write_text(json.dumps({'status': 'passed'}), encoding='utf-8')
    return manifest


def _decode_pts(path: Path, ffmpeg: str) -> tuple[list[float], str]:
    result = subprocess.run([ffmpeg, '-nostdin', '-v', 'info', '-i', str(path),
                             '-map', '0:v:0', '-vf', 'showinfo', '-fps_mode', 'passthrough',
                             '-f', 'null', '-'], check=True, capture_output=True,
                            text=True, timeout=60)
    clock = re.search(r'config in time_base: (\d+)/(\d+)', result.stderr)
    assert clock, result.stderr
    scale = int(clock[1]) / int(clock[2])
    samples = re.findall(r'\bn:\s*(\d+)\s+pts:\s*(-?\d+)', result.stderr)
    assert [int(index) for index, _ in samples] == list(range(len(samples)))
    return [int(pts) * scale for _, pts in samples], result.stderr


@pytest.mark.parametrize('durations', [
    [8.843274, .124891, .096715, .110125, .001347, 6.593112, 13.219455],
    [.083333, .081125, .086542] * 8,
], ids=['sparse-long-first-and-final-holds', 'dense-fractional-clock'])
def test_vfr_fractional_pts_and_final_aac_content_survive(tmp_path, monkeypatch, durations):
    manifest = _recording(tmp_path, durations)
    expected = sum(durations)
    audio = tmp_path / 'final.wav'
    with wave.open(str(audio), 'wb') as output:
        output.setnchannels(1); output.setsampwidth(2); output.setframerate(48000)
        output.writeframes(struct.pack('<' + 'h' * 7200, *([12000] * 7200)))
    manifest['audio_clips'] = [{'file': audio.name,
        'sha256': hashlib.sha256(audio.read_bytes()).hexdigest(),
        'start': expected - .16, 'duration': .15, 'source_start': 0}]
    (tmp_path / 'movie.json').write_text(json.dumps(manifest), encoding='utf-8')
    monkeypatch.setattr(encode_module.shutil, 'which', lambda _name: None)
    report = encode_module.encode(tmp_path, timeout=60)
    assert report['status'] == 'passed', report
    assert report['validation']['duration'] == pytest.approx(expected, abs=.015)
    assert report['validation']['frame_count'] == len(durations) + 1
    assert report['audio']['validation']['duration'] == pytest.approx(expected, abs=.05)
    ffmpeg = resolve_ffmpeg_executable()
    pts, info = _decode_pts(tmp_path / 'tour.mp4', ffmpeg)
    assert pts == pytest.approx([sum(durations[:index])
                                for index in range(len(durations) + 1)], abs=.000002)
    assert all(left < right for left, right in zip(pts, pts[1:]))
    assert 'Non-monotonic' not in info
    # Decode actual muxed pixels in order, including the single final sentinel.
    pixels = subprocess.run([ffmpeg, '-nostdin', '-v', 'error', '-i', str(tmp_path / 'tour.mp4'),
                             '-map', '0:v:0', '-fps_mode', 'passthrough', '-f', 'rawvideo',
                             '-pix_fmt', 'rgb24', 'pipe:1'], capture_output=True,
                            check=True, timeout=60).stdout
    stride = 32 * 24 * 3
    assert len(pixels) == stride * (len(durations) + 1)
    for index in range(len(durations) + 1):
        assert pixels[index * stride] == pytest.approx(40 + min(index, len(durations) - 1) * 5, abs=4)
    tail = subprocess.run([ffmpeg, '-nostdin', '-v', 'error', '-ss', str(expected - .12),
                           '-i', str(tmp_path / 'tour.mp4'), '-t', '0.08', '-map', '0:a:0',
                           '-f', 's16le', '-ac', '1', '-ar', '48000', 'pipe:1'],
                          capture_output=True, check=True, timeout=60).stdout
    assert tail and any(tail)


def test_real_window_geometry_uses_normal_h264_level_and_variable_rate(tmp_path, monkeypatch):
    durations = [.047333, .213127, 1.333741]
    _recording(tmp_path, durations, viewport=(1600, 1000))
    monkeypatch.setattr(encode_module.shutil, 'which', lambda _name: None)
    report = encode_module.encode(tmp_path, timeout=60)
    assert report['status'] == 'passed', report
    assert (report['validation']['width'], report['validation']['height']) == (1600, 1000)
    ffmpeg = resolve_ffmpeg_executable()
    pts, _ = _decode_pts(tmp_path / 'tour.mp4', ffmpeg)
    assert pts == pytest.approx([0, .047333, .260460, 1.594201], abs=.000002)
    result = subprocess.run([ffmpeg, '-nostdin', '-v', 'info', '-i', str(tmp_path / 'tour.mp4'),
                             '-map', '0:v:0', '-c:v', 'copy', '-bsf:v', 'trace_headers',
                             '-f', 'null', '-'], capture_output=True, text=True,
                            check=True, timeout=60)
    headers = result.stderr
    assert 'Video: h264 (High)' in headers and '1600x1000' in headers
    assert re.search(r'\blevel_idc\s+\S+ = 40\b', headers), headers
    assert re.search(r'\btime_scale\s+\S+ = 50\b', headers), headers
    assert re.search(r'\bnum_units_in_tick\s+\S+ = 1\b', headers), headers
    assert re.search(r'\bfixed_frame_rate_flag\s+\S+ = 0\b', headers), headers


def test_encode_rejects_a_mux_that_loses_the_final_video_packet(tmp_path, monkeypatch):
    manifest = _recording(tmp_path, [.1, .1])
    audio = tmp_path / 'tone.wav'
    with wave.open(str(audio), 'wb') as output:
        output.setnchannels(1); output.setsampwidth(2); output.setframerate(48000)
        output.writeframes(struct.pack('<' + 'h' * 4800, *([12000] * 4800)))
    manifest['audio_clips'] = [{'file': audio.name,
        'sha256': hashlib.sha256(audio.read_bytes()).hexdigest(),
        'start': .05, 'duration': .1, 'source_start': 0}]
    (tmp_path / 'movie.json').write_text(json.dumps(manifest), encoding='utf-8')
    original_mux = encode_module._mux_audio
    def truncating_mux(root, output, timeline, ffmpeg, *, timeout):
        original_mux(root, output, timeline, ffmpeg, timeout=timeout)
        truncated = root / 'truncated.mp4'
        subprocess.run([ffmpeg, '-nostdin', '-v', 'error', '-i', str(output),
                        '-map', '0', '-c', 'copy', '-t', '0.2', str(truncated)],
                       check=True, capture_output=True, timeout=timeout)
        truncated.replace(output)
    monkeypatch.setattr(encode_module, '_mux_audio', truncating_mux)
    monkeypatch.setattr(encode_module.shutil, 'which', lambda _name: None)
    report = encode_module.encode(tmp_path, timeout=60)
    assert report['status'] == 'failed', report
    assert 'decoded frame count does not match manifest' in report['error']


@pytest.mark.parametrize('name', ['foreign.png', '../foreign.png', 'https://example.com/frame.png'])
def test_unsafe_concat_name_never_reaches_encoder(tmp_path, monkeypatch, name):
    manifest = _recording(tmp_path, [.1])
    (tmp_path / 'foreign.png').write_bytes((tmp_path / 'frames/000000.png').read_bytes())
    manifest['frames'][0]['file'] = name
    (tmp_path / 'movie.json').write_text(json.dumps(manifest), encoding='utf-8')
    def forbidden(*args, **kwargs):
        pytest.fail('Invalid frame ownership/concat grammar reached FFmpeg')
    monkeypatch.setattr(encode_module, 'resolve_ffmpeg_executable', forbidden)
    monkeypatch.setattr(encode_module.subprocess, 'run', forbidden)
    with pytest.raises(ValueError):
        encode_module.encode(tmp_path)
