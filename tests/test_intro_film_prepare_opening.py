"""Opening preparation trust/timing tests; no GUI, synthesis or media process."""
import json
from pathlib import Path
from types import SimpleNamespace
import wave

import pytest

from experiments.intro_film import prepare_opening as preparation


def write_json(path, document):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")


@pytest.fixture
def narrated(tmp_path):
    screenplay = {"version": "2.0-test", "scenes": []}
    narration = {"clips": {}}
    for scene_id, target, seconds in (("01", 20, 12), ("02", 18, 11), ("03", 17, 10)):
        speech = f"Authored speech {scene_id}."
        screenplay["scenes"].append({"id": scene_id, "durationSeconds": target,
                                     "screenText": f"Authored title {scene_id}", "speech": speech})
        filename = f"narration/draft/clips/{scene_id}.wav"
        path = tmp_path / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as output:
            output.setparams((1, 2, 1000, 0, "NONE", "not compressed"))
            output.writeframes(b"\0\0" * (seconds*1000))
        narration["clips"][scene_id] = {"text": speech, "file": filename,
            "sha256": preparation.digest(path), "source": "vosk-tts", "speaker_id": 4}
    write_json(tmp_path / "screenplay.json", screenplay)
    write_json(tmp_path / "narration/draft/manifest.json", narration)
    return tmp_path, screenplay, narration


def test_authored_three_scenes_and_cached_speech_define_55_second_plan(narrated):
    root, screenplay, narration = narrated
    plan = preparation.plan_narration(screenplay, narration, root)
    assert plan["duration_seconds"] == plan["target_duration_seconds"] == 55
    assert [row["offset_seconds"] for row in plan["scenes"]] == [0, 20, 38]
    assert [clip["offset_seconds"] for clip in plan["clips"]] == [.12, 20.12, 38.12]
    assert [row["screen_text"] for row in plan["scenes"]] == [row["screenText"] for row in screenplay["scenes"]]
    assert [row["speech"] for row in plan["scenes"]] == [row["speech"] for row in screenplay["scenes"]]


@pytest.mark.parametrize("voice, valid", [("Knox", True), ("Nyla", False)])
def test_google_opening_keeps_knox_provenance_without_voice_substitution(narrated, voice, valid):
    root, screenplay, narration = narrated
    for clip in narration["clips"].values():
        del clip["source"], clip["speaker_id"]
        clip["provenance"] = {"backend": "google-vids", "voice": voice,
                              "language": "ru-RU", "run_id": "verified-film-job"}
    if not valid:
        with pytest.raises(ValueError, match="provenance mismatch"):
            preparation.plan_narration(screenplay, narration, root, voice="Knox")
        return
    plan = preparation.plan_narration(screenplay, narration, root, voice="Knox")
    assert plan["duration_seconds"] == 55
    assert all(clip["source"] == "google-vids" and clip["voice"] == "Knox" for clip in plan["clips"])
    assert all(clip["provenance"]["run_id"] == "verified-film-job" for clip in plan["clips"])


@pytest.mark.parametrize("failure", ["missing", "duplicate", "text", "hash", "voice", "backend"])
def test_stale_or_untrusted_speech_fails_before_rendering(narrated, failure):
    root, screenplay, narration = narrated
    clip = narration["clips"]["01"]
    if failure == "missing":
        del narration["clips"]["01"]
    elif failure == "duplicate":
        narration["clips"]["copy"] = dict(clip)
    elif failure == "text":
        clip["text"] += " Different editorial version."
    elif failure == "hash":
        (root / clip["file"]).write_bytes(b"altered")
    elif failure == "voice":
        clip["speaker_id"] = 3
    else:
        clip["source"] = "other-tts"
    with pytest.raises(ValueError):
        preparation.plan_narration(screenplay, narration, root)


def test_long_waveform_extends_its_scene_and_moves_all_following_boundaries(narrated):
    root, screenplay, narration = narrated
    clip = narration["clips"]["01"]
    path = root / clip["file"]
    with wave.open(str(path), "wb") as output:
        output.setparams((1, 2, 1000, 0, "NONE", "not compressed"))
        output.writeframes(b"\0\0" * 23500)
    clip["sha256"] = preparation.digest(path)
    plan = preparation.plan_narration(screenplay, narration, root)
    first_end = plan["scenes"][0]["duration_seconds"]
    assert first_end >= 23.74
    assert plan["clips"][0]["duration_seconds"] == 23.5
    assert plan["scenes"][1]["offset_seconds"] == first_end
    assert plan["clips"][1]["offset_seconds"] == first_end+.12
    assert plan["clips"][0]["offset_seconds"]+23.5 < first_end
    assert plan["duration_seconds"] == first_end+35
    with pytest.raises(ValueError, match="no truncation or speed change"):
        preparation.plan_narration(screenplay, narration, root, strict_durations=True)


def test_composition_keeps_whole_44_second_gource_and_original_speech_speed(narrated):
    root, screenplay, narration = narrated
    plan = preparation.plan_narration(screenplay, narration, root)
    cards = [root / f"card-{index}.png" for index in range(5)]
    command = preparation.compose_command("ffmpeg", plan, cards, root / "history.mp4", 44.03, root / "opening.mp4")
    filters = command[command.index("-filter_complex")+1]
    assert "setpts=(PTS-STARTPTS)*0.794912559618" in filters
    assert "[a0][a1][a2]amix=inputs=3:normalize=0" in filters
    assert "adelay=120:all=1" in filters
    assert "adelay=20120:all=1" in filters
    assert "adelay=38120:all=1" in filters
    assert "atempo" not in filters
    assert "-ss" not in command
    assert command[command.index("-t")+1] == "55.0"


@pytest.fixture
def history_cache(tmp_path):
    folder = tmp_path / "history/gource"
    folder.mkdir(parents=True)
    history = {"head": "github-head", "commits": [{"timestamp": 100}, {"timestamp": 86500}],
        "firstDateUtc": "2025-01-01T00:00:00Z", "lastDateUtc": "2026-01-01T00:00:00Z",
        "monotonicTimestamps": True}
    write_json(folder / "manifest.json", history)
    (folder / "main.log").write_bytes(b"dated paths only")
    log_hash = preparation.digest(folder / "main.log")
    write_json(folder / "integrity.json", {"files": [{"name": name, "sha256": preparation.digest(folder/name)}
        for name in ("manifest.json", "main.log")]})
    write_json(folder / "github-source.json", {"head": "github-head", "shallow": False,
        "connectivityVerified": True, "repository": "https://github.com/owner/repo", "defaultRef": "refs/heads/main"})
    write_json(folder / "verification.json", {"head": "github-head", "exactPathReplay": True,
        "exactTreeMetadata": True, "logSha256": log_hash})
    renderer = tmp_path / "gource.exe"
    renderer.write_bytes(b"test renderer identity")
    silent = tmp_path / "renders/opening/history-35s.mp4"
    silent.parent.mkdir(parents=True)
    silent.write_bytes(b"unit fixture, not a decoded video")
    receipt = {"head": "github-head", "log_sha256": log_hash, "renderer": "unmodified Gource 0.53 Windows x64",
        "customRenderer": False, "metadataOnly": True, "fileContentsTransferred": False,
        "sourceRepository": "https://github.com/owner/repo", "sourceRef": "refs/heads/main",
        "inputDatesUtc": [history["firstDateUtc"], history["lastDateUtc"]],
        "secondsPerDay": 32, "requestedSeconds": 35, "exitCodes": {"gource": 0, "ffmpeg": 0},
        "gource": [str(renderer)], "renderer_sha256": preparation.digest(renderer),
        "video": {"sha256": preparation.digest(silent), "decoded": True, "durationSeconds": 44.03, "frames": 1321}}
    write_json(silent.with_suffix(".json"), receipt)
    return tmp_path, silent, receipt


def test_history_uses_receipted_actual_length_instead_of_cutting_requested_length(history_cache):
    root, silent, _ = history_cache
    _, receipt, _, _ = preparation.verify_history(root, silent)
    assert receipt["video"]["durationSeconds"] == 44.03
    assert receipt["requestedSeconds"] == 35


@pytest.mark.parametrize("failure", ["head", "log", "video", "renderer", "synthetic", "source_ref"])
def test_history_refuses_cache_from_another_source_or_changed_bytes(history_cache, failure):
    root, silent, receipt = history_cache
    if failure == "head":
        receipt["head"] = "different GitHub head"
    elif failure == "log":
        (root / "history/gource/main.log").write_bytes(b"other log")
    elif failure == "video":
        silent.write_bytes(b"other video")
    elif failure == "renderer":
        Path(receipt["gource"][0]).write_bytes(b"changed executable")
    elif failure == "synthetic":
        receipt["customRenderer"] = True
    else:
        receipt["sourceRef"] = "refs/heads/other"
    write_json(silent.with_suffix(".json"), receipt)
    with pytest.raises(ValueError):
        preparation.verify_history(root, silent)


def test_main_refuses_old_narration_without_starting_any_media_process(narrated, monkeypatch):
    root, screenplay, narration = narrated
    screenplay["scenes"][0]["speech"] = "A new authorized editorial version."
    write_json(root / "screenplay.json", screenplay)
    monkeypatch.setattr(preparation, "HERE", root)
    monkeypatch.setattr(preparation, "OUTPUT", root / "renders/opening")
    def unexpected(*args, **kwargs):
        pytest.fail("Missing speech must fail before FFmpeg, Gource or Qt preparation")
    monkeypatch.setattr(preparation, "run", unexpected)
    monkeypatch.setattr(preparation, "prepare_cards", unexpected)
    with pytest.raises(ValueError, match="exact cached speech"):
        preparation.main(["--reuse-history", "--narration", "draft"])
    assert not (root / "renders/opening").exists()


def test_render_manifest_records_new_screenplay_and_actual_timings_with_v1_contract(narrated, monkeypatch):
    root, screenplay, narration = narrated
    output = root / "renders/opening"
    output.mkdir(parents=True)
    silent = output / "history-35s.mp4"
    silent.write_bytes(b"cached source video")
    monkeypatch.setattr(preparation, "HERE", root)
    monkeypatch.setattr(preparation, "OUTPUT", output)
    monkeypatch.setattr(preparation, "verify_photos", lambda _: [{"file": "parts-01.png"}, {"file": "parts-03.png"}])
    history = {"head": "head", "firstDateUtc": "2025-06-15", "lastDateUtc": "2026-09-24"}
    receipt = {"video": {"frames": 1321, "durationSeconds": 44.03}, "log_sha256": "log",
               "renderer_sha256": "renderer", "sourceRepository": "https://github.com/source"}
    monkeypatch.setattr(preparation, "verify_history", lambda *args: (history, receipt, 1, 32))
    monkeypatch.setattr(preparation, "prepare_cards", lambda *args: [output / f"card-{i}.png" for i in range(5)])
    monkeypatch.setattr(preparation.imageio_ffmpeg, "get_ffmpeg_exe", lambda: "ffmpeg")
    monkeypatch.setattr(preparation.imageio_ffmpeg, "count_frames_and_secs",
        lambda path: (1321, 44.03) if path.endswith("history-35s.mp4") else (1650, 55.0))
    def fake_media(command, **kwargs):
        if command[-1] != "-":
            Path(command[-1]).write_bytes(b"encoded media fixture")
        return SimpleNamespace(stderr=b"Video: h264; Audio: aac")
    monkeypatch.setattr(preparation, "run", fake_media)
    preparation.main(["--reuse-history", "--narration", "draft"])
    manifest = preparation.read_json(output / "manifest.json")
    assert manifest["format"] == "screph.intro-film.opening.v1"
    assert manifest["screenplay"]["sha256"] == preparation.digest(root / "screenplay.json")
    assert manifest["screenplay"]["version"] == "2.0-test"
    assert [row["offset_seconds"] for row in manifest["screenplay"]["scenes"]] == [0, 20, 38]
    assert manifest["history"]["source_range_seconds"] == [0, 44.03]
    assert manifest["history"]["offset_seconds"] == 20
    assert manifest["history"]["duration_seconds"] == 35
    assert manifest["narration"]["speed"] == 1
    assert manifest["video"]["duration_seconds"] == 55
