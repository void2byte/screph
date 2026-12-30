from defusedxml.ElementTree import parse

from i18n.tools.llm_translator.extract_strings import extract_strings_for_translation
from i18n.tools.llm_translator.insert_translations import insert_translations_from_file


def test_translation_exchange_preserves_exact_source_after_reordering(tmp_path):
    catalog = tmp_path / "example.ts"
    prompts = tmp_path / "for_translation.txt"
    mapping = tmp_path / "source_mapping.txt"
    answers = tmp_path / "translated.txt"
    messages = [
        '<message><source> Label </source><translation type="unfinished"/></message>',
        '<message><source>Label</source><translation type="unfinished"/></message>',
        '<message><source>a|b\nc</source></message>',
        r'<message><source>a|b\nc</source><translation/></message>',
        '<message><source>Done</source><translation>Ready</translation></message>',
    ]

    def write_catalog(rows):
        catalog.write_text(
            "<TS><context><name>A|B</name>" + "".join(rows) + "</context></TS>", encoding="utf-8"
        )

    write_catalog(messages)
    extract_strings_for_translation(catalog, prompts, mapping)
    assert prompts.read_text(encoding="utf-8").splitlines() == [
        "1:  Label ", "2: Label", r"3: a|b\nc", r"4: a|b\\nc",
    ]
    answers.write_text("1:  Title \n2: Title\n3: x|y\\nz\n4: x|y\\\\nz\n", encoding="utf-8")
    write_catalog(reversed(messages))
    insert_translations_from_file(catalog, answers, mapping)
    assert [row.findtext("translation") for row in parse(catalog).findall("context/message")] == [
        "Ready", r"x|y\nz", "x|y\nz", "Title", " Title ",
    ]
