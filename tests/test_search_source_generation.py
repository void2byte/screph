from gui.search._rebuild_data import build_entries, source_labels
from gui.search import index as search_index


def test_search_uses_current_source_and_does_not_restore_stale_catalog_label(tmp_path):
    source = tmp_path / "settings.py"
    source.write_text('class IdeInteractionTab:\n    def setup(self):\n        self.tr("Новая область")\n', encoding="utf-8")
    labels = source_labels([source])
    entries, translations = build_entries(
        labels,
        {("IdeInteractionTab", "Старый ROI"): "Old ROI"},
        {("IdeInteractionTab", "Новая область"): "新区域"},
    )
    assert any(row[0] == "Новая область" and row[1] == "" for row in entries)
    assert not any(row[0] == "Старый ROI" for row in entries)
    assert translations[("Новая область", 8)] == ("新区域",)


def test_chinese_search_keeps_the_original_widget_key_and_page(monkeypatch):
    monkeypatch.setattr(search_index, "ENTRIES", [("Область", "Area", 8, True, "Код и IDE")])
    monkeypatch.setattr(search_index, "EXTRA_TRANSLATIONS", {("Область", 8): ("区域",)})
    # The entry needs a navigation target; the generated data no longer has this label.
    monkeypatch.setattr(search_index, "TARGET_CONTEXTS", {("Область", 8): ("IdeInteractionTab",)})
    index = search_index.SettingsSearchIndex()
    result = index.search("区域")
    assert len(result) == 1 and result[0].score == 100
    assert result[0].entry.source_text == "Область"
    assert result[0].entry.page_index == 8
    assert index.entry_count == 1


def test_current_root_label_keeps_english_alias_before_catalog_translation():
    key = ("AIAgentSettingsTab", "Агенты")
    for english, expected in (({}, "Agents"), ({key: "AI agents"}, "AI agents")):
        entries, _ = build_entries({key}, english, {})
        roots = [row for row in entries if (row[0], row[2]) == ("Агенты", 14)]
        assert len(roots) == 1
        assert roots[0][1] == expected


def test_generated_index_keeps_english_aliases_of_named_roots():
    from gui.search._rebuild_data import ROOT_ENTRIES

    index = search_index.SettingsSearchIndex()
    for source, english, page, _is_label, _display in ROOT_ENTRIES:
        assert any(
            (result.entry.source_text, result.entry.page_index) == (source, page)
            for result in index.search(english)
        ), (source, english, page)


def test_agent_skills_generated_search_route_is_an_agent_inner_section():
    from gui.search import data
    from gui.search import _rebuild_data as generator

    entries, _ = build_entries(
        {("AIAgentSettingsTab", "Навыки"), ("SkillPolicyEditor", "Доступность навыков")}, {}, {}
    )
    for label in ("Навыки", "Доступность навыков", "Навыки агентов"):
        row = next(row for row in entries if row[0] == label)
        assert row[2] == 17
        assert row[4] == "Агенты > Навыки"
    assert data.PAGE_ATTRS[17] == generator.PAGE_ATTRS[17] == "agent_settings_tab"
    assert data.PAGE_SECTIONS[17] == generator.PAGE_SECTIONS[17] == "skills"
    assert data.PAGE_SECTIONS[14] == generator.PAGE_SECTIONS[14] == "settings"
