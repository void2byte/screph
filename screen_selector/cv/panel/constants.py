from __future__ import annotations

from typing import Dict, List, Tuple

from PySide6.QtCore import Qt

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

UI_MODE_CURSOR_PICK = "cursor_pick"
UI_MODE_NO_PROCESSING = "no_processing"
UI_MODE_SINGLE_METHOD = "single_method"
UI_MODE_PIPELINE_LINEAR = "pipeline_linear"
UI_MODE_PIPELINE_GRAPH = "pipeline_graph"
UI_MODE_INVALID = "__invalid_ui_mode__"

ALGO_MODE_INVALID = "__invalid_algo_mode__"

UI_MODE_ITEMS: List[Tuple[str, str]] = [
    (UI_MODE_CURSOR_PICK, "Под курсором"),
    (UI_MODE_NO_PROCESSING, "без обработки"),
    (UI_MODE_SINGLE_METHOD, "Одиночный метод"),
    (UI_MODE_PIPELINE_LINEAR, "Линейный pipeline"),
    (UI_MODE_PIPELINE_GRAPH, "Граф методов"),
]

PIPELINE_UI_MODES = {
    UI_MODE_PIPELINE_LINEAR,
    UI_MODE_PIPELINE_GRAPH,
}

SINGLE_METHOD_SECTIONS: List[Tuple[str, str, str | None]] = [
    ("header", "— Классические фильтры и цвет (CV) —", None),
    ("mode", "Edges", "Edges"),
    ("mode", "Color", "Color"),
    ("mode", "Color-KMeans", "Color-KMeans"),
    ("header", "— Сегментация и маски (CV/AI) —", None),
    ("mode", "Seg-GrabCut", "Seg-GrabCut"),
    ("mode", "Seg-Watershed", "Seg-Watershed"),
    ("mode", "Seg-Superpixels", "Seg-Superpixels"),
    ("mode", "Seg-YOLO", "Seg-YOLO"),
    ("mode", "OmniParser", "OmniParser"),
    ("header", "— Текст и распознавание —", None),
    ("mode", "Text / OCR", "Text / OCR"),
    ("header", "— Структуры и компоненты —", None),
    ("mode", "Hough-Lines", "Hough-Lines"),
    ("mode", "Hough-Circles", "Hough-Circles"),
    ("mode", "MSER", "MSER"),
    ("mode", "Connected-Components", "Connected-Components"),
    ("mode", "Contours", "Contours"),
    ("mode", "AdaptiveThreshold", "AdaptiveThreshold"),
    ("header", "— AI сегментация (SAM) —", None),
    ("mode", "SAM-Mobile", "SAM-Mobile"),
    ("mode", "SAM-Fast", "SAM-Fast"),
    ("mode", "SAM-Efficient", "SAM-Efficient"),
]

SINGLE_METHOD_KEYS = [
    mode_key
    for kind, _label, mode_key in SINGLE_METHOD_SECTIONS
    if kind == "mode" and mode_key
]

SPECIAL_MODE_TO_UI_MODE = {
    "Под курсором": UI_MODE_CURSOR_PICK,
    "без обработки": UI_MODE_NO_PROCESSING,
    "Pipeline": UI_MODE_PIPELINE_LINEAR,
}

UI_MODE_TO_EFFECTIVE_MODE = {
    UI_MODE_CURSOR_PICK: "Под курсором",
    UI_MODE_NO_PROCESSING: "без обработки",
    UI_MODE_PIPELINE_LINEAR: "Pipeline",
    UI_MODE_PIPELINE_GRAPH: "Pipeline",
}

ALGO_VISIBLE_GROUPS: Dict[str, List[str]] = {
    UI_MODE_CURSOR_PICK: ["cursor_pick_group"],
    UI_MODE_NO_PROCESSING: [],
    UI_MODE_SINGLE_METHOD: ["single_method_row", "method_params_group"],
    UI_MODE_PIPELINE_LINEAR: ["pipeline_linear_group"],
    UI_MODE_PIPELINE_GRAPH: ["pipeline_graph_group"],
}


def get_mode_display_map(parent) -> Dict[str, str]:
    return {
        "each_full": parent.tr("Каждый сегмент (полный размер)"),
        "each_full_ignore_nested": parent.tr(
            "Каждый сегмент (полный размер, игнор. вложенные)"
        ),
        "all_one": parent.tr("Все сегменты на одном изображении"),
        "all_one_ignore_nested": parent.tr(
            "Все сегменты на одном изображении (игнорировать вложенные)"
        ),
        "bbox": parent.tr("Bounding-box кропы"),
        "bbox_ignore_nested": parent.tr("Bounding-box (игнор. вложенные)"),
        "fill_color": parent.tr("Цветная заливка сегментов"),
        "mask_all": parent.tr("Единая маска всех сегментов"),
        "mask_each": parent.tr("Маска каждого сегмента отдельно"),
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
    combo_box.clear()

    selected_index = -1
    for ui_mode_key, label in UI_MODE_ITEMS:
        combo_box.addItem(parent.tr(label), ui_mode_key)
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
    parent, combo_box, selected_mode_key: str | None = None
):
    combo_box.clear()

    selected_index = -1
    first_mode_index = -1
    for kind, label, mode_key in SINGLE_METHOD_SECTIONS:
        combo_box.addItem(parent.tr(label))
        idx = combo_box.count() - 1
        is_header = kind == "header"
        combo_box.setItemData(idx, is_header, HEADER_ROLE)
        if is_header:
            model = combo_box.model()
            try:
                item = model.item(idx)
            except AttributeError:
                item = None
            if item is not None:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            continue

        combo_box.setItemData(idx, mode_key, MODE_KEY_ROLE)
        if first_mode_index < 0:
            first_mode_index = idx
        if mode_key == selected_mode_key:
            selected_index = idx

    if selected_index < 0:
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
    if text in SINGLE_METHOD_KEYS:
        return UI_MODE_SINGLE_METHOD
    if text in SPECIAL_MODE_TO_UI_MODE:
        return SPECIAL_MODE_TO_UI_MODE[text]
    if text in {"Граф методов", UI_MODE_PIPELINE_GRAPH}:
        return UI_MODE_PIPELINE_GRAPH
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
        current_text = panel.mode_box.currentText()
        normalized = _normalize_ui_mode_key(current_text)
        if normalized:
            return normalized
        if str(current_text or "").strip():
            return UI_MODE_INVALID
    return UI_MODE_SINGLE_METHOD


def get_current_single_method_key(panel) -> str:
    if hasattr(panel, "single_method_box") and panel.single_method_box is not None:
        mode_key = panel.single_method_box.currentData(MODE_KEY_ROLE)
        if isinstance(mode_key, str) and mode_key:
            return mode_key
        current_text = panel.single_method_box.currentText()
        if current_text in SINGLE_METHOD_KEYS:
            return current_text

    if hasattr(panel, "mode_box") and panel.mode_box is not None:
        mode_key = panel.mode_box.currentData(MODE_KEY_ROLE)
        if isinstance(mode_key, str) and mode_key in SINGLE_METHOD_KEYS:
            return mode_key
        current_text = panel.mode_box.currentText()
        if current_text in SINGLE_METHOD_KEYS:
            return current_text

    return SINGLE_METHOD_KEYS[0]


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


def get_live_preview_state_key(panel) -> str:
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
        idx = panel.mode_box.findText(str(ui_mode_key_or_text))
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

    if target in SINGLE_METHOD_KEYS:
        if not set_current_algo_ui_mode(panel, UI_MODE_SINGLE_METHOD, emit_signal=False):
            return False
        if hasattr(panel, "single_method_box") and panel.single_method_box is not None:
            idx = find_algo_mode_index(panel.single_method_box, target)
            if idx < 0:
                idx = panel.single_method_box.findText(target)
            if idx < 0:
                return False
            _set_combo_index(panel.single_method_box, idx, emit_signal=False)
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
    if ui_mode is None and mode in SINGLE_METHOD_KEYS:
        ui_mode = UI_MODE_SINGLE_METHOD
    if ui_mode is None:
        return []
    return ALGO_VISIBLE_GROUPS.get(ui_mode, [])
