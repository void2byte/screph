from __future__ import annotations

import copy
from dataclasses import dataclass, field, replace
from functools import lru_cache
from types import MappingProxyType
from typing import Dict, Iterable, Mapping, Tuple

from ...app_mode import AppMode, parse_app_mode
from ...methods.core.contracts import CVSpatialBehavior
from ...methods.core.registry import (
    get_method_by_step_type,
    get_pipeline_methods,
    method_registry_cache_token,
)
from ...methods.core.types import CVMethodDescriptor
from ...methods.core.operation_discovery import CVOperationDiscovery
from ..registry import get_step_title, merge_params_with_defaults
from .models import GraphNodeRole, GraphNodeSpec, GraphPortSpec, GraphSpec, new_graph_node
from .control_contracts import CONDITIONAL_KINDS, PREDICATE_KINDS, control_defaults
from .composition_contracts import COMPOSITION_NODES, composition_defaults, composition_ports, default_definition
from screph_process.messages import translate


@dataclass(frozen=True)
class GraphNodeDescriptor:
    node_type: str
    title: str
    role: GraphNodeRole | str
    category: str = "general"
    category_label: str = ""
    search_aliases: Tuple[str, ...] = ()
    discovery: CVOperationDiscovery = field(default_factory=CVOperationDiscovery)
    quick_add_rank: int = 1000
    badge: str = ""
    inputs: Tuple[GraphPortSpec, ...] = ()
    outputs: Tuple[GraphPortSpec, ...] = ()
    structural: bool = False
    runtime_supported: bool = True
    runtime_note: str = ""
    terminal: bool = False
    changes_geometry: bool = False
    spatial_behavior: CVSpatialBehavior = field(
        default_factory=CVSpatialBehavior
    )
    default_params: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "default_params",
            MappingProxyType(copy.deepcopy(dict(self.default_params or {}))),
        )
        if not isinstance(self.spatial_behavior, CVSpatialBehavior):
            raise TypeError(
                "Graph node spatial_behavior must be a CVSpatialBehavior."
            )


@dataclass(frozen=True)
class GraphNodeContractChange:
    node_id: str
    node_type: str
    changed_fields: Tuple[str, ...]


@dataclass(frozen=True)
class GraphContractReconciliation:
    spec: GraphSpec
    changes: Tuple[GraphNodeContractChange, ...] = ()

    @property
    def changed(self) -> bool:
        return bool(self.changes)


_CATEGORY_LABELS = {
    "custom": "Пользовательские операции",
    "ai": "AI",
    "color": "Color",
    "control": "Control",
    "edges": "Edges",
    "general": "General",
    "graph": "Граф обработки",
    "gui": "GUI",
    "math": "Математика изображения",
    "preprocess": "Preprocess",
    "segmentation": "Segmentation",
    "shapes": "Shapes",
    "source": "Входы",
    "sink": "Выходы",
    "text": "Text / OCR",
    "temporal": "Temporal / Video",
    "utility": "Utility",
}


_PREPROCESS_QUICK_ADD = {
    "preprocess_grayscale": {
        "rank": 10,
    },
    "preprocess_brightness_contrast": {
        "rank": 20,
    },
    "preprocess_gamma": {
        "rank": 30,
    },
    "preprocess_clahe": {
        "rank": 40,
    },
    "preprocess_gaussian_blur": {
        "rank": 50,
    },
    "preprocess_median_blur": {
        "rank": 60,
    },
    "preprocess_resize": {
        "rank": 70,
    },
    "preprocess_crop_pad": {
        "rank": 80,
    },
    "preprocess_rotate": {
        "rank": 90,
    },
    "preprocess_deskew": {
        "rank": 95,
    },
}


def _normalize_kind(kind) -> str:
    return str(getattr(kind, "value", kind) or "").strip()


def _graph_port_from_cv(port) -> GraphPortSpec:
    return GraphPortSpec(
        key=str(getattr(port, "key", "") or "").strip(),
        kind=_normalize_kind(getattr(port, "kind", "")),
        label=str(getattr(port, "label", "") or ""),
        optional=bool(getattr(port, "optional", False)),
        multi_input=bool(getattr(port, "multi_input", False)),
        description=str(getattr(port, "description", "") or ""),
    )


def _category_label(category: str) -> str:
    normalized = str(category or "general").strip()
    return _CATEGORY_LABELS.get(normalized, normalized.replace("_", " ").title() or "General")


def _infer_badge(inputs: Iterable[GraphPortSpec], outputs: Iterable[GraphPortSpec]) -> str:
    input_kinds = {str(getattr(port, "kind", "") or "").strip() for port in tuple(inputs or ())}
    output_kinds = {str(getattr(port, "kind", "") or "").strip() for port in tuple(outputs or ())}
    if "image" in input_kinds and "image" in output_kinds:
        return "image -> image"
    if "image" in input_kinds and "mask" in output_kinds:
        return "image -> mask"
    if "image" in input_kinds and "contours" in output_kinds:
        return "image -> contours"
    if "image" in input_kinds and "text" in output_kinds:
        return "image -> text"
    if "image" in input_kinds and "detections" in output_kinds:
        return "image -> detections"
    if "image" in input_kinds and "elements" in output_kinds:
        return "image -> elements"
    if "mask" in input_kinds and "mask" in output_kinds:
        return "mask -> mask"
    if "mask" in input_kinds and "contours" in output_kinds:
        return "mask -> contours"
    return ""


def _quick_add_metadata(
    node_type: str,
    category: str,
    inputs: Iterable[GraphPortSpec],
    outputs: Iterable[GraphPortSpec],
) -> tuple[str, int, str]:
    normalized_type = str(node_type or "").strip()
    metadata = dict(_PREPROCESS_QUICK_ADD.get(normalized_type, {}) or {})
    return (
        _category_label(category),
        int(metadata.get("rank", 1000) or 1000),
        str(metadata.get("badge") or _infer_badge(inputs, outputs) or ""),
    )


def _make_descriptor(
    node_type: str,
    title: str,
    *,
    role: GraphNodeRole | str,
    category: str = "graph",
    inputs: Iterable[GraphPortSpec] = (),
    outputs: Iterable[GraphPortSpec] = (),
    structural: bool = True,
    runtime_supported: bool = True,
    runtime_note: str = "",
    terminal: bool = False,
    changes_geometry: bool = False,
    spatial_behavior: CVSpatialBehavior | None = None,
    default_params: Dict[str, object] | None = None,
    category_label: str = "",
    search_aliases: Iterable[str] = (),
    quick_add_rank: int = 1000,
    badge: str = "",
) -> GraphNodeDescriptor:
    inputs_tuple = tuple(inputs or ())
    outputs_tuple = tuple(outputs or ())
    resolved_category_label, resolved_rank, resolved_badge = _quick_add_metadata(
        node_type,
        category,
        inputs_tuple,
        outputs_tuple,
    )
    return GraphNodeDescriptor(
        node_type=str(node_type or "").strip(),
        title=str(title or node_type or "").strip(),
        role=role,
        category=str(category or "graph"),
        category_label=str(category_label or resolved_category_label),
        search_aliases=tuple(search_aliases or ()),
        quick_add_rank=int(quick_add_rank if quick_add_rank != 1000 else resolved_rank),
        badge=str(badge or resolved_badge),
        inputs=inputs_tuple,
        outputs=outputs_tuple,
        structural=bool(structural),
        runtime_supported=bool(runtime_supported),
        runtime_note=str(runtime_note or ""),
        terminal=bool(terminal),
        changes_geometry=bool(changes_geometry),
        spatial_behavior=spatial_behavior or CVSpatialBehavior(),
        default_params=dict(default_params or {}),
    )


def _build_structural_catalog() -> Dict[str, GraphNodeDescriptor]:
    image_out = (GraphPortSpec("image", "image", "Image"),)
    mask_out = (GraphPortSpec("mask", "mask", "Mask"),)
    bool_out = (GraphPortSpec("value", "bool", "Value"),)
    preview_inputs = (
        GraphPortSpec("image", "image", "Image", optional=True),
        GraphPortSpec("mask", "mask", "Mask", optional=True),
        GraphPortSpec("contours", "contours", "Contours", optional=True),
        GraphPortSpec("detections", "detections", "Detections", optional=True),
        GraphPortSpec("elements", "elements", "Elements", optional=True),
        GraphPortSpec("values", "values", "Values", optional=True),
        GraphPortSpec("text", "text", "Text", optional=True),
        GraphPortSpec("preview", "preview", "Preview", optional=True),
        GraphPortSpec(
            "transform",
            "transform_2d",
            "2D transform",
            optional=True,
        ),
    )
    catalog = {
        "source_image": _make_descriptor(
            "source_image",
            translate("CVMessages", "Входное изображение"),
            role=GraphNodeRole.SOURCE,
            outputs=image_out,
        ),
        "source_point_prompt": _make_descriptor(
            "source_point_prompt",
            "Point Prompt",
            role=GraphNodeRole.SOURCE,
            outputs=(GraphPortSpec("point", "point_prompt", "Point Prompt"),),
        ),
        "const_bool": _make_descriptor(
            "const_bool",
            "Boolean",
            role=GraphNodeRole.SOURCE,
            outputs=bool_out,
            default_params={"value": False},
        ),
        "reroute_image": _make_descriptor(
            "reroute_image",
            "Reroute Image",
            role=GraphNodeRole.UTILITY,
            inputs=(GraphPortSpec("image_in", "image", "In"),),
            outputs=(GraphPortSpec("image_out", "image", "Out"),),
        ),
        "reroute_mask": _make_descriptor(
            "reroute_mask",
            "Reroute Mask",
            role=GraphNodeRole.UTILITY,
            inputs=(GraphPortSpec("mask_in", "mask", "In"),),
            outputs=(GraphPortSpec("mask_out", "mask", "Out"),),
        ),
        "reroute_contours": _make_descriptor(
            "reroute_contours",
            "Reroute Contours",
            role=GraphNodeRole.UTILITY,
            inputs=(GraphPortSpec("contours_in", "contours", "In"),),
            outputs=(GraphPortSpec("contours_out", "contours", "Out"),),
        ),
        "merge_image": _make_descriptor(
            "merge_image",
            "Среднее изображений",
            role=GraphNodeRole.CONTROL,
            category="composition", category_label="Маски и изображения",
            inputs=(GraphPortSpec("images", "image", "Images", multi_input=True),),
            outputs=image_out,
            search_aliases=("усреднить", "среднее", "mean", "average", "merge image"),
            badge="1+ image → image",
            runtime_note="Подключите одно или несколько изображений к одному входу. У всех изображений одинаковый вес.",
        ),
        "merge_mask": _make_descriptor(
            "merge_mask",
            "Максимум масок",
            role=GraphNodeRole.CONTROL,
            category="composition", category_label="Маски и изображения",
            inputs=(GraphPortSpec("masks", "mask", "Masks", multi_input=True),),
            outputs=mask_out,
            search_aliases=("объединить", "максимум", "max", "union", "merge mask"),
            badge="1+ mask → mask",
            runtime_note="Подключите одну или несколько масок к одному входу. В каждом пикселе сохраняется наибольшее значение.",
        ),
        "preview_output": _make_descriptor(
            "preview_output",
            "Preview",
            role=GraphNodeRole.SINK,
            inputs=preview_inputs,
            outputs=(),
        ),
        "result_output": _make_descriptor(
            "result_output",
            translate("CVMessages", "Выход результата"),
            role=GraphNodeRole.SINK,
            inputs=preview_inputs,
            outputs=(),
            terminal=True,
        ),
    }
    condition_titles = {
        "condition_mask": "Площадь маски: условие",
        "condition_contours": "Число контуров: условие",
        "condition_detections": "Число объектов: условие",
        "condition_elements": "Число элементов: условие",
        "condition_text": "Текст: условие",
        "condition_value": "Данные: условие",
    }
    for node_type, title, aliases in (
        ("graph_subgraph", "Вложенная схема", ("подграф", "вызов", "subgraph", "workflow", "reuse")),
        ("roi_map", "Для каждого объекта", ("roi", "область", "каждый", "map", "collect", "batch", "crop")),
        ("graph_repeat", "Повторять обработку", ("повтор", "цикл", "loop", "repeat", "iterate")),
        ("graph_input", "Вход вложенной схемы", ("input", "вход", "параметр", "subgraph")),
    ):
        inputs = () if node_type == "graph_input" else (GraphPortSpec("image", "image", "Изображение"),)
        outputs = (GraphPortSpec("image", "image", "Изображение"),)
        if node_type == "graph_input":
            outputs = (GraphPortSpec("value", "values", "Данные"),)
        elif node_type == "roi_map":
            inputs += (GraphPortSpec("detections", "detections", "Объекты"),)
            outputs = (GraphPortSpec("values", "values", "Результаты ROI"),)
        catalog[node_type] = _make_descriptor(
            node_type, title, role=GraphNodeRole.SOURCE if node_type == "graph_input" else GraphNodeRole.CONTROL,
            inputs=inputs, outputs=outputs,
            category="composition", category_label="Вложенные схемы и ROI", default_params=composition_defaults(node_type),
            search_aliases=aliases, badge="ROI → results" if node_type == "roi_map" else "SCHEME",
            runtime_note="Вложенная схема с закреплённой версией, явным интерфейсом и ограничениями выполнения.")
    catalog["collect_detections"] = _make_descriptor(
        "collect_detections", "Собрать объекты", role=GraphNodeRole.CONTROL,
        category="composition", category_label="Вложенные схемы и ROI",
        inputs=(GraphPortSpec("detections", "detections", "Объекты", multi_input=True),),
        outputs=(GraphPortSpec("detections", "detections", "Объекты"),),
        default_params=control_defaults("collect_detections"), badge="N × detections",
        search_aliases=("собрать находки", "объединить объекты", "collect", "merge detections"),
        runtime_note="Сохраняет порядок входов и происхождение объектов, включая совпадающие рамки.")
    catalog["place_roi_masks"] = _make_descriptor(
        "place_roi_masks", "Разместить маски ROI", role=GraphNodeRole.CONTROL,
        category="composition", category_label="Вложенные схемы и ROI",
        inputs=(GraphPortSpec("image", "image", "Изображение"), GraphPortSpec("values", "values", "Результаты ROI")),
        outputs=(GraphPortSpec("mask", "mask", "Маска"), GraphPortSpec("values", "values", "Данные")),
        default_params=control_defaults("place_roi_masks"), badge="ROI → mask",
        search_aliases=("вернуть маски", "собрать маски", "положение", "place", "reproject"),
        runtime_note="Возвращает маски объектов на родительское изображение по геометрии выбранного выхода.")
    for node_type, title, kind, category, aliases in (
        ("mask_combine", "Операции с масками", "mask", "Маски и изображения",
         ("маска", "объединить", "пересечение", "вычесть", "xor", "union", "intersection", "subtract")),
        ("image_blend", "Смешать изображения", "image", "Маски и изображения",
         ("смешать", "прозрачность", "наложение", "blend", "alpha", "opacity")),
        ("extract_value", "Извлечь значение", "values", "Данные",
         ("значение", "поле", "число", "извлечь", "scalar", "extract", "data", "json")),
    ):
        inputs = ((GraphPortSpec("values", "values", "Данные"),) if kind == "values" else
                  (GraphPortSpec(f"{kind}_a", kind, "A"), GraphPortSpec(f"{kind}_b", kind, "B")))
        catalog[node_type] = _make_descriptor(
            node_type, title, role=GraphNodeRole.CONTROL, category="data" if kind == "values" else "composition",
            category_label=category, inputs=inputs,
            outputs=(GraphPortSpec(kind, kind, kind.title()),),
            default_params=control_defaults(node_type), search_aliases=aliases,
            badge="values → scalar" if kind == "values" else f"2 × {kind} → {kind}",
            runtime_note={
                "mask_combine": "Объединение, пересечение, A минус B или XOR. Обе маски обязательны; источник и координаты должны совпадать.",
                "image_blend": "Смешивает изображения A и B с заданной долей B. Оба входа обязательны; размеры, формат и координаты должны совпадать.",
                "extract_value": "Извлекает одиночное значение по пути к полю. 0, false и null сохраняются; отсутствующее поле и неверный тип — ошибки.",
            }[node_type],
        )
    for node_type, kind in PREDICATE_KINDS.items():
        catalog[node_type] = _make_descriptor(
            node_type, condition_titles[node_type], role=GraphNodeRole.CONTROL,
            category="control", category_label="Условия и выбор",
            inputs=(GraphPortSpec(kind, kind, kind.title()),),
            outputs=(GraphPortSpec("condition", "bool", "Условие"),
                     GraphPortSpec("values", "values", "Наблюдаемое значение")),
            default_params=control_defaults(node_type),
            search_aliases=("условие", "сравнить", "condition", "compare", "count", "threshold", kind),
            badge=f"{kind} → bool + values",
            runtime_note="Сравнивает результат CV. Отсутствующий или некорректный вход останавливает этот узел с ошибкой.",
        )
    catalog["logic_boolean"] = _make_descriptor(
        "logic_boolean", "Логика: И / ИЛИ / XOR / НЕ", role=GraphNodeRole.CONTROL,
        category="control", category_label="Условия и выбор",
        inputs=(GraphPortSpec("a", "bool", "A"), GraphPortSpec("b", "bool", "B", optional=True)),
        outputs=(GraphPortSpec("condition", "bool", "Условие"),
                 GraphPortSpec("values", "values", "Наблюдаемое значение")),
        default_params=control_defaults("logic_boolean"),
        search_aliases=("условие", "логика", "boolean", "and", "or", "not", "xor"),
        badge="bool → bool",
        runtime_note="Для НЕ нужен только вход a. Для И, ИЛИ и XOR подключите a и b.",
    )
    choice_labels = {"image": "изображение", "mask": "маска", "contours": "контуры",
                     "detections": "объекты", "elements": "элементы", "text": "текст", "values": "данные"}
    for node_type, kind in CONDITIONAL_KINDS.items():
        catalog[node_type] = _make_descriptor(
            node_type, f"Выбор по условию: {choice_labels[kind]}", role=GraphNodeRole.CONTROL,
            category="control", category_label="Условия и выбор",
            inputs=(GraphPortSpec("condition", "bool", "Условие"),
                    GraphPortSpec(f"true_{kind}", kind, "Да", optional=True),
                    GraphPortSpec(f"false_{kind}", kind, "Нет", optional=True)),
            outputs=(GraphPortSpec(kind, kind, kind.title()),),
            search_aliases=("если", "ветка", "выбор", "if", "switch", "branch", kind),
            badge=f"bool + {kind} → {kind}",
            runtime_note="Вычисляет выбранную ветвь. Отсутствующее условие или выбранный результат останавливает этот узел с ошибкой.",
        )
    temporal_note = "Выполняется при обработке последовательности кадров."
    unsupported_temporal = "Этот тип пока недоступен при обработке последовательности кадров."
    catalog.update(
        {
            "source_frame_stream": _make_descriptor(
                "source_frame_stream", "Frame Stream Input",
                role=GraphNodeRole.SOURCE, category="temporal",
                outputs=(GraphPortSpec("frames", "frame_stream", "Frame Stream"),),
                runtime_note=temporal_note,
                search_aliases=("video", "stream", "range", "live"),
                badge="clock · frame stream",
            ),
            "temporal_window": _make_descriptor(
                "temporal_window", "Temporal Window",
                role=GraphNodeRole.CONTROL, category="temporal",
                inputs=(GraphPortSpec("frames", "frame_stream", "Frame Stream"),),
                outputs=(GraphPortSpec("window", "frame_window", "Frame Window"),),
                runtime_supported=False, runtime_note=unsupported_temporal,
                default_params={"history_frames": 0, "future_frames": 0},
                badge="clock · state",
            ),
            "temporal_motion_detector": _make_descriptor(
                "temporal_motion_detector", "Motion Detector",
                role=GraphNodeRole.METHOD, category="temporal",
                inputs=(GraphPortSpec("frames", "frame_stream", "Frame Stream"),),
                outputs=(GraphPortSpec("motion", "observation_series", "Motion Series"),),
                runtime_note=temporal_note,
                default_params={"provider_id": "screph.opencv.motion_mog2.v1"},
                badge="clock · state",
            ),
            "temporal_stabilizer": _make_descriptor(
                "temporal_stabilizer", "Camera Stabilizer",
                role=GraphNodeRole.METHOD, category="temporal",
                inputs=(GraphPortSpec("frames", "frame_stream", "Frame Stream"),),
                outputs=(GraphPortSpec("stabilization", "observation_series", "Stabilization Series"),),
                runtime_note=temporal_note,
                default_params={},
                search_aliases=("stabilization", "camera motion"),
                badge="camera · state",
            ),
            "temporal_tracker": _make_descriptor(
                "temporal_tracker", "Object Tracker",
                role=GraphNodeRole.METHOD, category="temporal",
                inputs=(GraphPortSpec("frames", "frame_stream", "Frame Stream"),),
                outputs=(GraphPortSpec("tracks", "track_series", "Track Series"),),
                runtime_note=temporal_note,
                default_params={"provider_id": "screph.opencv.tracker_mil.v1"},
                badge="clock · state",
            ),
            "temporal_track_association": _make_descriptor(
                "temporal_track_association", "Track Association",
                role=GraphNodeRole.METHOD, category="temporal",
                inputs=(GraphPortSpec("detections", "observation_series", "Detection Series"),),
                outputs=(GraphPortSpec("tracks", "track_series", "Track Series"),),
                runtime_supported=False, runtime_note=unsupported_temporal,
                badge="identity · state",
            ),
            "temporal_event_builder": _make_descriptor(
                "temporal_event_builder", "Event Builder",
                role=GraphNodeRole.METHOD, category="temporal",
                inputs=(GraphPortSpec("observations", "observation_series", "Observation Series"),),
                outputs=(GraphPortSpec("events", "event_series", "Event Series"),),
                runtime_supported=False, runtime_note=unsupported_temporal,
                badge="interval · state",
            ),
            "temporal_reduce": _make_descriptor(
                "temporal_reduce", "Temporal Reduce",
                role=GraphNodeRole.UTILITY, category="temporal",
                inputs=(GraphPortSpec("observations", "observation_series", "Observation Series"),),
                outputs=(GraphPortSpec("summary", "observation_series", "Summary Series"),),
                runtime_supported=False, runtime_note=unsupported_temporal,
                badge="range aggregate",
            ),
        }
    )
    return catalog


def _method_to_graph_descriptor(
    method_descriptor: CVMethodDescriptor,
    default_params: Dict[str, object],
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> GraphNodeDescriptor:
    step_type = str(getattr(method_descriptor, "step_type", "") or "").strip()
    inputs = tuple(_graph_port_from_cv(port) for port in getattr(method_descriptor, "inputs", ()))
    outputs = tuple(_graph_port_from_cv(port) for port in getattr(method_descriptor, "outputs", ()))
    spatial_behavior = getattr(
        method_descriptor,
        "spatial_behavior",
        CVSpatialBehavior(),
    )
    category = str(getattr(method_descriptor, "category", "method") or "method")
    category_label, rank, badge = _quick_add_metadata(step_type, category, inputs, outputs)
    if step_type == "extract_contours":
        note = "Подключите один из двух входов. Для mask нужна маска, для image — изображение."
    elif any(port.kind in {"metrics", "artifacts"} for port in (*inputs, *outputs)):
        note = "Служебные порты metrics и artifacts не передаются в обычный выход покадрового графа."
    elif method_descriptor.changes_geometry:
        note = "Changes image geometry; downstream coordinate payloads need spatial remap."
    else:
        note = ""
    return GraphNodeDescriptor(
        node_type=step_type,
        title=str(
            getattr(method_descriptor, "display_name", "")
            or get_step_title(step_type, cv_mode=cv_mode)
        ),
        role=GraphNodeRole.METHOD,
        category=category,
        category_label=category_label,
        search_aliases=method_descriptor.discovery.aliases,
        discovery=method_descriptor.discovery,
        quick_add_rank=rank,
        badge=badge,
        inputs=inputs,
        outputs=outputs,
        structural=False,
        runtime_supported=True,
        runtime_note=note,
        terminal=bool(getattr(method_descriptor, "terminal_in_pipeline", False)),
        changes_geometry=bool(spatial_behavior.changes_geometry),
        spatial_behavior=spatial_behavior,
        default_params=dict(default_params or {}),
    )


@lru_cache(maxsize=64)
def _get_graph_node_catalog_cached(
    resolved_mode: AppMode,
    registry_token: tuple[object, ...],
) -> Mapping[str, GraphNodeDescriptor]:
    del registry_token
    catalog = dict(_build_structural_catalog())
    for method in get_pipeline_methods(cv_mode=resolved_mode):
        descriptor = method.get_descriptor()
        step_type = str(getattr(descriptor, "step_type", "") or "").strip()
        if not step_type:
            continue
        catalog[step_type] = _method_to_graph_descriptor(
            descriptor,
            merge_params_with_defaults(step_type, {}, cv_mode=resolved_mode),
            cv_mode=resolved_mode,
        )
    return MappingProxyType(catalog)


def get_graph_node_catalog(
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> Mapping[str, GraphNodeDescriptor]:
    """Build one catalog per process-local registry generation.

    Validation, rendering and runtime analysis all consult the same method
    registry. Rebuilding every method step definition for each lookup made a
    normal graph refresh take seconds and also allowed one refresh cycle to
    observe a different schema than the next one.
    """
    resolved_mode = parse_app_mode(cv_mode)
    return _get_graph_node_catalog_cached(
        resolved_mode,
        method_registry_cache_token(cv_mode=resolved_mode),
    )


def get_graph_node_authoring_catalog(
    cv_mode: AppMode | str = AppMode.GENERAL,
    *,
    execution_family: str = "frame",
) -> Mapping[str, GraphNodeDescriptor]:
    """Return only nodes users can add to the active execution family.

    The complete catalog remains available for validation and migration of
    authored inactive partitions. Temporal authoring exposes only the bounded
    subset accepted by ``temporal_graph_from_method_flow``.
    """

    catalog = get_graph_node_catalog(cv_mode)
    family = str(execution_family or "frame").strip().lower()
    if family == "frame":
        node_types = (
            node_type
            for node_type, descriptor in catalog.items()
            if str(descriptor.category or "") != "temporal"
        )
    elif family == "temporal":
        node_types = (
            node_type
            for node_type, descriptor in catalog.items()
            if descriptor.category == "temporal" and descriptor.runtime_supported
        )
    else:
        return MappingProxyType({})
    return MappingProxyType(
        {
            node_type: catalog[node_type]
            for node_type in node_types
        }
    )


def get_graph_node_descriptor(
    node_type: str,
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
    params: Mapping[str, object] | None = None,
) -> GraphNodeDescriptor | None:
    descriptor = get_graph_node_catalog(cv_mode).get(str(node_type or "").strip())
    if descriptor is not None and node_type in (*COMPOSITION_NODES, "graph_input") and params is not None:
        inputs, outputs = composition_ports(node_type, params)
        return replace(descriptor, inputs=inputs, outputs=outputs)
    if descriptor is not None and not descriptor.structural and params is not None:
        method = get_method_by_step_type(node_type, cv_mode=cv_mode)
        if method is not None and method.has_instance_ports:
            return _method_to_graph_descriptor(method.resolve_descriptor(dict(params)), dict(params), cv_mode=cv_mode)
    return descriptor


def graph_spec_cv_mode(spec: GraphSpec) -> AppMode:
    return parse_app_mode(getattr(spec, "cv_mode", AppMode.GENERAL))


def synchronize_graph_node_contracts(spec: GraphSpec) -> GraphSpec:
    """Refresh live node roles, ports and parameters from the method registry.

    Serialized ports are useful for inspecting a file, but they cannot be the
    runtime schema: a partial or stale snapshot otherwise validates against one
    contract and executes against another one.
    """
    cv_mode = graph_spec_cv_mode(spec)
    catalog = get_graph_node_catalog(cv_mode)
    for node in (getattr(spec, "nodes", None) or []):
        invalid_contract = False
        try:
            descriptor = get_graph_node_descriptor(node.node_type, cv_mode=cv_mode, params=node.params)
        except ValueError:
            # Keep malformed imported drafts repairable. No stored/default
            # ports may authorize execution of an invalid instance contract.
            descriptor = catalog.get(node.node_type)
            invalid_contract = True
        if descriptor is None:
            continue
        node.role = descriptor.role
        node.inputs = () if invalid_contract else tuple(descriptor.inputs or ())
        node.outputs = () if invalid_contract else tuple(descriptor.outputs or ())
        if descriptor.structural:
            params = dict(descriptor.default_params or {})
            params.update(dict(getattr(node, "params", {}) or {}))
            node.params = params
        else:
            authored = dict(getattr(node, "params", {}) or {})
            try:
                method = get_method_by_step_type(node.node_type, cv_mode=cv_mode)
                if method is not None:
                    method.validate_params(authored)
                node.params = merge_params_with_defaults(
                    descriptor.node_type, authored, cv_mode=cv_mode,
                )
            except (TypeError, ValueError):
                # Validation/compiler owns the diagnostic. Preserve invalid
                # imported values instead of crashing or clamping to success.
                node.params = {**dict(descriptor.default_params), **authored}
    return spec


def reconcile_graph_node_contracts(
    spec: GraphSpec,
) -> GraphContractReconciliation:
    """Return a catalog-resolved copy without changing the authored spec."""

    resolved = copy.deepcopy(spec)
    synchronize_graph_node_contracts(resolved)
    changes = []
    for authored, current in zip(
        tuple(getattr(spec, "nodes", ()) or ()),
        tuple(getattr(resolved, "nodes", ()) or ()),
    ):
        changed_fields = []
        if _role_value(authored.role) != _role_value(current.role):
            changed_fields.append("role")
        if _port_contracts(authored.inputs) != _port_contracts(current.inputs):
            changed_fields.append("inputs")
        if _port_contracts(authored.outputs) != _port_contracts(current.outputs):
            changed_fields.append("outputs")
        if dict(authored.params or {}) != dict(current.params or {}):
            changed_fields.append("params")
        if changed_fields:
            changes.append(
                GraphNodeContractChange(
                    node_id=str(authored.id or ""),
                    node_type=str(authored.node_type or ""),
                    changed_fields=tuple(changed_fields),
                )
            )
    return GraphContractReconciliation(
        spec=resolved,
        changes=tuple(changes),
    )


def _role_value(value: object) -> str:
    return str(getattr(value, "value", value) or "")


def _port_contracts(
    ports: Iterable[GraphPortSpec],
) -> tuple[tuple[object, ...], ...]:
    return tuple(
        (
            str(port.key or ""),
            str(port.kind or ""),
            str(port.label or ""),
            bool(port.optional),
            bool(port.multi_input),
            str(port.description or ""),
        )
        for port in tuple(ports or ())
    )


def build_graph_node(
    node_type: str,
    *,
    node_id: str | None = None,
    title: str | None = None,
    enabled: bool = True,
    params: Dict[str, object] | None = None,
    position: tuple[float, float] = (0.0, 0.0),
    metadata: Dict[str, object] | None = None,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> GraphNodeSpec:
    if node_type in COMPOSITION_NODES and (params is None or "definition" not in params):
        params = {**dict(params or {}), "definition": default_definition(node_type, cv_mode=cv_mode)}
    if node_type == "graph_input":
        params = {**composition_defaults(node_type), **dict(params or {})}
    descriptor = get_graph_node_descriptor(node_type, cv_mode=cv_mode, params=params)
    if descriptor is None:
        return new_graph_node(
            node_type=str(node_type or "").strip(),
            title=str(title or node_type or "").strip(),
            node_id=node_id,
            enabled=enabled,
            params=dict(params or {}),
            position=position,
            metadata=dict(metadata or {}),
        )
    merged_params = dict(descriptor.default_params or {})
    merged_params.update(dict(params or {}))
    node_metadata = dict(metadata or {})
    if descriptor.category == "temporal":
        node_metadata.setdefault("temporal_stateful", descriptor.node_type != "source_frame_stream")
        node_metadata.setdefault("execution_family", "temporal")
    return new_graph_node(
        node_type=descriptor.node_type,
        title=str(title or descriptor.title),
        role=descriptor.role,
        enabled=enabled,
        params=merged_params,
        inputs=descriptor.inputs,
        outputs=descriptor.outputs,
        position=position,
        metadata=node_metadata,
        node_id=node_id,
    )
