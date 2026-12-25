from __future__ import annotations

from collections.abc import Collection
from typing import Dict, List, Tuple

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP, Qt

from ui_common.combobox import clear_standard_combo_items, set_combo_item_enabled

MODE_ORDER = [
    "each_full",
    "each_full_ignore_nested",
    "all_one",
    "all_one_ignore_nested",
    "bbox",
    "bbox_ignore_nested",
    "fill_color",
    "mask_all",
    "mask_each",
]

HEADER_ROLE = Qt.ItemDataRole.UserRole
MODE_KEY_ROLE = Qt.ItemDataRole.UserRole + 1
METHOD_UNAVAILABLE_ROLE = Qt.ItemDataRole.UserRole + 2
# UserRole + 3 is the picker's add-disabled reason.
GROUP_ROLE = Qt.ItemDataRole.UserRole + 4
GROUP_LABEL_ROLE = Qt.ItemDataRole.UserRole + 5

UI_MODE_NO_PROCESSING = "no_processing"
UI_MODE_SINGLE_METHOD = "single_method"
UI_MODE_PIPELINE_LINEAR = "pipeline_linear"
UI_MODE_PIPELINE_GRAPH = "pipeline_graph"
UI_MODE_INVALID = "__invalid_ui_mode__"

ALGO_MODE_INVALID = "__invalid_algo_mode__"

UI_MODE_ITEMS: List[Tuple[str, str]] = [
    (UI_MODE_NO_PROCESSING, QT_TRANSLATE_NOOP("CVPanelConstants", "Без обработки")),
    (UI_MODE_SINGLE_METHOD, QT_TRANSLATE_NOOP("CVPanelConstants", "Одна операция")),
    (UI_MODE_PIPELINE_LINEAR, QT_TRANSLATE_NOOP("CVPanelConstants", "Цепочка")),
    (UI_MODE_PIPELINE_GRAPH, QT_TRANSLATE_NOOP("CVPanelConstants", "Граф")),
]

PIPELINE_UI_MODES = {
    UI_MODE_PIPELINE_LINEAR,
    UI_MODE_PIPELINE_GRAPH,
}

SINGLE_METHOD_CATEGORY_ORDER = (
    "edges",
    "color",
    "segmentation",
    "text",
    "shapes",
    "gui",
    "ai",
    "general",
    "math",
    "custom_saved",
    "custom",
)

SINGLE_METHOD_CATEGORY_LABELS = {
    "custom": QT_TRANSLATE_NOOP("CVPanelConstants", "— Пользовательские операции —"),
    "custom_saved": QT_TRANSLATE_NOOP("CVPanelConstants", "— Сохранённые операции —"),
    "edges": QT_TRANSLATE_NOOP("CVPanelConstants", "— Классические фильтры и цвет —"),
    "color": QT_TRANSLATE_NOOP("CVPanelConstants", "— Классические фильтры и цвет —"),
    "segmentation": QT_TRANSLATE_NOOP("CVPanelConstants", "— Сегментация и маски —"),
    "text": QT_TRANSLATE_NOOP("CVPanelConstants", "— Текст и распознавание —"),
    "shapes": QT_TRANSLATE_NOOP("CVPanelConstants", "— Структуры и компоненты —"),
    "gui": QT_TRANSLATE_NOOP("CVPanelConstants", "— Признаки интерфейса и временное сопоставление —"),
    "ai": QT_TRANSLATE_NOOP("CVPanelConstants", "— Операции ИИ —"),
    "general": QT_TRANSLATE_NOOP("CVPanelConstants", "— Прочие операции —"),
    "math": QT_TRANSLATE_NOOP("CVPanelConstants", "Математика изображения"),
}

# Specialised categories a picker shows collapsed until the user opens them.
COLLAPSED_METHOD_CATEGORIES = frozenset({"math"})

UI_MODE_TO_EFFECTIVE_MODE = {
    UI_MODE_NO_PROCESSING: "без обработки",
    UI_MODE_PIPELINE_LINEAR: "Pipeline",
    UI_MODE_PIPELINE_GRAPH: "Pipeline",
}

# Runtime uses these values in persisted CV state and execution dispatch.  They
# are not UI labels: all widget selection continues through MODE_KEY_ROLE.
EFFECTIVE_MODE_TO_UI_MODE = {
    value: key
    for key, value in UI_MODE_TO_EFFECTIVE_MODE.items()
    if key != UI_MODE_PIPELINE_GRAPH
}

ALGO_VISIBLE_GROUPS: Dict[str, List[str]] = {
    UI_MODE_NO_PROCESSING: [],
    UI_MODE_SINGLE_METHOD: [
        "single_method_row",
        "method_params_group",
    ],
    UI_MODE_PIPELINE_LINEAR: ["pipeline_linear_group"],
    UI_MODE_PIPELINE_GRAPH: ["pipeline_graph_group"],
}


def get_mode_display_map(parent) -> Dict[str, str]:
    return {
        "each_full": QCoreApplication.translate('CVPanelConstants', "Каждый сегмент (полный размер)"),
        "each_full_ignore_nested": QCoreApplication.translate('CVPanelConstants',
            "Каждый сегмент (полный размер, игнор. вложенные)"
        ),
        "all_one": QCoreApplication.translate('CVPanelConstants', "Все сегменты на одном изображении"),
        "all_one_ignore_nested": QCoreApplication.translate('CVPanelConstants',
            "Все сегменты на одном изображении (игнорировать вложенные)"
        ),
        "bbox": QCoreApplication.translate('CVPanelConstants', "Bounding-box кропы"),
        "bbox_ignore_nested": QCoreApplication.translate('CVPanelConstants', "Bounding-box (игнор. вложенные)"),
        "fill_color": QCoreApplication.translate('CVPanelConstants', "Цветная заливка сегментов"),
        "mask_all": QCoreApplication.translate('CVPanelConstants', "Единая маска всех сегментов"),
        "mask_each": QCoreApplication.translate('CVPanelConstants', "Маска каждого сегмента отдельно"),
    }


def populate_segment_mode_box(parent, combo_box, selected_mode_key: str | None = None):
    mode_map = get_mode_display_map(parent)
    combo_box.clear()

    selected_index = -1
    for mode_key in MODE_ORDER:
        combo_box.addItem(mode_map[mode_key], mode_key)
        idx = combo_box.count() - 1
        if mode_key == selected_mode_key:
            selected_index = idx

    if selected_index < 0 and combo_box.count():
        selected_index = 0
    if selected_index >= 0:
        combo_box.setCurrentIndex(selected_index)


def populate_algo_mode_box(
    parent, combo_box, selected_ui_mode_key: str | None = None
):
    clear_standard_combo_items(combo_box)

    selected_index = -1
    for ui_mode_key, label in UI_MODE_ITEMS:
        combo_box.addItem(QCoreApplication.translate('CVPanelConstants', label), ui_mode_key)
        idx = combo_box.count() - 1
        combo_box.setItemData(idx, False, HEADER_ROLE)
        combo_box.setItemData(idx, ui_mode_key, MODE_KEY_ROLE)
        if ui_mode_key == selected_ui_mode_key:
            selected_index = idx

    if selected_index < 0 and combo_box.count():
        selected_index = 0
    if selected_index >= 0:
        combo_box.setCurrentIndex(selected_index)


def populate_single_method_box(
    parent,
    combo_box,
    selected_mode_key: str | None = None,
    *,
    method_entries: Collection[Tuple[str, str, str]],
):
    clear_standard_combo_items(combo_box)

    normalized_entries = tuple(
        (
            str(category or "general").strip() or "general",
            str(label or mode_key or "").strip(),
            str(mode_key or "").strip(),
        )
        for category, label, mode_key in tuple(method_entries or ())
        if str(mode_key or "").strip()
    )
    categories = [
        category
        for category in SINGLE_METHOD_CATEGORY_ORDER
        if any(entry[0] == category for entry in normalized_entries)
    ]
    for category, _label, _key in normalized_entries:
        if category not in categories:
            categories.append(category)
    visible_sections: list[Tuple[str, str, str | None, str]] = []
    if getattr(combo_box, "allows_no_processing", False):
        visible_sections.append(("mode", "Без обработки", UI_MODE_NO_PROCESSING, ""))
    previous_header = ""
    for category in categories:
        entries = tuple(
            entry for entry in normalized_entries if entry[0] == category
        )
        if not entries:
            continue
        header = SINGLE_METHOD_CATEGORY_LABELS.get(
            category,
            f"— {category} —",
        )
        group = category if category in COLLAPSED_METHOD_CATEGORIES else ""
        if header != previous_header:
            visible_sections.append(("header", header, None, group))
            previous_header = header
        visible_sections.extend(
            ("mode", label, mode_key, group)
            for _category, label, mode_key in entries
        )

    selected_index = -1
    first_mode_index = -1
    for kind, label, mode_key, group in visible_sections:
        text = QCoreApplication.translate('CVPanelConstants', label)
        is_header = kind == "header"
        if is_header and group:
            # A collapsible header keeps the bare title; the picker adds the
            # expand/collapse marker. Other combos show it as a plain header.
            combo_box.addItem(f"— {text} —")
        else:
            combo_box.addItem(text)
        idx = combo_box.count() - 1
        combo_box.setItemData(idx, is_header, HEADER_ROLE)
        if group:
            combo_box.setItemData(idx, group, GROUP_ROLE)
            if is_header:
                combo_box.setItemData(idx, text, GROUP_LABEL_ROLE)
        if is_header:
            set_combo_item_enabled(combo_box, idx, False)
            continue

        combo_box.setItemData(idx, mode_key, MODE_KEY_ROLE)
        if first_mode_index < 0:
            first_mode_index = idx
        if mode_key == selected_mode_key:
            selected_index = idx

    if selected_index < 0 and selected_mode_key and selected_mode_key != ALGO_MODE_INVALID:
        # An existing draft keeps its exact operation. A catalog projection
        # must never turn it into a different executable program.
        combo_box.addItem(QCoreApplication.translate(
            'CVPanelConstants', "Недоступная операция: {method}"
        ).format(method=selected_mode_key))
        selected_index = combo_box.count() - 1
        combo_box.setItemData(selected_index, selected_mode_key, MODE_KEY_ROLE)
        combo_box.setItemData(selected_index, True, METHOD_UNAVAILABLE_ROLE)
        combo_box.setItemData(selected_index, QCoreApplication.translate(
            'CVPanelConstants', "Операция отсутствует в текущем каталоге. Выберите замену или вернитесь к исходному режиму."
        ), Qt.ItemDataRole.ToolTipRole)
        set_combo_item_enabled(combo_box, selected_index, False)
    elif selected_index < 0:
        selected_index = first_mode_index
    if selected_index is not None and selected_index >= 0:
        combo_box.setCurrentIndex(selected_index)


def find_algo_mode_index(combo_box, mode_key: str) -> int:
    for i in range(combo_box.count()):
        current_mode_key = combo_box.itemData(i, MODE_KEY_ROLE)
        if current_mode_key == mode_key:
            return i
    return -1


def _normalize_ui_mode_key(value: str | None) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    if text in {key for key, _label in UI_MODE_ITEMS}:
        return text
    if text in EFFECTIVE_MODE_TO_UI_MODE:
        return EFFECTIVE_MODE_TO_UI_MODE[text]
    return None


def _set_combo_index(combo_box, index: int, *, emit_signal: bool) -> None:
    combo_box.blockSignals(True)
    combo_box.setCurrentIndex(index)
    combo_box.blockSignals(False)
    if emit_signal:
        combo_box.currentIndexChanged.emit(index)


def get_current_algo_ui_mode(panel) -> str:
    mode_key = None
    if hasattr(panel, "mode_box") and panel.mode_box is not None:
        mode_key = panel.mode_box.currentData(MODE_KEY_ROLE)
        if isinstance(mode_key, str) and mode_key:
            normalized = _normalize_ui_mode_key(mode_key)
            return normalized if normalized is not None else UI_MODE_INVALID
        if str(panel.mode_box.currentText() or "").strip():
            return UI_MODE_INVALID
    return UI_MODE_SINGLE_METHOD


def get_current_single_method_key(panel) -> str:
    if hasattr(panel, "single_method_box") and panel.single_method_box is not None:
        mode_key = panel.single_method_box.currentData(MODE_KEY_ROLE)
        if isinstance(mode_key, str) and mode_key:
            return mode_key

    return ALGO_MODE_INVALID


def get_current_algo_mode_key(panel) -> str:
    runtime_override = getattr(panel, "_runtime_algo_mode_override", None)
    if isinstance(runtime_override, str) and runtime_override:
        return runtime_override
    ui_mode = get_current_algo_ui_mode(panel)
    if ui_mode == UI_MODE_INVALID:
        return ALGO_MODE_INVALID
    if ui_mode == UI_MODE_SINGLE_METHOD:
        return get_current_single_method_key(panel)
    effective_mode = UI_MODE_TO_EFFECTIVE_MODE.get(ui_mode)
    if effective_mode:
        return effective_mode
    return ALGO_MODE_INVALID


def get_current_algo_description_key(panel) -> str:
    ui_mode = get_current_algo_ui_mode(panel)
    if ui_mode == UI_MODE_SINGLE_METHOD:
        return get_current_single_method_key(panel)
    return ui_mode


def snapshot_algo_mode_selection(panel) -> Dict[str, str]:
    return {
        "ui_mode": get_current_algo_ui_mode(panel),
        "single_method": get_current_single_method_key(panel),
    }


def set_current_algo_ui_mode(
    panel, ui_mode_key_or_text: str, *, emit_signal: bool = True
) -> bool:
    ui_mode_key = _normalize_ui_mode_key(ui_mode_key_or_text)
    if ui_mode_key is None:
        return False

    idx = find_algo_mode_index(panel.mode_box, ui_mode_key)
    if idx < 0:
        return False

    _set_combo_index(panel.mode_box, idx, emit_signal=emit_signal)
    return True


def set_current_algo_mode(
    panel, mode_key_or_text: str, *, emit_signal: bool = True
) -> bool:
    target = str(mode_key_or_text or "").strip()
    if not target:
        return False

    if target == UI_MODE_NO_PROCESSING:
        return set_current_algo_ui_mode(panel, target, emit_signal=emit_signal)

    method_index = -1
    if hasattr(panel, "single_method_box") and panel.single_method_box is not None:
        method_index = find_algo_mode_index(panel.single_method_box, target)
    if method_index >= 0:
        if not set_current_algo_ui_mode(panel, UI_MODE_SINGLE_METHOD, emit_signal=False):
            return False
        _set_combo_index(panel.single_method_box, method_index, emit_signal=False)
        if emit_signal and hasattr(panel, "_on_mode_changed"):
            panel._on_mode_changed()
        return True

    ui_mode_key = _normalize_ui_mode_key(target)
    if ui_mode_key is None:
        return False

    return set_current_algo_ui_mode(panel, ui_mode_key, emit_signal=emit_signal)


def restore_algo_mode_selection(
    panel, state: Dict[str, str] | None, *, emit_signal: bool = True
) -> bool:
    if not isinstance(state, dict):
        return False

    ui_mode = str(state.get("ui_mode") or "").strip() or UI_MODE_SINGLE_METHOD
    single_method = str(state.get("single_method") or "").strip()

    if ui_mode == UI_MODE_SINGLE_METHOD and single_method:
        return set_current_algo_mode(panel, single_method, emit_signal=emit_signal)
    return set_current_algo_ui_mode(panel, ui_mode, emit_signal=emit_signal)


def get_mode_key_from_text(parent, text: str) -> str:
    mode_map = get_mode_display_map(parent)
    inverted = {value: key for key, value in mode_map.items()}
    return inverted.get(text, "each_full")


def get_current_segment_mode_key(panel) -> str:
    mode_key = panel.save_segments_mode_box.currentData()
    if mode_key:
        return mode_key
    return get_mode_key_from_text(panel, panel.save_segments_mode_box.currentText())


def get_algo_visible_groups(mode: str) -> List[str]:
    ui_mode = _normalize_ui_mode_key(mode)
    if str(mode or "").strip() == UI_MODE_INVALID:
        return []
    if ui_mode is None:
        return []
    return ALGO_VISIBLE_GROUPS.get(ui_mode, [])
