"""
Константы для модуля сегментации.
"""

from typing import Set, Dict

SEGMENTATION_CLICK_MODES: Set[str] = {
    "Seg-GrabCut",
    "Seg-Watershed",
    "Seg-Superpixels",
    "Seg-YOLO",
    "OmniParser",
    "Color",
    "Color-KMeans",
    "Text / OCR",
    "SAM-Mobile",
    "SAM-Fast",
    "SAM-Efficient",
}

ALL_SEGMENTATION_MODES: Set[str] = {
    "Seg-GrabCut",
    "Seg-Watershed",
    "Seg-Superpixels",
    "Seg-YOLO",
    "Color",  # Цветовая сегментация
    "Color-KMeans",  # KMeans кластеризация
    "MSER",
    "Connected-Components",
    "Contours",
}


def is_click_mode(mode: str) -> bool:
    return mode in SEGMENTATION_CLICK_MODES


def is_segmentation_mode(mode: str) -> bool:
    return mode in ALL_SEGMENTATION_MODES


HYBRID_RESULT_MODES: Set[str] = {
    "Contours",
    "Connected-Components",
}


def has_result_mode_switch(mode: str) -> bool:
    return mode in HYBRID_RESULT_MODES


DEFAULT_OUTPUT_MODE_BY_MODE: Dict[str, str] = {
    "Seg-YOLO": "cutout",
    "Contours": "binary",
}


def get_default_output_mode(mode: str) -> str | None:
    return DEFAULT_OUTPUT_MODE_BY_MODE.get(mode)
