"""Local FFmpeg after the GUI session: no installation, no fallback, no changes to sources."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import math
import struct
import tempfile
import wave
from .io_utils import digest, owned_path, write_json
from .movie_io import concat_text
from utils.ffmpeg_runtime import FFmpegResolutionError, resolve_ffmpeg_executable


def _decode_with_imageio(path: Path, executable: str, *, timeout: int) -> dict:
    """Decode every frame in a child process using the resolved executable.

    imageio-ffmpeg reads its executable from process environment.  Keeping the
    override in this short-lived verifier avoids changing the managed process's
    environment while still exercising imageio's complete decoder path.
    """
    from ..runtime_commands import helper_command
    child_env = dict(os.environ)
    child_env["IMAGEIO_FFMPEG_EXE"] = executable
    with tempfile.TemporaryDirectory(prefix='screph-demo-decode-') as temporary:
        receipt = Path(temporary) / 'decoded.json'
        result = subprocess.run(helper_command('decode-video', [path, receipt]),
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
            env=child_env, check=False, timeout=timeout)
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "decoder failed").strip()[-2000:]
            raise RuntimeError(detail)
        try:
            return json.loads(receipt.read_text(encoding='utf-8'))
        except (OSError, TypeError, ValueError) as exc:
            raise RuntimeError("imageio decoder returned invalid metadata") from exc


def _validate_imageio_decode(decoded: dict, manifest: dict) -> dict:
    meta = decoded.get("meta") or {}
    viewport = manifest["viewport"]
    source_frames = manifest["frames"]
    size = list(meta.get("source_size") or meta.get("size") or [])
    codec = str(meta.get("codec") or "").lower()
    duration = float(meta.get("duration") or 0.0)
    expected = sum(float(frame["duration"]) for frame in source_frames)
    if size != viewport:
        raise RuntimeError(f"imageio: dimensions {size} do not match {viewport}")
    if codec not in {"h264", "avc1"}:
        raise RuntimeError(f"imageio: codec {codec!r} is not h264")
    # concat_text repeats the final image at the end of its hold. That packet
    # must reach the encoder to preserve the final variable-duration frame.
    if int(decoded.get("frame_count", -1)) != len(source_frames) + 1:
        raise RuntimeError("imageio: decoded frame count does not match manifest")
    if duration <= 0 or abs(duration - expected) > max(0.5, expected * 0.01):
        raise RuntimeError(f"imageio: duration {duration} does not match {expected}")
    return {"codec": codec, "width": size[0], "height": size[1],
            "duration": duration, "frame_count": decoded["frame_count"]}


def _audio_spec(manifest: dict, root: Path, video_duration: float) -> list[dict]:
    clips = manifest.get("audio_clips", [])
    if clips is None:
        return []
    if not isinstance(clips, list):
        raise ValueError("audio_clips must be a list")
    result = []
    for clip in clips:
        if not isinstance(clip, dict):
            raise ValueError("audio clip must be an object")
        name, checksum = clip.get("file"), clip.get("sha256")
        start, duration, source_start = clip.get("start"), clip.get("duration"), clip.get("source_start", 0)
        if not isinstance(name, str) or not isinstance(checksum, str):
            raise ValueError("audio clip file and sha256 are required")
        values = (start, duration, source_start)
        if any(not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value) or value < 0
               for value in values):
            raise ValueError("audio clip timings must be finite and nonnegative")
        if start + duration > video_duration + 0.05:
            raise ValueError("audio clip extends beyond the recorded video")
        source = owned_path(root, name)
        if not source.is_file() or source.stat().st_size == 0:
            raise ValueError(f"Missing audio clip {name}")
        if digest(source.read_bytes()) != checksum:
            raise ValueError(f"Audio clip hash mismatch: {name}")
        result.append({"source": source, "start": float(start), "duration": float(duration),
                       "source_start": float(source_start), "file": name})
    return result


def _audio_timeline(root: Path, clips: list[dict], video_duration: float, ffmpeg: str, temp_root: Path,
                    *, timeout: int) -> Path:
    sample_rate, channels, sample_width = 48000, 2, 2
    total_frames = max(1, round(video_duration * sample_rate))
    normalized_clips = []
    for index, clip in enumerate(clips):
        normalized = temp_root / f"clip-{index:04}.wav"
        subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-ss", str(clip["source_start"]),
                        "-i", str(clip["source"]), "-t", str(clip["duration"]), "-ar", str(sample_rate),
                        "-ac", str(channels), "-c:a", "pcm_s16le", "-y", str(normalized)],
                       cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       check=True, timeout=timeout, text=True)
        source = wave.open(str(normalized), "rb")
        with source:
            if (source.getframerate(), source.getnchannels(), source.getsampwidth()) != (sample_rate, channels, sample_width):
                raise RuntimeError("Normalized audio has unexpected PCM format")
            requested = round(clip["duration"] * sample_rate)
            actual_frames = source.getnframes()
        # Qt reports MP3 packet duration including encoder delay/padding;
        # FFmpeg removes it when decoding.  For short speech this fixed tail
        # (up to two MP3 frames at 24 kHz) can exceed a percentage tolerance.
        padding_frames = round(sample_rate * .1) if clip["source"].suffix.lower() == ".mp3" else 0
        tolerance = max(requested * .02, padding_frames)
        if actual_frames <= 0 or requested - actual_frames > tolerance:
            raise RuntimeError(f"Audio clip is shorter than requested: {clip['file']}")
        # FFmpeg may round a source's duration down by a few samples.  This is
        # acceptable within the codec-padding tolerance, but the mix
        # must never seek past the normalized WAV's actual EOF.
        normalized_clips.append((normalized, round(clip["start"] * sample_rate), min(requested, actual_frames)))
    timeline = temp_root / "timeline.wav"
    with wave.open(str(timeline), "wb") as output:
        output.setnchannels(channels); output.setsampwidth(sample_width); output.setframerate(sample_rate)
        handles = [wave.open(str(path), "rb") for path, _, _ in normalized_clips]
        try:
            block_frames = 4096
            for block_start in range(0, total_frames, block_frames):
                block_count = min(block_frames, total_frames - block_start)
                mix = [0] * (block_count * channels)
                block_end = block_start + block_count
                for handle, (_, clip_start, clip_frames) in zip(handles, normalized_clips):
                    overlap_start = max(block_start, clip_start)
                    overlap_end = min(block_end, clip_start + clip_frames)
                    if overlap_start >= overlap_end:
                        continue
                    handle.setpos(overlap_start - clip_start)
                    raw = handle.readframes(overlap_end - overlap_start)
                    samples = struct.unpack("<" + "h" * (len(raw) // sample_width), raw)
                    offset = (overlap_start - block_start) * channels
                    for position, value in enumerate(samples):
                        mix[offset + position] = max(-32768, min(32767, mix[offset + position] + value))
                output.writeframes(struct.pack("<" + "h" * len(mix), *mix))
        finally:
            for handle in handles:
                handle.close()
    return timeline


def _mux_audio(root: Path, output: Path, timeline: Path, ffmpeg: str, *, timeout: int) -> None:
    muxed = output.with_name(output.stem + ".with-audio.mp4")
    # The WAV is already bounded to the validated video duration. A mux -t
    # would discard the video sentinel exactly on that exclusive boundary.
    subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-y", "-i", str(output), "-i", str(timeline),
                    "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                    "-movflags", "+faststart", str(muxed)],
                   cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                   check=True, timeout=timeout, text=True)
    muxed.replace(output)


def _validate_audio(path: Path, ffmpeg: str, probe: str | None, expected: float, *, timeout: int) -> dict:
    with tempfile.NamedTemporaryFile(prefix="tour-audio-decode-", suffix=".pcm", dir=path.parent, delete=False) as raw_file:
        raw_path = Path(raw_file.name)
    try:
        with raw_path.open("wb") as raw_file:
            subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-i", str(path), "-map", "0:a:0",
                            "-f", "s16le", "-ac", "2", "-ar", "48000", "pipe:1"],
                           stdout=raw_file, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                           check=True, timeout=timeout)
        count, nonzero = 0, False
        with raw_path.open("rb") as decoded:
            while chunk := decoded.read(65536):
                count += len(chunk)
                nonzero = nonzero or any(chunk)
        if not nonzero:
            raise RuntimeError("FFmpeg audio decode produced no content")
    finally:
        raw_path.unlink(missing_ok=True)
    decoded_duration = count / (48000 * 2 * 2)
    if probe:
        result = subprocess.run([probe, "-v", "error", "-show_entries", "stream=codec_type,codec_name,duration",
                                "-of", "json", str(path)], capture_output=True, text=True, check=True, timeout=15)
        streams = json.loads(result.stdout).get("streams", [])
        audio = [item for item in streams if item.get("codec_type") == "audio"]
        if len(audio) != 1 or audio[0].get("codec_name") != "aac":
            raise RuntimeError("ffprobe: missing AAC audio stream")
        duration = float(audio[0].get("duration") or 0)
        if duration <= 0 or abs(duration - expected) > max(0.15, expected * 0.02) or abs(decoded_duration - expected) > max(0.15, expected * 0.02):
            raise RuntimeError("ffprobe: audio duration does not match video")
        return {"method": "ffprobe+ffmpeg-decode", "codec": "aac", "duration": duration, "content": True}
    if abs(decoded_duration - expected) > max(0.15, expected * 0.02):
        raise RuntimeError("FFmpeg audio decode duration does not match video")
    return {"method": "ffmpeg-decode", "codec": "aac", "duration": decoded_duration, "content": True}


def _add_audio(root: Path, output: Path, manifest: dict, ffmpeg: str, probe: str | None,
               video_duration: float, *, timeout: int) -> dict:
    manifest_duration = sum(float(frame["duration"]) for frame in manifest["frames"])
    clips = _audio_spec(manifest, root, manifest_duration)
    if not clips:
        return {}
    with tempfile.TemporaryDirectory(prefix="tour-audio-", dir=root) as temporary:
        timeline = _audio_timeline(root, clips, video_duration, ffmpeg, Path(temporary), timeout=timeout)
        _mux_audio(root, output, timeline, ffmpeg, timeout=timeout)
    # Validate the delivered MP4, not just the pre-mux video: even a stream-copy
    # mux can lose the final packet at an exclusive trimming boundary.
    final_video = _validate_imageio_decode(_decode_with_imageio(output, ffmpeg, timeout=timeout), manifest)
    return {"validation": final_video, "audio": {"clip_count": len(clips),
                       "validation": _validate_audio(output, ffmpeg, probe, video_duration, timeout=timeout)}}


def encode(root: Path, *, timeout: int = 300) -> dict:
    root = root.resolve(strict=True)
    manifest_path = owned_path(root, 'movie.json')
    if manifest_path.stat().st_size > 8_000_000:
        raise ValueError('Movie manifest is too large')
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    if manifest.get('format') != 'screph.tour-movie.v1' or manifest.get('writer_status') != 'passed':
        raise ValueError('Frame recording is incomplete or failed')
    frames = manifest['frames']
    for item in frames:
        path = owned_path(root, item['file'])
        if not path.is_file() or path.stat().st_size == 0:
            raise ValueError(f'Missing recorded frame: {item["file"]}')
    # safe=0 is required for concat's per-file framerate option. Only our
    # generated text is consumed: concat_text restricts every name to the
    # finite frames/NNNNNN.png grammar, and owned_path rejects path escapes,
    # symlinks and junctions before any encoder subprocess can run.
    concat_data = concat_text(frames)
    try:
        ffmpeg = resolve_ffmpeg_executable()
    except FFmpegResolutionError as exc:
        report = {'status': 'blocked', 'method': 'unavailable', 'reason': str(exc)}
        write_json(root / 'encoding-report.json', report)
        return report
    probe = shutil.which('ffprobe')
    concat = owned_path(root, 'movie.ffconcat')
    concat.write_text(concat_data, encoding='utf-8')
    workflow = json.loads((root / 'tour-report.json').read_text(encoding='utf-8'))
    suffix = '' if workflow['status'] == 'passed' else '.partial'
    output = owned_path(root, 'tour' + suffix + '.mp4')
    expected = sum(float(f['duration']) for f in frames)
    report = {'status': 'failed', 'method': 'ffprobe' if probe else 'imageio_ffmpeg',
              'codec': 'libx264', 'source_status': workflow['status'],
              'coverage': workflow.get('scope'), 'output': output.name}
    # B-frame reordering can shorten the MP4 duration after a long first
    # hold, despite correct decoded PTS. Keep presentation/decode order equal.
    # The precise PNG clock must not advertise a million-fps H.264 level or
    # VUI rate: x264 uses a nominal 25 Hz, while the VUI remains variable-rate
    # at 50 ticks/s. Neither setting changes the passthrough packet timestamps.
    command = [ffmpeg, '-nostdin', '-v', 'error', '-n', '-f', 'concat', '-safe', '0',
               '-i', str(concat), '-an', '-fps_mode', 'passthrough', '-c:v', 'libx264',
               '-bf', '0', '-x264-params', 'fps=25/1',
               '-bsf:v', 'h264_metadata=tick_rate=50:fixed_frame_rate_flag=0',
               '-preset', 'fast', '-crf', '20', '-pix_fmt', 'yuv420p',
               '-frames:v', str(len(frames) + 1), '-movflags', '+faststart', str(output)]
    if not probe:
        try:
            subprocess.run(command,
                           cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, check=True, timeout=timeout, text=True)
            decoded = _decode_with_imageio(output, ffmpeg, timeout=timeout)
            validation = _validate_imageio_decode(decoded, manifest)
            report.update(status='passed', validation=validation,
                          expected_seconds=expected,
                          website_duration_ok=(60 <= decoded['meta'].get('duration', 0) <= 90)
                          if workflow.get('preset') == 'website' else None)
            report.update(_add_audio(root, output, manifest, ffmpeg, probe, validation['duration'], timeout=timeout))
            report['sha256'] = digest(output.read_bytes())
        except (OSError, ValueError, KeyError, RuntimeError, wave.Error, subprocess.SubprocessError) as exc:
            report['status'] = 'failed'
            report['error'] = f'{type(exc).__name__}: {exc}'
        write_json(root / 'encoding-report.json', report)
        return report
    try:
        with (root / 'ffmpeg.log').open('xb') as log:
            subprocess.run(command, cwd=root, stdin=subprocess.DEVNULL, stdout=log,
                           stderr=subprocess.STDOUT, check=True, timeout=timeout)
        result = subprocess.run([probe, '-v', 'error', '-show_entries',
                                'stream=codec_type,codec_name,width,height:format=duration',
                                '-of', 'json', str(output)], capture_output=True,
                                text=True, check=True, timeout=15)
        evidence = json.loads(result.stdout)
        videos = [s for s in evidence.get('streams', []) if s.get('codec_type') == 'video']
        duration = float(evidence['format']['duration'])
        expected = sum(float(f['duration']) for f in frames)
        if (len(videos) != 1 or videos[0].get('codec_name') != 'h264'
                or duration <= 0 or abs(duration - expected) > max(0.5, expected * 0.01)
                or [videos[0]['width'], videos[0]['height']] != manifest['viewport']):
            raise RuntimeError('ffprobe: codec, frame dimensions or timing do not match the recorded frames')
        duration = float(evidence['format']['duration'])
        report.update(status='passed', ffprobe=evidence, expected_seconds=expected,
                      website_duration_ok=(60 <= duration <= 90) if workflow.get('preset') == 'website' else None)
        report.update(_add_audio(root, output, manifest, ffmpeg, probe, duration, timeout=timeout))
        report['sha256'] = digest(output.read_bytes())
    except (OSError, ValueError, KeyError, RuntimeError, wave.Error, subprocess.SubprocessError) as exc:
        report['status'] = 'failed'
        report['error'] = f'{type(exc).__name__}: {exc}'
    write_json(root / 'encoding-report.json', report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    args = parser.parse_args(argv)
    result = encode(args.output)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result['status'] == 'passed' else 2


if __name__ == '__main__':
    raise SystemExit(main())
