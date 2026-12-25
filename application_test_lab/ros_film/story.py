"""Exact authored speech, with result claims gated by native scene readiness."""
from hashlib import sha256
import json
from pathlib import Path

SCREENPLAY = Path(__file__).resolve().parents[2] / "experiments/ros_film/screenplay.json"
PREPARED_NYLA = SCREENPLAY.with_name("screenplay-nyla-3.2.json")
PREPARED_NYLA_SHA256 = "993e24e1048a0d2ac9362ed193bdf8069af87db0fdf7b92bf3b8c0474884153c"
SURFACES = tuple("ros-film-" + key for key in (
    "01", "02", "02s", "03", "05c", "05d", "05e", "04c", "04d", "06a", "06x", "06b", "07c", "08"))
ACTION_BEATS = {"05d": "agent_request", "04c": "inspect_pipeline",
                "06a": "save_package", "06x": "start_external_ros"}
CONTINUATION_IDLE_SECONDS = 2.0


def speech_entries(document):
    """One ordered catalogue for scene descriptions and finite action-bound speech."""
    for scene in document["scenes"]:
        yield dict(scene_id=scene["id"], text=scene["speech"])
        for beat in scene.get("speechBeats", []):
            if (ACTION_BEATS.get(scene["id"]) != beat.get("id")
                    or any(not isinstance(beat.get(key), str) or not beat[key].strip()
                           for key in ("screenText", "speech"))):
                raise ValueError("Unsupported or incomplete ROS action speech beat")
            yield dict(scene_id=scene["id"] + ":" + beat["id"], text=beat["speech"])
            continuations = beat.get("continuations", [])
            if not isinstance(continuations, list) or len(continuations) > 6:
                raise ValueError("ROS action continuations exceed their finite budget")
            ids = set()
            for continuation in continuations:
                identity = continuation.get("id")
                if (not isinstance(identity, str) or not identity.isidentifier() or identity in ids
                        or any(not isinstance(continuation.get(key), str) or not continuation[key].strip()
                               for key in ("screenText", "speech"))):
                    raise ValueError("Invalid contextual ROS continuation")
                ids.add(identity)
                yield dict(scene_id=scene["id"] + ":" + beat["id"] + ":" + identity,
                           text=continuation["speech"], optional=True)


def screenplay(profile="current", locale="ru-RU"):
    if profile not in ("current", "nyla-3.2"):
        raise ValueError("Unknown ROS screenplay profile: " + str(profile))
    if locale not in ("ru-RU", "zh-CN") or (locale != "ru-RU" and profile != "current"):
        raise ValueError("Unsupported ROS film locale/profile")
    path = SCREENPLAY.with_name(f"screenplay.{locale}.json") if locale != "ru-RU" else (SCREENPLAY if profile == "current" else PREPARED_NYLA)
    raw = path.read_bytes()
    if len(raw) > 256_000:
        raise ValueError("ROS screenplay exceeds document limit")
    if profile == "nyla-3.2" and sha256(raw).hexdigest() != PREPARED_NYLA_SHA256:
        raise ValueError("Prepared Nyla screenplay differs from its frozen source")
    document = json.loads(raw)
    if locale != "ru-RU" and (document.get("language") != locale or document.get("source_sha256") != sha256(SCREENPLAY.read_bytes()).hexdigest()):
        raise ValueError("ROS translation differs from its current source")
    scenes = document["scenes"]
    if tuple("ros-film-" + item["id"] for item in scenes) != SURFACES:
        raise ValueError("ROS screenplay does not match its finite native scene handlers")
    for item in scenes:
        if any(not isinstance(item.get(key), str) or not item[key].strip()
               for key in ("title", "screenText", "speech")):
            raise ValueError("Every ROS scene requires separate visible and spoken text")
        beats = item.get("speechBeats", [])
        if len(beats) != int(profile == "current" and item["id"] in ACTION_BEATS):
            raise ValueError("Every authored ROS action requires exactly one speech beat")
    list(speech_entries(document))
    return document, sha256(raw).hexdigest()


def recorded_speech_entries(document, beats):
    """Require every main clip and the attested prefix of each contextual queue."""
    from application_test_lab.narration import text_key
    list(speech_entries(document))
    expected_scenes = [scene["id"] for scene in document["scenes"] if scene.get("speechBeats")]
    if [row["scene"] for row in beats] != expected_scenes:
        raise ValueError("Recorded ROS action speech does not match the screenplay")
    by_scene = {row["scene"]: row for row in beats}
    for scene in document["scenes"]:
        yield dict(scene_id=scene["id"], text=scene["speech"])
        for beat in scene.get("speechBeats", []):
            row = by_scene[scene["id"]]
            if row["beat"] != beat["id"] or row["clip"] != text_key(beat["speech"]):
                raise ValueError("Recorded action phrase differs from the screenplay")
            prefix = scene["id"] + ":" + beat["id"]
            yield dict(scene_id=prefix, text=beat["speech"])
            authored = beat.get("continuations", [])
            played = row.get("continuations", [])
            if not isinstance(played, list) or len(played) > len(authored):
                raise ValueError("Recorded contextual speech exceeds the authored queue")
            if authored and row.get("continuations_skipped") != [item["id"] for item in authored[len(played):]]:
                raise ValueError("Unplayed contextual speech lacks an explicit readiness decision")
            previous_end = row.get("primary_completed_s", 0)
            for actual, item in zip(played, authored):
                if (actual["id"] != item["id"] or actual["clip"] != text_key(item["speech"])
                        or actual["status"] != "completed"
                        or actual["started_s"] < previous_end + CONTINUATION_IDLE_SECONDS - .01
                        or actual["started_s"] > row["operation_completed_s"]
                        or not actual["started_s"] <= actual["completed_s"] <= row["completed_s"]):
                    raise ValueError("Contextual speech order, context or readiness evidence is invalid")
                previous_end = actual["completed_s"]
                yield dict(scene_id=prefix + ":" + item["id"], text=item["speech"], optional=True)


def attach_narration(ex):
    if ex.parameters.get("narration_enabled"):
        from application_test_lab.narration import DemoNarration, narration_asset, normalized_text
        root = ex.parameters.get("narration_asset_root")
        if not root:
            raise ValueError("ROS film narration requires prepared narration_asset_root")
        locale = ex.parameters.get("narration_locale", "ru-RU")
        document, _ = screenplay(ex.parameters.get("screenplay_profile", "current"), locale)
        expected = {normalized_text(item["text"]) for item in speech_entries(document)}
        for text in expected:
            narration_asset(text, Path(root), locale=locale)
        def resolver(text, language):
            text = normalized_text(text)
            if language != locale or text not in expected:
                raise ValueError("Speech does not belong to the ROS screenplay")
            return text
        ex.demo_narration = DemoNarration(ex, asset_directory=root, text_resolver=resolver)
    return ex


def present_story(ex, navigation):
    from application_test_lab.demo_script_runtime import run_scene
    profile = ex.parameters.get("screenplay_profile", "current")
    document, digest = screenplay(profile, ex.parameters.get("narration_locale", "ru-RU"))
    ex.final_evidence.update(screenplay_sha256=digest, story_version=document.get("version"),
                             screenplay_profile=profile, model_requests=0, overview_scenes=[])
    handlers = navigation.handlers()
    if tuple(handlers) != SURFACES:
        raise ValueError("Missing native ROS film scene")
    # A dependent claim never follows a failed operation. The ordinary journey
    # records the failure and performs cleanup; it does not narrate success.
    for index, item in enumerate(document["scenes"], 1):
        key = "ros-film-" + item["id"]
        ex.recording.check()
        ex.recording.start_step({"id": key}, item["speech"], record=True)
        try:
            preparation = navigation.preparations().get(key)
            if preparation is not None:
                yield from preparation()
            actions = yield from run_scene(ex, key, handlers[key], defaults=dict(
                title=item["title"], visual_text=item["screenText"], speech_text=item["speech"],
                minimum_seconds=item.get("durationSeconds", 0),
                commands=([{"kind": "action"}, {"kind": "narration"}] if item.get("narrationAfterAction")
                          else [{"kind": "narration"}, {"kind": "action"}])),
                present=lambda values: ex.presentation.present(values["title"], values["visual_text"]))
            ex.recording.check()
            screenshot = ex.screenshot(key) if ex.parameters["screenshots"] else ""
            ex.final_evidence["overview_scenes"].append(dict(surface=key, status="passed",
                title=item["title"], actions=actions, screenshot=screenshot))
        except Exception as error:
            ex.final_evidence["overview_scenes"].append(dict(surface=key, status="failed",
                title=item["title"], error=str(error)))
            raise
        finally:
            ex.recording.end_step()
        ex.progress.emit(round(index / len(SURFACES) * 95), item["title"])
