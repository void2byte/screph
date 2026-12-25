import json
from dataclasses import replace
from pathlib import Path

from application_test_lab.demonstrations import DEMONSTRATIONS
from gui.docs import data
from gui.docs.demo_topics import DOCUMENTATION_DEMONSTRATIONS, demonstrations_for_topic


def _pages():
    bundle = json.loads(Path("runtime/docs/documentation_cache.json").read_text(encoding="utf-8"))
    return {page["key"]: data.DocPage(
        page["key"], page["template_rel_path"], page["titles"], page["html"],
        tuple(data.DocSection(section["anchor"], section["titles"]) for section in page["sections"]),
    ) for page in bundle["pages"]}


def test_recommendations_reference_existing_help_topics_and_demonstrations():
    pages = _pages()
    catalog = {demo.scenario_id for demo in DEMONSTRATIONS}
    assert set(DOCUMENTATION_DEMONSTRATIONS) <= pages.keys()
    for page_key, topics in DOCUMENTATION_DEMONSTRATIONS.items():
        page = pages[page_key]
        headings = {section.titles["en"] for section in page.sections}
        assert topics.keys() - {None} <= headings
        for ids in topics.values():
            assert ids and len(set(ids)) == len(ids)
            assert set(ids) <= catalog


def test_section_reordering_and_language_do_not_reassign_demonstrations():
    page = _pages()["capture_manual"]
    timeline = next(section for section in page.sections if section.titles["en"] == "Timeline")
    expected = demonstrations_for_topic(page, timeline.anchor)
    assert "demo.video-import" in expected
    moved = replace(timeline, anchor="desktop-section-20")
    page = replace(page, sections=(moved,))
    assert demonstrations_for_topic(page, moved.anchor) == expected
    assert demonstrations_for_topic(page, timeline.anchor) == ()
    renamed = replace(moved, titles={**moved.titles, "en": "A different subject"})
    assert demonstrations_for_topic(replace(page, sections=(renamed,)), renamed.anchor) == ()


def test_hidden_codegen_section_does_not_offer_related_demonstrations(monkeypatch):
    page = _pages()["user_manual"]
    code = next(section for section in page.sections if section.titles["en"] == "Screph Code")
    assert "demo.project-code" in demonstrations_for_topic(page, code.anchor)
    monkeypatch.setattr(data, "is_codegen_mode_available", lambda: False)
    filtered = data._filter_doc_page_for_capabilities(page)
    assert demonstrations_for_topic(filtered, code.anchor) == ()
    assert "demo.project-code" not in demonstrations_for_topic(filtered, None)
