"""Verified saved-run membership shared by ROS export and its selection UI."""
from __future__ import annotations

import json


def matching_code_subjects(project, delivery, sources, subject_id):
    selected = [row for row in project.get("gui_elements", ())
                if isinstance(row, dict) and subject_id in (row.get("id"), row.get("uuid_val"))]
    if len(selected) != 1 or not selected[0].get("uuid_val"):
        return []
    row = selected[0]
    entity_ref = f"gui_elements:{row['id']}"
    matches = []
    for item in delivery.index["subjects"]:
        manifest = json.loads(sources[item["manifest_ref"]])
        source = manifest.get("input", {})
        code_id = item["subject_id"]
        run_id = source.get("run_id")
        if (not isinstance(run_id, str) or not run_id or code_id != "run:" + run_id
                or manifest.get("subject_id") != code_id
                or entity_ref not in source.get("entity_refs", ())
                or source.get("entity_identities", {}).get(entity_ref) != row["uuid_val"]):
            continue
        methods = list(dict.fromkeys(entry["method_id"] for entry in manifest.get("source_map", ())
                                     if isinstance(entry, dict) and entry.get("method_id")))
        matches.append({"id": code_id, "run_id": run_id, "methods": methods})
    return matches
