"""Finite film translations; verified originals remain the execution authority."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

from application_test_lab.recorded_agent_demo.contracts import digest_text, MAX_TEXT
from application_test_lab.recorded_agent_demo.display import RecordedReplyDisplay

FORMAT = "screph.intro-film-recording-translations.v1"
RECORDING_IDS = {"film-parts-cv", "film-parts-code", "film-banana-people"}
ENTRY_KEYS = {"source_recording_sha256", "source_prompt_sha256", "source_answer_sha256",
              "prompt", "answer", "prompt_sha256", "answer_sha256"}
REGION_LABELS = {"1": ("Бананы", "бананы", "Bananas", "bananas"),
                 "2": ("Человек", "человек", "Person", "person")}


def localized_film(ex):
    locale = ex.parameters.get("narration_locale", "ru-RU")
    if locale not in {"ru-RU", "en-US", "zh-CN"}:
        raise ValueError("Unsupported film recording locale")
    return locale != "ru-RU"


def translated_reply(ex, reply, *, path=None):
    """Fail closed on a changed archive or incomplete authored translation."""
    if not localized_film(ex):
        return None
    locale = ex.parameters["narration_locale"]
    path = Path(path) if path is not None else (
        Path(__file__).resolve().parents[2] / f"experiments/intro_film/translations/agent-replies.{locale}.json")
    raw = path.read_bytes()
    if len(raw) > 512_000:
        raise ValueError("Film recording translations exceed their bound")
    document = json.loads(raw)
    if (not isinstance(document, dict) or set(document) != {"format", "locale", "authorship", "recordings"}
            or document["format"] != FORMAT or document["locale"] != locale
            or document["authorship"] != ("Authored English display translation; not original agent output." if locale == "en-US" else "Authored Chinese display translation; not original agent output.")
            or not isinstance(document["recordings"], dict)
            or set(document["recordings"]) != RECORDING_IDS):
        raise ValueError("Unknown or incomplete film recording translation companion")
    for row in document["recordings"].values():
        if not isinstance(row, dict) or set(row) != ENTRY_KEYS:
            raise ValueError("Unexpected film recording translation fields")
        for key in ENTRY_KEYS - {"prompt", "answer"}:
            value = row[key]
            if (not isinstance(value, str) or len(value) != 64
                    or any(char not in "0123456789abcdef" for char in value)):
                raise ValueError("Invalid film translation integrity hash")
        for key in ("prompt", "answer"):
            value = row[key]
            if (not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT
                    or any(ord(char) < 32 and char not in "\n\r\t" for char in value)
                    or digest_text(value) != row[key + "_sha256"]):
                raise ValueError("Film translation text differs from its integrity hash")
    if reply.recording_id not in RECORDING_IDS:
        raise ValueError("No English companion for this film recording")
    row = document["recordings"][reply.recording_id]
    display = RecordedReplyDisplay(locale, row["prompt"], row["answer"],
        row["source_recording_sha256"], row["source_prompt_sha256"],
        row["source_answer_sha256"], sha256(raw).hexdigest())
    display.verify_source(reply)
    if reply.recording_id == "film-parts-code":
        # Translating prose never licenses rewriting the recorded program.
        if display.answer.partition("```python")[2] != reply.answer.partition("```python")[2]:
            raise ValueError("Film translation altered the original recorded program")
    return display


def annotation_display_regions(ex, document):
    """Authored labels for the owned replay copy; geometry is copied exactly."""
    regions = deepcopy(document["regions"])
    if not localized_film(ex):
        return regions
    if {row["id"] for row in regions} != set(REGION_LABELS):
        raise ValueError("English annotation labels require the reviewed two-region recording")
    for row in regions:
        source_name, source_class, name, class_label = REGION_LABELS[row["id"]]
        if (row["name"], row["class_label"]) != (source_name, source_class):
            raise ValueError("Recorded annotation labels changed before translation")
        if ex.parameters["narration_locale"] == "zh-CN":
            name = class_label = {"1": "香蕉", "2": "人物"}[row["id"]]
        row.update(name=name, class_label=class_label)
    return regions


def localize_annotation_copy(ex, canonical, document):
    """Change only names in a disposable canonical copy before native load."""
    regions = annotation_display_regions(ex, document)
    if not localized_film(ex):
        return regions, None
    canonical = Path(canonical).resolve(strict=True)
    if not canonical.is_relative_to(ex.output.resolve()):
        raise ValueError("Annotation translation must stay in the owned replay output")
    raw = canonical.read_bytes()
    expected_hash = document["project"]["canonical_sha256"]
    if sha256(raw).hexdigest() != expected_hash:
        raise ValueError("Annotation copy changed before label translation")
    payload = json.loads(raw)
    source_payload = deepcopy(payload)
    by_id = {str(row["id"]): row for row in payload["gui_elements"]}
    from .agent_recordings.annotation_contract import inert_regions
    if inert_regions([by_id[row["id"]] for row in document["regions"]]) != document["regions"]:
        raise ValueError("Annotation copy differs from the verified recording")
    for row in regions:
        element = by_id[row["id"]]
        element["name"] = row["name"]
        element["properties"]["agent_region"]["class_label"] = row["class_label"]
    # Reverse exactly the two declared labels to prove there is no other edit.
    restored = deepcopy(payload)
    restored_by_id = {str(row["id"]): row for row in restored["gui_elements"]}
    for row in document["regions"]:
        restored_by_id[row["id"]]["name"] = row["name"]
        restored_by_id[row["id"]]["properties"]["agent_region"]["class_label"] = row["class_label"]
    if restored != source_payload:
        raise ValueError("Annotation translation changed non-label project data")
    data = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    canonical.write_bytes(data)
    receipt = dict(mode="authored_translation", locale=ex.parameters["narration_locale"], original_agent_output=False,
        source_canonical_sha256=expected_hash, display_canonical_sha256=sha256(data).hexdigest(),
        working_copy=str(canonical), archive_modified=False, geometry_unchanged=True,
        labels=[dict(id=row["id"], source_name=source["name"], name=row["name"],
                     source_class_label=source["class_label"], class_label=row["class_label"])
                for source, row in zip(document["regions"], regions, strict=True)])
    return regions, receipt
