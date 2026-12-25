"""Derive film coverage from actual native outcomes, never planned labels."""
from .story import ROUTES, beats, screenplay


def coverage(report):
    locales = {row.get("evidence", {}).get("story_locale", "ru-RU")
               for row in report.get("results", []) if row.get("scenario_id") in ROUTES}
    if len(locales) != 1:
        raise ValueError("A film report must use exactly one screenplay locale")
    locale = next(iter(locales))
    document, digest = screenplay(locale)
    actual = {}
    evidence = [row.get("evidence", {}) for row in report.get("results", [])]
    for item in evidence:
        if item.get("screenplay_sha256") != digest:
            continue
        for row in item.get("overview_scenes", []):
            actual[row["surface"]] = row.get("status", "unknown")
    scenes = []
    for identity in ROUTES:
        expected = beats(identity, locale)
        for source_id in ROUTES[identity]:
            required = [beat.surface for beat in expected if beat.source_id == source_id]
            statuses = [actual.get(key, "not_run") for key in required]
            status = "passed" if all(s == "passed" for s in statuses) else "failed" if "failed" in statuses else "not_run"
            scenes.append(dict(id=source_id, status=status, beats=required))
    return dict(story_version=document["version"], screenplay_sha256=digest, story_locale=locale, native_story_scenes=scenes,
        native_story_complete=all(row["status"] == "passed" for row in scenes),
        explorer_automation_performed=any(item.get("explorer_automation", {}).get("performed_in_this_show") is True for item in evidence),
        annotation_dataset_imported=any(bool(item.get("annotation_dataset")) for item in evidence))
