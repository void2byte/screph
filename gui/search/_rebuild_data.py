"""Script for generating gui/search/data.py from the current UI strings and the ready
EN/zh-CN translations.

Run:
    python gui/search/_rebuild_data.py
"""
import ast
from pathlib import Path

from defusedxml import ElementTree as ET

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parents[1]
TS_PATH = PROJECT_ROOT / "i18n" / "en_US_auto.ts"
ZH_TS_PATH = PROJECT_ROOT / "i18n" / "zh_CN_auto.ts"
OUTPUT = SCRIPT_DIR / "data.py"

# ── Mapping context name → (page_index, sub_tab_name_or_empty) ──
CONTEXT_MAP: dict[str, tuple[int, str]] = {
    # 0 — Account
    "ModernAccountWidget": (0, ""),
    "AccountPage": (0, ""),
    "AccountUpdatesWidget": (15, ""),
    "DeveloperSupportChatWidget": (16, ""),

    # 1 — General settings
    "SettingsTab":                (1, ""),
    "MainSettingsTab":            (1, ""),
    "MainWindow":                 (1, ""),
    "RosIntegrationDialog":       (18, ""),
    "main_window":                (1, ""),
    "mw":                         (1, ""),

    # 2 — Tray settings
    "TrayAppTab":                 (2, ""),
    "ScreenSelectorTrayApp":      (2, ""),

    # 3 — Model connections
    "LLMSettingsTab":             (3, ""),

    # 4 — Computer vision settings
    "CVSettingsTab":              (4, "Настройки компьютерного зрения"),
    "SamModelsTab":               (4, "Управление моделями"),
    "OmniParserModelsTab":        (4, "Модели OmniParser"),

    # 5 — YOLO models
    "YoloModelsTab":              (5, ""),
    "DownloadModelsGroup":        (5, "Скачивание моделей"),
    "InstalledModelsGroup":       (5, "Установленные модели"),

    # 6 — Markup settings
    "SelectorSettingsWidget":     (6, ""),
    "SelectorSettingsDialog":     (6, ""),
    "SelectionSettingsTab":       (6, "Выделение"),
    "UISettingsTab":              (6, "Интерфейс"),
    "FileSettingsTab":            (6, "Файлы и форматы"),

    # 7 — Input emulation
    "InputEmulationSettingsTab":  (7, ""),

    # 8 — Code and IDE
    "IdeInteractionTab":          (8, ""),

    # 9 — Speech recognition
    "SettingsTabRecognizer":      (9, "Настройки"),
    "RecognitionTab":             (9, "Тест распознавания"),
    "VoskSettingsTab":            (9, "Vosk"),
    "GoogleSettingsTab":          (9, "Google Cloud STT"),
    "YandexSettingsTab":          (9, "Yandex SpeechKit"),
    "PunctuationSettingsGroup":   (9, "Пунктуация"),
    "SpeechRecognitionWidget":    (9, ""),
    "SpeechRecognitionWindow":    (9, ""),
    "MicrophoneControlWidget":    (9, "Микрофон"),
    "MicrophoneControlWindow":    (9, "Микрофон"),

    # 10 — Logging
    "LoggingSettingsTab":         (10, ""),

    # 11 — Keyboard shortcuts
    "HotkeysSettingsTab":         (11, ""),
    "RuntimeDependenciesTab":     (12, ""),
    "TrainingExecutionSettingsTab": (13, ""),
    "AIAgentSettingsTab":       (14, ""),
    "ScrephAgentGroup":         (14, ""),
    "ConnectedAgentsGroup":     (14, ""),
    "AgentSkillsSettingsTab": (17, ""),
    "SkillPolicyEditor": (17, ""),
    "SkillRuleEditor": (17, ""),
}

PAGE_NAMES: dict[int, str] = {
    0:  "Личный кабинет",
    1:  "Общие настройки",
    2:  "Настройки трея",
    3:  "Подключения к моделям",
    4:  "Настройки компьютерного зрения",
    5:  "Модели YOLO",
    6:  "Настройки разметки",
    7:  "Эмуляция ввода",
    8:  "Код и IDE",
    9:  "Распознавание речи",
    10: "Логирование",
    11: "Горячие клавиши",
    12: "Компоненты и среды",
    13: "Настройки обучения",
    14: "Агенты",
    15: "Личный кабинет — Обновления",
    16: "Личный кабинет — Поддержка",
    17: "Агенты > Навыки",
    18: "ROS 2",
}

# Stable search IDs are deliberately separate from current stack positions.
PAGE_ATTRS: dict[int, str] = {
    0: "account_page",
    1: "settings_tab",
    2: "tray_app_tab",
    3: "llm_settings_tab",
    4: "cv_settings_tab",
    5: "yolo_models_tab",
    6: "selector_settings_widget",
    7: "input_emulation_tab",
    8: "ide_interaction_tab",
    9: "voice_recognition_tab",
    10: "logging_settings_tab",
    11: "hotkeys_settings_tab",
    12: "runtime_dependencies_tab",
    13: "training_execution_settings_tab",
    14: "agent_settings_tab",
    15: "account_page",
    16: "account_page",
    17: "agent_settings_tab",
    18: "ros_settings_tab",
}

PAGE_SECTIONS = {0: "profile", 14: "settings", 15: "updates", 16: "support", 17: "skills"}

ROOT_ENTRIES: tuple[tuple[str, str, int, bool, str], ...] = (
    ("Подключения к моделям", "Model connections", 3, True, "Подключения к моделям"),
    ("Настройки разметки", "Annotation settings", 6, True, "Настройки разметки"),
    ("Код и IDE", "Code and IDE", 8, True, "Код и IDE"),
    ("Компоненты и среды", "Components and environments", 12, True, "Компоненты и среды"),
    ("Зависимости", "Dependencies", 12, False, "Компоненты и среды"),
    ("Настройки обучения", "Training settings", 13, True, "Настройки обучения"),
    ("Агенты", "Agents", 14, True, "Агенты"),
    ("Навыки агентов", "Agent skills", 17, True, "Агенты > Навыки"),
    ("Горячие клавиши", "Hotkeys", 11, True, "Горячие клавиши"),
    ("Сочетания клавиш", "Keyboard shortcuts", 11, True, "Горячие клавиши"),
    ("ROS 2", "ROS 2", 18, True, "ROS 2"),
)

def source_labels(paths, *, navigable_only=False):
    """Read static Qt source keys; stale catalogs never define live labels."""
    result = set()

    class Visitor(ast.NodeVisitor):
        context = ""
        calls = ()

        def is_navigation_label(self, text):
            if "{" in text or not self.calls:
                return False
            owner = self.calls[-1].func
            if isinstance(owner, ast.Name):
                return owner.id in {"QLabel", "QPushButton", "QCheckBox", "QRadioButton",
                                    "QGroupBox", "QToolButton", "CollapsibleSection"}
            if isinstance(owner, ast.Attribute):
                if owner.attr in {"setText", "setToolTip", "setPlaceholderText", "setTitle"}:
                    # Dynamic state/error labels are not durable settings destinations.
                    receiver = ast.unparse(owner.value).lower()
                    return not any(part in receiver for part in ("status", "error", "progress"))
                return owner.attr in {"addRow", "addTab", "setTabText"}
            return False

        def visit_ClassDef(self, node):
            previous, self.context = self.context, node.name
            self.generic_visit(node)
            self.context = previous

        def visit_Call(self, node):
            context, source = self.context, None
            function = node.func
            if (isinstance(function, ast.Attribute) and function.attr == "tr"
                    and isinstance(function.value, ast.Name) and function.value.id == "self"
                    and node.args):
                source = node.args[0]
            elif (isinstance(function, ast.Attribute) and function.attr == "translate"
                  or isinstance(function, ast.Name) and function.id == "QT_TRANSLATE_NOOP"):
                if len(node.args) >= 2 and isinstance(node.args[0], ast.Constant):
                    context, source = node.args[0].value, node.args[1]
            if context in CONTEXT_MAP and isinstance(source, ast.Constant) and isinstance(source.value, str):
                text = source.value.strip()
                if text and (not navigable_only or self.is_navigation_label(text)):
                    result.add((context, text))
            previous, self.calls = self.calls, (*self.calls, node)
            self.generic_visit(node)
            self.calls = previous

    for path in paths:
        Visitor().visit(ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path)))
    return result


def catalog_translations(path):
    result = {}
    for context in ET.parse(path).getroot().findall("context"):
        name = context.findtext("name") or ""
        for message in context.findall("message"):
            translation = message.find("translation")
            if translation is None or translation.get("type") in {"unfinished", "obsolete", "vanished"}:
                continue
            value = (translation.text or "").strip()
            if value:
                result[(name, (message.findtext("source") or "").strip())] = value
    return result


def build_entries(labels, english, chinese):
    entries, extras, seen = [], {}, set()
    root_entries = {(entry[0], entry[2]): entry for entry in ROOT_ENTRIES}
    for context, source in sorted(labels):
        page, subtab = CONTEXT_MAP[context]
        if context == "MainWindow" and source == "Личный кабинет":
            page = 0
        elif context == "MainWindow" and source == "ROS 2":
            page = 18
        elif context == "AIAgentSettingsTab" and source == "Навыки":
            page = 17
        elif context == "AccountPage":
            page = {"Обновления": 15, "Поддержка": 16}.get(source, 0)
        key = (source, page)
        zh = chinese.get((context, source), "")
        if zh and zh not in extras.setdefault(key, []):
            extras[key].append(zh)
        if key in seen:
            continue
        seen.add(key)
        display = f"{PAGE_NAMES[page]} > {subtab}" if subtab else PAGE_NAMES[page]
        translation = english.get((context, source), "")
        root_entry = root_entries.get(key)
        if not translation and root_entry is not None:
            translation = root_entry[1]
        entries.append((source, translation, page,
                        len(source) <= 60 and "." not in source[:-1], display))
    for entry in reversed(ROOT_ENTRIES):
        if (entry[0], entry[2]) not in seen:
            entries.insert(0, entry)
    return entries, {key: tuple(values) for key, values in extras.items() if values}


def write_target_contexts(labels):
    """Keep translation identities as stable, locale-independent target keys."""
    targets = {}
    for context, source in sorted(labels):
        page = CONTEXT_MAP[context][0]
        if context == "MainWindow" and source == "Личный кабинет":
            page = 0
        elif context == "MainWindow" and source == "ROS 2":
            page = 18
        elif context == "AIAgentSettingsTab" and source == "Навыки":
            page = 17
        elif context == "AccountPage":
            page = {"Обновления": 15, "Поддержка": 16}.get(source, 0)
        targets.setdefault((source, page), []).append(context)
    lines = ['"""Generated translation identities; rebuild with _rebuild_data.py."""',
             '', 'TARGET_CONTEXTS = {']
    lines.extend(f"    {key!r}: {tuple(contexts)!r}," for key, contexts in sorted(targets.items()))
    lines.extend(['}', '', 'PAGE_TARGETS = {'])
    page_targets = {(source, page) for source, _, page, _, _ in ROOT_ENTRIES}
    page_targets.update((source, page) for page, source in PAGE_NAMES.items())
    lines.extend(f'    {key!r},' for key in sorted(page_targets))
    lines.extend(['}', ''])
    (SCRIPT_DIR / "target_data.py").write_text("\n".join(lines), encoding="utf-8")


def main():
    roots = ("auth", "gui", "settings_modules", "ai_agent", "screen_selector", "voice_control", "learning_workspace", "runtime", "ros_integration")
    paths = sorted(path for folder in roots for path in (PROJECT_ROOT / folder).rglob("*.py")
                   if "_vendor" not in path.parts)
    labels = source_labels(paths, navigable_only=True)
    # These form labels are rendered from the ROS owner's static row table
    # through tr(source), rather than literal tr calls visible to the AST scan.
    labels.update(("RosIntegrationDialog", source) for source in (
        "Уровень интеграции", "Python среды ROS", "Входной топик изображения",
    ))
    entries, extras = build_entries(labels, catalog_translations(TS_PATH),
                                   catalog_translations(ZH_TS_PATH))

    write_target_contexts(labels)

    # ── Generation of data.py ──
    lines = [
        '"""',
        "Built-in settings search data.",
        "",
        "The data is extracted from the current UI strings and the ready EN/zh-CN translations.",
        "Format: (source_text, translation, page_index, is_label, display_page).",
        "",
        "To update: python gui/search/_rebuild_data.py",
        '"""',
        "",
        "from __future__ import annotations",
        "",
        "# Names of the navigation pages (main ones)",
        "PAGE_NAMES: dict[int, str] = {",
    ]
    for idx, name in sorted(PAGE_NAMES.items()):
        lines.append(f'    {idx}: "{name}",')
    lines.append("}")
    lines.append("")
    lines.append("# Stable search IDs are intentionally independent of QStackedWidget positions.")
    lines.append("# Optional pages and newly inserted pages must not retarget existing results.")
    lines.append("PAGE_ATTRS: dict[int, str] = {")
    for idx, attr in sorted(PAGE_ATTRS.items()):
        lines.append(f'    {idx}: "{attr}",')
    lines.append("}")
    lines.append("")
    lines.append("")
    lines.append('PAGE_SECTIONS = {0: "profile", 14: "settings", 15: "updates", 16: "support", 17: "skills"}')
    lines.append("")
    lines.append("# (source_text, translation, page_index, is_label, display_page)")
    lines.append("ENTRIES: list[tuple[str, str, int, bool, str]] = [")

    for src, tr, pi, il, dp in entries:
        lines.append(f"    ({repr(src)}, {repr(tr)}, {pi}, {il}, {repr(dp)}),")

    lines.append("]")
    lines.append("")
    lines.append("# Additional translations retain the original source key and destination.")
    lines.append("EXTRA_TRANSLATIONS: dict[tuple[str, int], tuple[str, ...]] = {")
    for key, values in sorted(extras.items()):
        lines.append(f"    {key!r}: {values!r},")
    lines.append("}")
    lines.append("")

    with open(OUTPUT, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    print(f"Written {len(entries)} entries to {OUTPUT}")
    # Show subtab distribution
    sub_counts: dict[str, int] = {}
    for _, _, _, _, dp in entries:
        sub_counts[dp] = sub_counts.get(dp, 0) + 1
    for dp in sorted(sub_counts.keys()):
        print(f"  {dp}: {sub_counts[dp]}")


if __name__ == "__main__":
    main()
