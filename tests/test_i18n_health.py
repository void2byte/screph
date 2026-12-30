from __future__ import annotations

import importlib.util
import re
import sys
from collections import Counter
from pathlib import Path

from defusedxml import ElementTree as ET


def _load_module():
    module_path = Path("i18n/tools/check_i18n_health.py").resolve()
    spec = importlib.util.spec_from_file_location("check_i18n_health", module_path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_source_scan_prunes_ignored_directories(tmp_path, monkeypatch):
    module = _load_module()
    (tmp_path / ".gitignore").write_text(".build/\ncache/\n", encoding="utf-8")
    excluded = [".build", "cache", ".venv", "tests", "WebSite", "i18n/tools"]
    for name in excluded:
        directory = tmp_path / name
        directory.mkdir(parents=True)
        (directory / "ignored.py").write_text("pass", encoding="utf-8")
    source = tmp_path / "gui" / "panel.py"
    source.parent.mkdir()
    source.write_text("pass", encoding="utf-8")
    visited = []
    original_walk = module.os.walk

    def recording_walk(*args, **kwargs):
        for root, dirs, files in original_walk(*args, **kwargs):
            visited.append(Path(root).relative_to(tmp_path).as_posix())
            yield root, dirs, files

    monkeypatch.setattr(module.os, "walk", recording_walk)
    assert list(module.iter_python_sources(tmp_path)) == [source]
    assert not set(excluded).intersection(visited)


def test_extract_translatable_entries_and_dynamic_warnings():
    module = _load_module()
    source_text = """
from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP
from PySide6.QtWidgets import QWidget

class DemoWidget(QWidget):
    SOURCE_TYPES = (
        ("screen", QT_TRANSLATE_NOOP("DemoWidget", "Экран")),
    )

    def build(self, label, name):
        self.setWindowTitle(self.tr("Превью"))
        self.setToolTip(QCoreApplication.translate("DemoWidget", "Источник"))
        self.status = self.tr(f"Ошибка: {name}")
        self.value = self.tr(label)
"""
    references, warnings = module.extract_translatable_entries(
        source_text,
        "demo.py",
    )

    extracted = {(item.context, item.source) for item in references}
    assert extracted == {
        ("DemoWidget", "Экран"),
        ("DemoWidget", "Превью"),
        ("DemoWidget", "Источник"),
    }

    warning_messages = [item.message for item in warnings]
    assert any("Non-literal tr() call" in message for message in warning_messages)


def test_message_helper_counts_as_a_translatable_text():
    module = _load_module()
    references, warnings = module.extract_translatable_entries(
        """
from screph_process.messages import translate

def load(path, context, text):
    translate(context, text)
    raise RuntimeError(translate("CVMessages", "Нет файла {path}").format(path=path))
""",
        "demo.py",
    )

    assert [(item.context, item.source) for item in references] == [
        ("CVMessages", "Нет файла {path}")
    ]
    assert not warnings


def test_find_missing_entries_uses_context_and_source_pairs():
    module = _load_module()
    references = [
        module.CatalogReference("DemoWidget", "Экран", "demo.py", 5, "noop"),
        module.CatalogReference("DemoWidget", "Превью", "demo.py", 9, "tr"),
        module.CatalogReference("DemoWidget", "Источник", "demo.py", 10, "translate"),
    ]
    catalog_entries = {
        ("DemoWidget", "Превью"),
    }

    missing = module.find_missing_entries(references, catalog_entries)
    assert [(item.context, item.source) for item in missing] == [
        ("DemoWidget", "Экран"),
        ("DemoWidget", "Источник"),
    ]


def test_rejects_legacy_translation_wrappers():
    module = _load_module()
    source_text = '''
from PySide6.QtCore import QCoreApplication

def _tr(text: str) -> str:
    return QCoreApplication.translate("StableModuleContext", text)

def show(source: str) -> tuple[str, str]:
    return _tr("Видимый текст"), _tr(source)
'''

    references, warnings = module.extract_translatable_entries(
        source_text,
        "legacy_module.py",
    )

    # The text is reported in the context used at run time, so a missing translation is seen.
    assert [(item.context, item.source) for item in references] == [
        ("StableModuleContext", "Видимый текст")
    ]
    assert any("Legacy _tr wrappers" in item.message for item in warnings)


def test_texts_behind_a_local_lambda_are_checked_in_its_context():
    module = _load_module()
    references, _warnings = module.extract_translatable_entries(
        """
from PySide6.QtCore import QCoreApplication

CONTEXT = "OverviewCase"

def build(ready):
    tr = lambda text: QCoreApplication.translate(CONTEXT, text)
    return tr("Готово") if ready else tr("Ожидание" if ready is None else "Ошибка")
""",
        "demo.py",
    )

    assert {(item.context, item.source) for item in references} == {
        ("OverviewCase", "Готово"),
        ("OverviewCase", "Ожидание"),
        ("OverviewCase", "Ошибка"),
    }


def test_warns_about_direct_cyrillic_ui_text():
    module = _load_module()
    source_text = '''
from PySide6.QtWidgets import QLabel

class DemoWidget:
    def build(self, parent):
        raw = QLabel("Непереведённая строка", parent)
        translated = QLabel(self.tr("Переведённая строка"), parent)
        return raw, translated
'''

    _references, warnings = module.extract_translatable_entries(
        source_text,
        "direct_ui_text.py",
    )

    direct_warnings = [
        item for item in warnings if "Direct Cyrillic UI text" in item.message
    ]
    assert len(direct_warnings) == 1
    assert "Непереведённая строка" in direct_warnings[0].expression


def test_warns_about_direct_cyrillic_dialog_and_form_labels():
    module = _load_module()
    source_text = '''
from PySide6.QtWidgets import QFileDialog, QFormLayout, QLineEdit, QMessageBox

class DemoWidget:
    def build(self):
        form = QFormLayout()
        form.addRow("Параметр", QLineEdit())
        QMessageBox.warning(self, "Ошибка", "Проверьте параметры")
        QFileDialog.getOpenFileName(self, "Выберите файл", "", "Все файлы (*)")
'''

    _references, warnings = module.extract_translatable_entries(
        source_text,
        "direct_dialog_text.py",
    )

    direct_warnings = [
        item for item in warnings if "Direct Cyrillic UI text" in item.message
    ]
    assert len(direct_warnings) == 3


def test_warns_about_direct_alphabetic_ui_text_but_allows_technical_tokens():
    module = _load_module()
    source_text = '''
from PySide6.QtWidgets import QLabel

class DemoWidget:
    def build(self):
        raw = QLabel("Untranslated label")
        technical = QLabel("RGB / HEX:")
        translated = QLabel(self.tr("Translated label"))
        return raw, technical, translated
'''

    _references, warnings = module.extract_translatable_entries(
        source_text,
        "direct_alphabetic_text.py",
    )

    alphabetic_warnings = [
        item for item in warnings if "Direct alphabetic UI text" in item.message
    ]
    assert len(alphabetic_warnings) == 1
    assert "Untranslated label" in alphabetic_warnings[0].expression


def test_capture_mode_catalog_marks_deferred_labels_for_lupdate():
    module = _load_module()
    catalog_path = Path("screen_selector/capture/ui/mode_catalog.py")
    references, warnings = module.extract_translatable_entries(
        catalog_path.read_text(encoding="utf-8"),
        str(catalog_path),
    )

    extracted = {(item.context, item.source) for item in references}
    assert {
        ("UIComponentsManager", "Автоматически"),
        ("UIComponentsManager", "Сохранять кадры на диск с адаптивным кэшем в памяти"),
        ("UIComponentsManager", "По таймеру"),
        ("UIComponentsManager", "Сохранять кадры по FPS-таймеру"),
        ("UIComponentsManager", "По событиям ввода"),
        ("UIComponentsManager", "Сохранять кадры вокруг событий ввода, без FPS-таймера"),
    }.issubset(extracted)
    assert not warnings


def test_learning_workspace_ui_text_is_statically_extractable():
    module = _load_module()
    warnings = []

    for source_path in (
        Path("learning_workspace/coordinator.py"),
        Path("learning_workspace/model_application_dialog.py"),
        Path("learning_workspace/training_panel.py"),
    ):
        _references, source_warnings = module.extract_translatable_entries(
            source_path.read_text(encoding="utf-8-sig"),
            source_path.as_posix(),
        )
        warnings.extend(source_warnings)

    assert not warnings, "\n".join(
        f"{item.file_path}:{item.line}: {item.message} | {item.expression}"
        for item in warnings
    )


def _format_placeholders(text: str) -> Counter[str]:
    return Counter(re.findall(r"%\d+|\{[^{}]*\}", text))


def _translation_text(node) -> str:
    """Translation as shown; a plural message counts only when every form is filled.

    lupdate puts each numerusform on its own line, so the text around the forms
    is file layout and not a part of the translation.
    """
    if node is None:
        return ""
    forms = ["".join(form.itertext()) for form in node.findall("numerusform")]
    if forms:
        return forms[0] if all(form.strip() for form in forms) else ""
    return "".join(node.itertext())


def test_english_catalog_translates_every_cyrillic_source_safely():
    root = ET.parse(Path("i18n/en_US_auto.ts")).getroot()
    missing: list[str] = []
    placeholder_mismatches: list[str] = []
    untranslated_cyrillic: list[str] = []

    for context_node in root.findall("context"):
        context = context_node.findtext("name") or "<unknown>"
        for message_node in context_node.findall("message"):
            source = message_node.findtext("source") or ""
            if not re.search(r"[А-Яа-яЁё]", source):
                continue
            translation_node = message_node.find("translation")
            translation = _translation_text(translation_node)
            key = f"{context}: {source!r}"
            if (
                translation_node is None
                or translation_node.get("type") == "unfinished"
                or not translation.strip()
            ):
                missing.append(key)
                continue
            if _format_placeholders(source) != _format_placeholders(translation):
                placeholder_mismatches.append(key)
            if re.search(r"[А-Яа-яЁё]", translation):
                untranslated_cyrillic.append(key)

    assert not missing, "Missing English translations:\n" + "\n".join(missing)
    assert not placeholder_mismatches, "Changed placeholders:\n" + "\n".join(
        placeholder_mismatches
    )
    assert not untranslated_cyrillic, "Cyrillic remains in English translations:\n" + "\n".join(
        untranslated_cyrillic
    )


def test_english_catalog_is_used_for_history_and_agent_status(qapp):
    from types import SimpleNamespace

    from PySide6.QtCore import QTranslator

    from ai_agent.ui.workspace_records import (
        _action_result_answer,
        _chat_result_status_text,
        _compact_session_row,
    )

    translator = QTranslator()
    assert translator.load(str(Path("i18n/en_US_auto.qm").resolve()))
    assert qapp.installTranslator(translator)
    try:
        # Keep a user's own words intact even when the surrounding UI changes.
        text = _compact_session_row({
            "archived": True,
            "message_count": 3,
            "last_message": {"role": "user", "content": "Мой текст"},
        })
        assert "Archived" in text
        assert "Messages: 3" in text
        assert "Last message · user" in text
        assert "Мой текст" in text
        failure = SimpleNamespace(status="failed", diagnostics={}, answer="disk full")
        assert _chat_result_status_text(failure) == "Agent error: disk full"
        answer = _action_result_answer("rollback", SimpleNamespace(message="OK"), "Edit")
        assert not re.search(r"[А-Яа-яЁё]", answer)
        assert answer.endswith(": Edit. OK")
    finally:
        qapp.removeTranslator(translator)


def _rich_text_tags(text):
    # CLI metavariables such as <package> and <file> are translatable text.
    tags = (
        r"a|address|b|big|blockquote|body|br|caption|center|cite|code|dd|dfn|div|dl|dt|em|"
        r"font|h[1-6]|head|hr|html|i|img|kbd|li|link|meta|nobr|ol|p|pre|qt|s|samp|"
        r"small|span|strong|style|sub|sup|table|tbody|td|tfoot|th|thead|title|tr|tt|u|ul|var"
    )
    return Counter(re.findall(rf"</?(?:{tags})(?=[\s/>])[^>]*>", text, re.IGNORECASE))


def test_catalog_html_validation_distinguishes_markup_from_command_arguments():
    source = '<b>Команда</b><br/>ros2 run <пакет> --profile <файл>'
    target = '<b>Command</b><br/>ros2 run <package> --profile <file>'
    assert _rich_text_tags(source) == _rich_text_tags(target)
    assert _rich_text_tags(source) != _rich_text_tags(target.replace('</b>', ''))
    assert _rich_text_tags('<a href="help">Help</a>') != _rich_text_tags(
        '<a href="other">Help</a>'
    )


def test_simplified_chinese_catalog_is_complete_and_preserves_placeholders():
    root = ET.parse(Path("i18n/zh_CN_auto.ts")).getroot()
    english_root = ET.parse(Path("i18n/en_US_auto.ts")).getroot()
    unfinished: list[str] = []
    placeholder_mismatches: list[str] = []
    line_break_mismatches: list[str] = []
    edge_whitespace_mismatches: list[str] = []
    html_mismatches: list[str] = []
    cyrillic_targets: list[str] = []
    damaged: list[str] = []

    assert root.get("language") == "zh_CN"
    assert len(root.findall(".//message")) == len(english_root.findall(".//message"))

    for context_node in root.findall("context"):
        context = context_node.findtext("name") or "<unknown>"
        for message_node in context_node.findall("message"):
            source = message_node.findtext("source") or ""
            translation_node = message_node.find("translation")
            translation = _translation_text(translation_node)
            key = f"{context}: {source!r}"
            if (
                translation_node is None
                or translation_node.get("type") == "unfinished"
                or not translation.strip()
            ):
                unfinished.append(key)
                continue
            if _format_placeholders(source) != _format_placeholders(translation):
                placeholder_mismatches.append(key)
            if source.count("\n") != translation.count("\n"):
                line_break_mismatches.append(key)
            if (source[:1].isspace(), source[-1:].isspace()) != (
                translation[:1].isspace(),
                translation[-1:].isspace(),
            ):
                edge_whitespace_mismatches.append(key)
            if _rich_text_tags(source) != _rich_text_tags(translation):
                html_mismatches.append(key)
            if re.search(r"[А-Яа-яЁё]", translation):
                cyrillic_targets.append(key)
            # Characters lost in a wrong code page are saved as question marks.
            if "??" in translation and "??" not in source:
                damaged.append(key)

    assert not damaged, "Question marks instead of Chinese text:\n" + "\n".join(damaged)
    assert not unfinished, "Missing Chinese translations:\n" + "\n".join(unfinished)
    assert not placeholder_mismatches, "Changed placeholders:\n" + "\n".join(
        placeholder_mismatches
    )
    assert not line_break_mismatches, "Changed line breaks:\n" + "\n".join(
        line_break_mismatches
    )
    assert not edge_whitespace_mismatches, "Changed edge whitespace:\n" + "\n".join(
        edge_whitespace_mismatches
    )
    assert not html_mismatches, "Changed HTML tags:\n" + "\n".join(html_mismatches)
    assert not cyrillic_targets, "Cyrillic remains in Chinese translations:\n" + "\n".join(
        cyrillic_targets
    )
