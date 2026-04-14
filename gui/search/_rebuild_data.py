"""Скрипт для генерации gui/search/data.py из i18n/en_US_auto.ts.

Запуск:
    python gui/search/_rebuild_data.py
"""
from pathlib import Path

from defusedxml import ElementTree as ET

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parents[1]
TS_PATH = PROJECT_ROOT / "i18n" / "en_US_auto.ts"
OUTPUT = SCRIPT_DIR / "data.py"

# ── Маппинг context name → (page_index, sub_tab_name_or_empty) ──
CONTEXT_MAP: dict[str, tuple[int, str]] = {
    # 0 — Аккаунт
    # (нет контекстов)

    # 1 — Общие настройки
    "SettingsTab":                (1, ""),
    "MainSettingsTab":            (1, ""),
    "MainWindow":                 (1, ""),
    "main_window":                (1, ""),
    "mw":                         (1, ""),

    # 2 — Настройки трея
    "TrayAppTab":                 (2, ""),
    "ScreenSelectorTrayApp":      (2, ""),

    # 3 — Настройки LLM
    "LLMSettingsTab":             (3, ""),

    # 4 — Настройки CV
    "CVSettingsTab":              (4, "Настройки CV"),
    "SamModelsTab":               (4, "Управление моделями"),
    "OmniParserModelsTab":        (4, "Модели OmniParser"),

    # 5 — Модели YOLO
    "YoloModelsTab":              (5, ""),
    "DownloadModelsGroup":        (5, "Скачивание моделей"),
    "InstalledModelsGroup":       (5, "Установленные модели"),

    # 6 — Выбор элементов
    "SelectorSettingsWidget":     (6, ""),
    "SelectorSettingsDialog":     (6, ""),
    "SelectionSettingsTab":       (6, "Выделение"),
    "UISettingsTab":              (6, "Интерфейс"),
    "FileSettingsTab":            (6, "Файлы и форматы"),

    # 7 — Взаимодействие с IDE
    "IdeInteractionTab":          (7, ""),

    # 8 — Распознавание речи
    "SettingsTabRecognizer":      (8, "Настройки"),
    "RecognitionTab":             (8, "Тест распознавания"),
    "VoskSettingsTab":            (8, "Vosk"),
    "GoogleSettingsTab":          (8, "Google Cloud STT"),
    "YandexSettingsTab":          (8, "Yandex SpeechKit"),
    "PunctuationSettingsGroup":   (8, "Пунктуация"),
    "SpeechRecognitionWidget":    (8, ""),
    "SpeechRecognitionWindow":    (8, ""),
    "MicrophoneControlWidget":    (8, "Микрофон"),
    "MicrophoneControlWindow":    (8, "Микрофон"),

    # 9 — Логирование
    "LoggingSettingsTab":         (9, ""),
}

PAGE_NAMES: dict[int, str] = {
    0:  "Аккаунт",
    1:  "Общие настройки",
    2:  "Настройки трея",
    3:  "Настройки LLM",
    4:  "Настройки CV",
    5:  "Модели YOLO",
    6:  "Выбор элементов",
    7:  "Взаимодействие с IDE",
    8:  "Распознавание речи",
    9:  "Логирование",
}


def main():
    tree = ET.parse(TS_PATH)
    root = tree.getroot()

    # (source_text, translation, page_index, is_label, display_page)
    entries: list[tuple[str, str, int, bool, str]] = []
    seen: set[tuple[str, int]] = set()

    for ctx_el in root.findall("context"):
        ctx_name = (ctx_el.findtext("name") or "").strip()
        mapping = CONTEXT_MAP.get(ctx_name)
        if mapping is None:
            continue
        page_idx, sub_tab = mapping
        page_name = PAGE_NAMES[page_idx]

        # display_page: "Настройки CV > Модели OmniParser" или просто "Настройки LLM"
        display_page = f"{page_name} > {sub_tab}" if sub_tab else page_name

        for msg_el in ctx_el.findall("message"):
            src = (msg_el.findtext("source") or "").strip()
            tr = (msg_el.findtext("translation") or "").strip()
            if not src:
                continue
            key = (src, page_idx)
            if key in seen:
                continue
            seen.add(key)
            is_label = len(src) <= 60 and "." not in src[:-1]
            entries.append((src, tr, page_idx, is_label, display_page))

    # ── Генерация data.py ──
    lines = [
        '"""',
        "Встроенные данные поиска по настройкам.",
        "",
        "Данные извлечены из i18n/en_US_auto.ts.",
        "Формат: (source_text, translation, page_index, is_label, display_page).",
        "",
        "Для обновления: python gui/search/_rebuild_data.py",
        '"""',
        "",
        "from __future__ import annotations",
        "",
        "# Имена страниц навигации (основных)",
        "PAGE_NAMES: dict[int, str] = {",
    ]
    for idx, name in sorted(PAGE_NAMES.items()):
        lines.append(f'    {idx}: "{name}",')
    lines.append("}")
    lines.append("")
    lines.append("")
    lines.append("# (source_text, translation, page_index, is_label, display_page)")
    lines.append("ENTRIES: list[tuple[str, str, int, bool, str]] = [")

    for src, tr, pi, il, dp in entries:
        lines.append(f"    ({repr(src)}, {repr(tr)}, {pi}, {il}, {repr(dp)}),")

    lines.append("]")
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
