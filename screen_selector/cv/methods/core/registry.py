from __future__ import annotations

from typing import Dict, List, Optional

from .base import BaseCVMethod
from .types import CVDataKind, CVMethodDescriptor

_REGISTRY: Dict[str, BaseCVMethod] = {}
_STEP_TYPE_REGISTRY: Dict[str, BaseCVMethod] = {}


def register_method(method: BaseCVMethod) -> None:
    name = str(getattr(method, "name", "") or "").strip()
    if not name:
        return
    _REGISTRY[name] = method
    step_type = str(getattr(method, "step_type", "") or "").strip()
    if step_type:
        _STEP_TYPE_REGISTRY[step_type] = method


def get_method(name: str) -> Optional[BaseCVMethod]:
    return _REGISTRY.get(str(name or "").strip())


def get_method_by_step_type(step_type: str) -> Optional[BaseCVMethod]:
    """Поиск метода по его pipeline step_type (например 'canny', 'hsv_mask')."""
    return _STEP_TYPE_REGISTRY.get(str(step_type or "").strip())


def get_all_methods() -> List[BaseCVMethod]:
    return list(_REGISTRY.values())


def get_method_descriptor(name: str) -> Optional[CVMethodDescriptor]:
    method = get_method(name)
    return method.get_descriptor() if method is not None else None


def get_method_descriptor_by_step_type(step_type: str) -> Optional[CVMethodDescriptor]:
    method = get_method_by_step_type(step_type)
    return method.get_descriptor() if method is not None else None


def get_all_descriptors() -> List[CVMethodDescriptor]:
    return [method.get_descriptor() for method in get_all_methods()]


def get_pipeline_methods() -> List[BaseCVMethod]:
    return [
        method
        for method in get_all_methods()
        if bool(getattr(method.get_descriptor(), "supports_pipeline", False))
        and str(getattr(method, "step_type", "") or "").strip()
    ]


def get_methods_by_family(family: str) -> List[BaseCVMethod]:
    expected = str(getattr(family, "value", family) or "").strip()
    return [
        method
        for method in get_all_methods()
        if str(getattr(getattr(method.get_descriptor(), "family", ""), "value", getattr(method.get_descriptor(), "family", "")) or "") == expected
    ]


def get_pipeline_compatible_methods(previous_step_type: Optional[str] = None) -> List[BaseCVMethod]:
    if not previous_step_type:
        return get_pipeline_methods()

    previous = get_method_descriptor_by_step_type(previous_step_type)
    if previous is None:
        return get_pipeline_methods()
    if bool(getattr(previous, "terminal_in_pipeline", False)):
        return []

    produced = set(previous.output_kinds())
    produced.add(CVDataKind.IMAGE.value)
    compatible: List[BaseCVMethod] = []
    for method in get_pipeline_methods():
        descriptor = method.get_descriptor()
        required = {
            str(getattr(port.kind, "value", port.kind))
            for port in descriptor.inputs
            if not getattr(port, "optional", False)
        }
        if not required or required.intersection(produced):
            compatible.append(method)
    return compatible


def _register_builtin_methods() -> None:
    from ..edges.method import EdgesCVMethod
    from ..color.method import ColorCVMethod
    from ..color_kmeans.method import ColorKMeansCVMethod
    from ..contours.method import ContoursCVMethod
    from ..hough.method import HoughLinesCVMethod, HoughCirclesCVMethod
    from ..mser.method import MSERCVMethod
    from ..connected_components.method import ConnectedComponentsCVMethod
    from ..seg_grabcut.method import GrabCutCVMethod
    from ..seg_watershed.method import WatershedCVMethod
    from ..seg_superpixels.method import SuperpixelsCVMethod
    from ..seg_yolo.method import YoloSegCVMethod
    from ..text_ocr.method import TextOCRCVMethod
    from ..omniparser.method import OmniParserCVMethod
    from ..adaptive_threshold.method import AdaptiveThresholdCVMethod
    from ..sam_mobile.method import MobileSAMCVMethod
    from ..sam_fast.method import FastSAMCVMethod
    from ..sam_efficient.method import EfficientSAMCVMethod

    register_method(EdgesCVMethod())
    register_method(ColorCVMethod())
    register_method(ColorKMeansCVMethod())
    register_method(GrabCutCVMethod())
    register_method(WatershedCVMethod())
    register_method(SuperpixelsCVMethod())
    register_method(YoloSegCVMethod())
    register_method(HoughLinesCVMethod())
    register_method(HoughCirclesCVMethod())
    register_method(MSERCVMethod())
    register_method(ConnectedComponentsCVMethod())
    register_method(TextOCRCVMethod())
    register_method(OmniParserCVMethod())
    register_method(ContoursCVMethod())
    register_method(AdaptiveThresholdCVMethod())
    register_method(MobileSAMCVMethod())
    register_method(FastSAMCVMethod())
    register_method(EfficientSAMCVMethod())

    # Утилитарные шаги (pipeline-only, не показываются в mode_box)
    from ..utils_steps.method import InvertMaskStep, MorphStep, ExtractContoursStep

    register_method(InvertMaskStep())
    register_method(MorphStep())
    register_method(ExtractContoursStep())


_register_builtin_methods()

