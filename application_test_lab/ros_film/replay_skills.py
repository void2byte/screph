"""Select the recorded builtin catalog through scoped settings, without changing skills."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path


def recorded_skill_rules(directory, manifest_sha256, previous):
    from .auto_tune_runtime import read_bounded
    from .agent_recording_runtime import FORMAT
    from runtime.agent_skills.packages import builtin_entries
    root = Path(directory)
    raw = read_bounded(root / "recording.json", 4_000_000)
    if sha256(raw).hexdigest() != manifest_sha256:
        raise ValueError("Recorded skill catalog requires the pinned recording")
    document = json.loads(raw)
    if document["format"] != FORMAT or document["calls"][0]["file"] != "call-01.json":
        raise ValueError("Unexpected recording catalog source")
    raw = read_bounded(root / "call-01.json", 4_000_000)
    if sha256(raw).hexdigest() != document["calls"][0]["sha256"]:
        raise ValueError("Recorded skill catalog source changed")
    rows = json.loads(json.loads(raw)["request"]["system_prompt"].rsplit("\n", 1)[1])
    recorded = {row["name"]: row for row in rows if row["source"] == "builtin"}
    entries, errors = builtin_entries()
    if errors:
        raise ValueError("Current builtin catalog has invalid entries")
    rules = deepcopy(previous)
    found = set()
    for entry in entries:
        if entry.name not in recorded:
            rules[entry.id] = {**rules.get(entry.id, {}), "enabled": False}
            continue
        found.add(entry.name)
        metadata = dict(name=entry.name, description=entry.description, source=entry.scope,
                        modes=list(entry.modes), stages=list(entry.stages), agents=list(entry.agents),
                        version=entry.version)
        if metadata != {key: value for key, value in recorded[entry.name].items() if key != "skill_ref"}:
            raise ValueError("Recorded builtin skill guidance changed: " + entry.name)
    if found != set(recorded):
        raise ValueError("A recorded builtin skill is missing")
    return rules
