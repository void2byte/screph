"""Prepare scenes 01–03 from exact cached speech, source photos and real Gource.

No network, synthesis or Screph launch. --reuse-history validates the cached
complete history; narration is never accelerated or truncated.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import wave

import imageio_ffmpeg

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
OUTPUT = HERE / "renders/opening"
HISTORY_SECONDS = 35.0
FPS = 30
SPEECH_MARGIN = .12


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def run(command, *, timeout=600):
    result = subprocess.run(command, capture_output=True, timeout=timeout,
                            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace"))
    return result


def local_file(root, value):
    candidate = (Path(root) / value).resolve(strict=True)
    if not candidate.is_relative_to(Path(root).resolve()) or not candidate.is_file():
        raise ValueError("Media source must be a local film file")
    return candidate


def plan_narration(screenplay, narration, root, *, strict_durations=False, voice=4, locale="ru-RU"):
    from experiments.intro_film.narration_profile import profile, verify_clip
    provider = "chatgpt" if voice == "vale" else "google" if voice == "Knox" else "draft"
    selected = profile(locale, provider)
    if voice != selected["voice"]:
        raise ValueError("Opening voice differs from the selected profile")
    backend = selected["backend"]
    scenes, clips, offset = [], [], 0.0
    for scene_id in ("01", "02", "03"):
        rows = [row for row in screenplay["scenes"] if row["id"] == scene_id]
        if len(rows) != 1:
            raise ValueError(f"Scene {scene_id} must occur exactly once")
        row = rows[0]
        target = row["durationSeconds"]
        if type(target) not in (int, float) or not math.isfinite(target) or target <= 0:
            raise ValueError(f"Scene {scene_id} needs a positive duration")
        if not isinstance(row["screenText"], str) or not isinstance(row["speech"], str) or not row["speech"]:
            raise ValueError(f"Scene {scene_id} needs authored visual and speech text")
        matches = [clip for clip in narration["clips"].values() if clip["text"] == row["speech"]]
        if len(matches) != 1:
            raise ValueError(f"Scene {scene_id} needs one exact cached speech match")
        clip = matches[0]
        path = local_file(root, clip["file"])
        provenance = clip.get("provenance", {})
        verify_clip(clip, locale, backend, voice)
        if digest(path) != clip["sha256"]:
            raise ValueError(f"Scene {scene_id} cached speech hash mismatch")
        with wave.open(str(path)) as audio:
            if audio.getcomptype() != "NONE" or not audio.getnframes():
                raise ValueError(f"Scene {scene_id} needs nonempty PCM narration")
            duration = audio.getnframes() / audio.getframerate()
        needed = duration + 2 * SPEECH_MARGIN
        if strict_durations and needed > target:
            raise ValueError(f"Scene {scene_id} speech does not fit; no truncation or speed change allowed")
        actual = math.ceil(max(target, needed) * FPS - 1e-9) / FPS
        scenes.append({"scene_id": scene_id, "screen_text": row["screenText"], "speech": row["speech"],
                       "target_duration_seconds": target, "offset_seconds": offset,
                       "duration_seconds": actual, "extended_seconds": actual - target})
        clips.append({"scene_id": scene_id, "text": row["speech"], "file": str(path),
                      "sha256": clip["sha256"], "offset_seconds": offset + SPEECH_MARGIN,
                      "duration_seconds": duration, "source": backend, "voice": voice,
                      "provenance": provenance})
        offset += actual
    if offset > 600:
        raise ValueError("Opening exceeds the native player's 600-second limit")
    return {"scenes": scenes, "clips": clips, "duration_seconds": offset,
            "target_duration_seconds": sum(row["target_duration_seconds"] for row in scenes)}


def verify_history(root, silent):
    folder = root / "history/gource"
    history = read_json(folder / "manifest.json")
    source = read_json(folder / "github-source.json")
    verified = read_json(folder / "verification.json")
    receipt = read_json(silent.with_suffix(".json"))
    log_hash = digest(folder / "main.log")
    days = (history["commits"][-1]["timestamp"] - history["commits"][0]["timestamp"]) / 86400
    if days <= 0:
        raise ValueError("History must cover a positive dated interval")
    seconds_per_day = (HISTORY_SECONDS - 3) / days
    if (source["head"] != history["head"] or source["shallow"] or not source["connectivityVerified"]
            or verified["head"] != history["head"] or not verified["exactPathReplay"]
            or not verified["exactTreeMetadata"] or verified["logSha256"] != log_hash
            or not history["monotonicTimestamps"]):
        raise ValueError("Complete verified GitHub chronology is required")
    for item in read_json(folder / "integrity.json")["files"]:
        if digest(local_file(folder, item["name"])) != item["sha256"]:
            raise ValueError("Gource metadata integrity mismatch")
    if (receipt["head"] != history["head"] or receipt["log_sha256"] != log_hash
            or receipt["video"]["sha256"] != digest(silent)
            or receipt["sourceRepository"] != source["repository"]
            or receipt["sourceRef"] != source["defaultRef"]
            or receipt["inputDatesUtc"] != [history["firstDateUtc"], history["lastDateUtc"]]
            or receipt["renderer"] != "unmodified Gource 0.53 Windows x64"
            or receipt["customRenderer"] is not False
            or receipt["metadataOnly"] is not True or receipt["fileContentsTransferred"] is not False
            or receipt["exitCodes"] != {"gource": 0, "ffmpeg": 0}
            or not math.isclose(receipt["secondsPerDay"], seconds_per_day, rel_tol=1e-12)
            or receipt["requestedSeconds"] != HISTORY_SECONDS or not receipt["video"]["decoded"]):
        raise ValueError("Cached Gource render does not match current bounded GitHub history")
    renderer = Path(receipt["gource"][0])
    if not renderer.is_file() or digest(renderer) != receipt["renderer_sha256"]:
        raise ValueError("Cached Gource renderer identity mismatch")
    if not (receipt["video"]["durationSeconds"] > 0 and receipt["video"]["frames"] > 0):
        raise ValueError("Cached Gource video must contain decoded frames")
    return history, receipt, days, seconds_per_day


def verify_photos(root):
    folder = root / "media/machine-parts"
    manifest = read_json(folder / "manifest.json")
    photos = []
    for name in ("parts-01.png", "parts-03.png"):
        rows = [row for row in manifest["images"] if row["file"] == name]
        if len(rows) != 1:
            raise ValueError(f"Opening requires one verified source {name}")
        row = rows[0]
        path = local_file(folder, name)
        if digest(path) != row["sha256"]:
            raise ValueError(f"Opening photograph hash mismatch: {name}")
        photos.append({"file": str(path), "sha256": row["sha256"],
                       "width": row["width"], "height": row["height"],
                       "source": manifest.get("source"), "purpose": manifest.get("purpose")})
    return photos


def prepare_cards(plan, photos, output):
    """Render source photos and screenplay titles, without application UI."""
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter, QPen

    app = QGuiApplication.instance() or QGuiApplication([])
    paths = []
    for index, (photo, mark) in enumerate(((photos[1], False), (photos[1], True), (photos[0], False))):
        source = QImage(photo["file"])
        if source.isNull() or [source.width(), source.height()] != [photo["width"], photo["height"]]:
            raise ValueError("Photograph dimensions/decode mismatch")
        image = QImage(1920, 1080, QImage.Format.Format_ARGB32)
        image.fill(QColor("#101620"))
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setPen(QColor("#ffffff"))
        painter.setFont(QFont("Segoe UI", 30))
        painter.drawText(QRectF(70, 15, 1780, 105), Qt.AlignmentFlag.AlignCenter,
                         plan["scenes"][0]["screen_text"])
        scale = min(1800 / source.width(), 920 / source.height())
        w, h = source.width() * scale, source.height() * scale
        rect = QRectF((1920-w)/2, 135 + (920-h)/2, w, h)
        painter.drawImage(rect, source)
        if mark:
            painter.setPen(QPen(QColor("#f0ca74"), 5))
            # Upper middle missing bushing in parts-03, an author cue, not CV.
            painter.drawEllipse(QRectF(rect.x()+.32*w, rect.y()+.21*h, .15*w, .24*h))
        painter.end()
        path = output / f"photo-card-{index}.png"
        if not image.save(str(path)):
            raise OSError("Cannot save photo title card")
        paths.append(path)
    for row in plan["scenes"][1:]:
        image = QImage(1920, 150, QImage.Format.Format_ARGB32)
        image.fill(QColor(16, 22, 32, 235))
        painter = QPainter(image)
        painter.setPen(QColor("#ffffff"))
        painter.setFont(QFont("Segoe UI", 30))
        painter.drawText(QRectF(60, 0, 1800, 150), Qt.AlignmentFlag.AlignCenter, row["screen_text"])
        painter.end()
        path = output / f"title-{row['scene_id']}.png"
        if not image.save(str(path)):
            raise OSError("Cannot save historical title card")
        paths.append(path)
    assert app is not None  # Keep the font-rendering application wrapper alive.
    return paths


def compose_command(ffmpeg, plan, cards, silent, source_duration, video):
    first = plan["scenes"][0]["duration_seconds"]
    history_duration = plan["duration_seconds"] - first
    if first <= 10 or history_duration <= 0 or source_duration <= 0:
        raise ValueError("Opening requires time for photographs and complete history")
    command = [ffmpeg, "-hide_banner", "-y"]
    for card in cards[:3]:
        command += ["-loop", "1", "-framerate", str(FPS), "-i", str(card)]
    command += ["-i", str(silent)]
    for card in cards[3:]:
        command += ["-loop", "1", "-framerate", str(FPS), "-i", str(card)]
    for clip in plan["clips"]:
        command += ["-i", clip["file"]]
    filters = []
    for index, duration in enumerate((8, 2, first-10)):
        filters.append(f"[{index}:v]trim=duration={duration},setpts=PTS-STARTPTS,setsar=1,format=yuv420p[p{index}]")
    filters.append("[p0][p1][p2]concat=n=3:v=1:a=0[photos]")
    # Keep the complete cached source; its actual duration may exceed 35s.
    filters.append(f"[3:v]setpts=(PTS-STARTPTS)*{history_duration/source_duration:.12f},fps={FPS},"
                   f"tpad=stop_mode=clone:stop_duration=1,trim=duration={history_duration},setsar=1[h]")
    scene03_at = plan["scenes"][1]["duration_seconds"]
    filters.append("[h][4:v]overlay=x=0:y=H-h:enable='between(t,0,4)':shortest=1[h2]")
    filters.append(f"[h2][5:v]overlay=x=0:y=H-h:enable='between(t,{scene03_at},{scene03_at+4})':shortest=1[h3]")
    filters.append("[photos][h3]concat=n=2:v=1:a=0[v]")
    for index, clip in enumerate(plan["clips"]):
        delay = math.ceil(clip["offset_seconds"] * 1000 - 1e-6)
        filters.append(f"[{6+index}:a]adelay={delay}:all=1[a{index}]")
    total = plan["duration_seconds"]
    filters.append(f"[a0][a1][a2]amix=inputs=3:normalize=0,apad,atrim=duration={total}[a]")
    command += ["-filter_complex", ";".join(filters), "-map", "[v]", "-map", "[a]",
                "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "160k", "-t", str(total), "-movflags", "+faststart", str(video)]
    return command


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reuse-history", action="store_true", help="Validate and reuse the complete local Gource render")
    parser.add_argument("--strict-durations", action="store_true", help="Fail instead of extending a scene for complete speech")
    parser.add_argument("--narration", choices=("google", "draft", "chatgpt"), default="google",
                        help="Use verified Knox clips, or explicitly select the local Vosk draft")
    parser.add_argument("--locale", choices=("ru-RU", "en-US", "zh-CN"), default="ru-RU")
    args = parser.parse_args(argv)
    from experiments.intro_film.narration_profile import profile
    selected = profile(args.locale, args.narration)
    output = OUTPUT if args.locale == "ru-RU" else OUTPUT / args.locale
    screenplay_path = HERE / ("screenplay.json" if args.locale == "ru-RU" else f"screenplay.{args.locale}.json")
    screenplay_hash = digest(screenplay_path)
    screenplay = read_json(screenplay_path)
    prepared = args.narration != "draft"
    narration_path = selected["root"] / "manifest.json" if prepared else HERE / "narration/draft/manifest.json"
    voice = selected["voice"]
    plan = plan_narration(screenplay, read_json(narration_path), narration_path.parent if prepared else HERE,
                          strict_durations=args.strict_durations, voice=voice, locale=args.locale)
    photos = verify_photos(HERE)
    output.mkdir(parents=True, exist_ok=True)
    silent = OUTPUT / "history-35s.mp4"
    if not args.reuse_history:
        history = read_json(HERE / "history/gource/manifest.json")
        days = (history["commits"][-1]["timestamp"] - history["commits"][0]["timestamp"]) / 86400
        run([sys.executable, str(HERE / "history/gource/render_video.py"), "--output", str(silent),
             "--seconds-per-day", str((HISTORY_SECONDS-3)/days), "--duration", str(HISTORY_SECONDS)])
    history, receipt, days, seconds_per_day = verify_history(HERE, silent)
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    source_frames, source_duration = imageio_ffmpeg.count_frames_and_secs(str(silent))
    if source_frames != receipt["video"]["frames"] or abs(source_duration-receipt["video"]["durationSeconds"]) > .05:
        raise ValueError("Cached Gource actual frames/duration do not match receipt")
    cards = prepare_cards(plan, photos, output)
    pending = output / "opening.building.mp4"
    run(compose_command(ffmpeg, plan, cards, silent, source_duration, pending))
    metadata = run([ffmpeg, "-hide_banner", "-i", str(pending), "-f", "null", "-"])
    text = metadata.stderr.decode("utf-8", errors="replace")
    (output / "decode-metadata.txt").write_text(text, encoding="utf-8")
    frames, duration = imageio_ffmpeg.count_frames_and_secs(str(pending))
    total = plan["duration_seconds"]
    if (abs(duration-total) > .2 or abs(frames-round(total*FPS)) > 2
            or "Audio: aac" not in text or "Video: h264" not in text):
        raise ValueError("Opening must fully decode as the planned H.264/AAC duration and frame count")
    if digest(screenplay_path) != screenplay_hash or any(digest(clip["file"]) != clip["sha256"] for clip in plan["clips"]):
        raise ValueError("Screenplay or narration changed while preparing opening")
    video = output / "opening.mp4"
    pending.replace(video)
    first = plan["scenes"][0]["duration_seconds"]
    history_duration = total-first
    samples = []
    for name, at in (("start", 1), ("missing-part", 8.5), ("history-start", first+1),
                     ("middle", first+history_duration/2), ("end", total-.5)):
        image = output / f"{name}.png"
        run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", str(at),
             "-i", str(video), "-frames:v", "1", str(image)])
        samples.append({"file": image.name, "at_seconds": at, "sha256": digest(image)})
    manifest = {
        "format": "screph.intro-film.opening.v1", "locale": args.locale,
        "video": {"file": video.name, "sha256": digest(video), "duration_seconds": duration,
                  "frames": frames, "audio": True, "codec": "h264", "audio_codec": "aac"},
        "screenplay": {"file": str(screenplay_path), "sha256": screenplay_hash, "version": screenplay["version"],
                       "target_duration_seconds": plan["target_duration_seconds"], "scenes": plan["scenes"]},
        "narration": {"backend": selected["backend"], "voice": voice, "cached": True,
                      "manifest_sha256": digest(narration_path), "speed": 1, "clips": plan["clips"]},
        "photographs": {"sources": photos, "offset_seconds": 0, "duration_seconds": first,
                        "missing_location_cue_seconds": [8, 10], "processed_results_shown": False},
        "history": {"first_date_utc": history["firstDateUtc"], "last_date_utc": history["lastDateUtc"],
                    "head": history["head"], "seconds_per_day": seconds_per_day,
                    "timeline_seconds": days*seconds_per_day, "final_hold_seconds": 3,
                    "log_sha256": receipt["log_sha256"], "renderer_sha256": receipt["renderer_sha256"],
                    "source_repository": receipt["sourceRepository"], "source_video_sha256": digest(silent),
                    "source_duration_seconds": source_duration, "source_frames": source_frames,
                    "offset_seconds": first, "duration_seconds": history_duration,
                    "video_time_scale": history_duration/source_duration, "source_range_seconds": [0, source_duration],
                    "full_history_time_bound": days*seconds_per_day+3 <= HISTORY_SECONDS,
                    "early_title_scope": "Titles describe product purpose, without assigning earlier dates to this main Git history"},
        "verification": {"decoded": True, "samples": samples, "visual_last_date_reviewed": False,
                         "note": "Whole cached Gource chronology retained; review photos, titles and last dated frame before acceptance."},
    }
    destination = output / "manifest.json"
    staged_manifest = destination.with_suffix(".json.writing")
    staged_manifest.write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    staged_manifest.replace(destination)
    print(json.dumps({"manifest": str(destination), "video": manifest["video"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
