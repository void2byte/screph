"""The published Qt catalogs hold no texts of closed files."""

from pathlib import Path

import pytest

pytestmark = pytest.mark.build_tooling

CATALOG = """<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE TS>
<TS version="2.1" language="en_US" sourcelanguage="ru_RU">
<context>
    <name>Window</name>
    <message>
        <location filename="../gui/window.py" line="3"/>
        <location filename="../ops_center/window.py" line="7"/>
        <source>Сохранить</source>
        <translation>Save</translation>
    </message>
    <message numerus="yes">
        <location filename="../ops_center/window.py" line="9"/>
        <source>Выложить сайт</source>
        <translation><numerusform>Deploy the site</numerusform></translation>
    </message>
</context>
<context>
    <name>SiteAdmin</name>
    <message>
        <location filename="../ops_center/admin.py" line="1"/>
        <source>Пользователи сайта</source>
        <translation>Site users</translation>
    </message>
</context>
</TS>
"""


def test_only_texts_of_published_files_stay(tmp_path: Path) -> None:
    from PySide6.QtCore import QTranslator

    from scripts.public_export_catalogs import (
        compiled_catalog, is_shared_catalog, published_catalog,
    )

    text = published_catalog(CATALOG.encode("utf-8"), {"gui/window.py"})
    assert b"gui/window.py" in text and b"Save" in text
    for closed in (b"ops_center", b"Deploy", b"SiteAdmin", b"Site users"):
        assert closed not in text
    compiled = tmp_path / "catalog.qm"
    compiled.write_bytes(compiled_catalog(text))
    translator = QTranslator()
    assert translator.load(str(compiled))
    assert translator.translate("Window", "Сохранить") == "Save"
    assert not translator.translate("SiteAdmin", "Пользователи сайта")
    assert is_shared_catalog("i18n/en_US_auto.qm")
    assert not is_shared_catalog("cnc_runtime/assets/i18n/cnc_en_US.ts")
