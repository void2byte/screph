from __future__ import annotations

import os
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Optional, Tuple, Union

from .defaults import DEFAULT_MATCH_THRESHOLD
from .window_binding import ProjectWindowBinding, ProjectWindowBindingError
from screph_capture.window_target import WindowHint
from .project_validation import (
    GuiProjectDocument,
    GuiProjectValidationError,
    GuiProjectValidationReport,
    GuiTemplateAsset,
    load_and_validate_gui_project,
    read_gui_project_document,
    validate_gui_project_document,
)
from screph_process.messages import translate


if TYPE_CHECKING:
    from .core import GuiBotController


class ProjectCoordinateError(ValueError):
    """Raised when project-local coordinates cannot be mapped to the desktop."""


@dataclass
class GuiElement:
    id: str
    display_id: str
    _bounding_box: Dict[str, Any]
    description: str
    image_path: Optional[str]
    source_bounding_box: Dict[str, Any]
    source_coordinate_space: str
    template_assets: Tuple[GuiTemplateAsset, ...] = ()
    selected_template_sha256: Optional[str] = None
    _source_projection: Mapping[str, Any] = field(default_factory=dict, repr=False)
    _window_binding: ProjectWindowBinding | None = field(default=None, repr=False)

    @property
    def bounding_box(self) -> Dict[str, Any]:
        if self._window_binding is None:
            return dict(self._bounding_box)
        projection = {
            **self._source_projection,
            "target_rect": _resolve_window_target(self._window_binding),
        }
        return _project_bounding_box(self.source_bounding_box, projection)

    @property
    def area(self) -> Tuple[int, int, int, int]:
        """Return the element area in physical virtual-desktop pixels."""

        bb = self.bounding_box
        return bb["x1"], bb["y1"], bb["width"], bb["height"]

    @property
    def center(self) -> Tuple[int, int]:
        bb = self.bounding_box
        return bb["x1"] + bb["width"] // 2, bb["y1"] + bb["height"] // 2


def get_am_parameters(
    default_threshold: float = DEFAULT_MATCH_THRESHOLD,
    default_timeout: float = 30.0,
    default_interval: float = 0.5,
) -> Tuple[float, float, float]:
    threshold = float(os.getenv("AM_THRESHOLD", str(default_threshold)))
    timeout = float(os.getenv("AM_TIMEOUT", str(default_timeout)))
    interval = float(os.getenv("AM_INTERVAL", str(default_interval)))
    return threshold, timeout, interval


def _resolve_threshold(override: Optional[float]) -> float:
    if override is not None:
        return override
    env_threshold = os.environ.get("AM_THRESHOLD") or os.environ.get(
        "AUTOPILOT_THRESHOLD"
    )
    if env_threshold:
        try:
            return float(env_threshold)
        except ValueError:
            pass
    return DEFAULT_MATCH_THRESHOLD


def _require_project_json_path(path_value: Union[str, Path]) -> Path:
    path = Path(path_value).expanduser()
    if not path.is_absolute():
        raise ValueError("project JSON path must be explicit and absolute")
    if path.is_symlink():
        raise ValueError("project JSON path cannot be a symlink")
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise FileNotFoundError(f"project JSON file is unavailable: {path}") from exc
    if not resolved.is_file() or resolved.suffix.casefold() != ".json":
        raise FileNotFoundError(f"project JSON file is unavailable: {resolved}")
    return resolved


def _required_int(value: Any, *, field: str) -> int:
    if isinstance(value, bool):
        raise ProjectCoordinateError(translate(
            "AutomationMessages",
            "{field} должен быть целым числом",
        ).format(field=field))
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ProjectCoordinateError(translate(
            "AutomationMessages",
            "{field} должен быть целым числом",
        ).format(field=field)) from exc


def _physical_rect(payload: Mapping[str, Any], *, field: str) -> Dict[str, int]:
    rect = {
        "x": _required_int(payload.get("x"), field=f"{field}.x"),
        "y": _required_int(payload.get("y"), field=f"{field}.y"),
        "w": _required_int(payload.get("w"), field=f"{field}.w"),
        "h": _required_int(payload.get("h"), field=f"{field}.h"),
    }
    if rect["w"] <= 0 or rect["h"] <= 0:
        raise ProjectCoordinateError(
            translate(
                "AutomationMessages",
                "{field} должен иметь положительный размер, получено {w}x{h}",
            ).format(field=field, w=rect['w'], h=rect['h'])
        )
    return rect


def _resolve_monitor_target(target: Mapping[str, Any]) -> Dict[str, int]:
    monitor_id = str(target.get("monitor_device_name") or "").strip()
    if not monitor_id:
        raise ProjectCoordinateError(
            translate(
                "AutomationMessages",
                "capture_target.monitor_device_name отсутствует для мониторного кадра",
            )
        )
    try:
        from screph_capture.desktop_targets import (
            get_monitor_by_device_name,
        )

        monitor = get_monitor_by_device_name(monitor_id)
    except Exception as exc:
        raise ProjectCoordinateError(
            translate(
                "AutomationMessages",
                "Монитор проекта {monitor_id!r} недоступен: {exc}",
            ).format(monitor_id=monitor_id, exc=exc)
        ) from exc
    return {
        "x": int(monitor.rect.left),
        "y": int(monitor.rect.top),
        "w": int(monitor.rect.width),
        "h": int(monitor.rect.height),
    }


def project_window_hint(data: Mapping[str, Any]) -> WindowHint | None:
    """Read descriptive provenance only; never recover a persisted native ID."""
    context = data.get("capture_context")
    target = context.get("capture_target") if isinstance(context, Mapping) else None
    if not isinstance(target, Mapping) or target.get("kind") != "window":
        return None
    contract = data.get("coordinate_contract")
    if not isinstance(contract, Mapping) or contract.get("space") != "screenshot_raw_px":
        raise ProjectCoordinateError(translate(
            "AutomationMessages",
            "Проект окна должен хранить координаты screenshot_raw_px.",
        ))
    obsolete = {"window_hwnd", "window_process_id", "window_class_name", "window_title",
                "window_reference", "hwnd", "xid", "reference"}
    if obsolete.intersection(target):
        raise ProjectCoordinateError(translate(
            "AutomationMessages",
            "capture_target содержит устаревшую привязку окна.",
        ))
    try:
        return WindowHint.from_dict(target.get("window_hint"))
    except ValueError as exc:
        raise ProjectCoordinateError(translate(
            "AutomationMessages",
            "capture_target.window_hint отсутствует или недопустим.",
        )) from exc


def _resolve_window_target(binding: ProjectWindowBinding | None) -> Dict[str, int]:
    if not isinstance(binding, ProjectWindowBinding):
        raise ProjectCoordinateError(
            translate(
                "AutomationMessages",
                "Для проекта окна требуется явный выбор через open_project_window_binding.",
            )
        )
    try:
        rect = binding.current_window().rect
    except ProjectWindowBindingError as exc:
        raise ProjectCoordinateError(str(exc)) from exc
    return {
        "x": int(rect.left),
        "y": int(rect.top),
        "w": int(rect.width),
        "h": int(rect.height),
    }


def _project_source_coordinate_context(data: Mapping[str, Any]) -> Dict[str, Any]:
    """Validate saved coordinate provenance without contacting a live desktop."""
    contract = data.get("coordinate_contract")
    if not isinstance(contract, Mapping):
        raise ProjectCoordinateError(translate(
            "AutomationMessages",
            "В проекте отсутствует coordinate_contract",
        ))
    source_space = str(contract.get("space") or "").strip()
    if source_space not in {"screenshot_raw_px", "screen_physical_px"}:
        raise ProjectCoordinateError(
            translate(
                "AutomationMessages",
                "Неподдерживаемое пространство координат проекта: {source_space!r}",
            ).format(source_space=source_space)
        )
    if str(contract.get("units") or "").strip() != "px":
        raise ProjectCoordinateError(translate(
            "AutomationMessages",
            "coordinate_contract.units должен быть 'px'",
        ))
    if str(contract.get("origin") or "").strip() != "top_left":
        raise ProjectCoordinateError(
            translate("AutomationMessages", "coordinate_contract.origin должен быть 'top_left'")
        )
    if source_space == "screen_physical_px":
        return {"source_space": source_space}

    capture_context = data.get("capture_context")
    if not isinstance(capture_context, Mapping):
        raise ProjectCoordinateError(
            translate("AutomationMessages", "Для screenshot_raw_px отсутствует capture_context")
        )
    raw_size = capture_context.get("raw_size_px")
    if not isinstance(raw_size, Mapping):
        raise ProjectCoordinateError(
            translate(
                "AutomationMessages",
                "Для screenshot_raw_px отсутствует capture_context.raw_size_px",
            )
        )
    source_rect = {
        "x": 0,
        "y": 0,
        "w": _required_int(
            raw_size.get("w", raw_size.get("width")),
            field="capture_context.raw_size_px.w",
        ),
        "h": _required_int(
            raw_size.get("h", raw_size.get("height")),
            field="capture_context.raw_size_px.h",
        ),
    }
    if source_rect["w"] <= 0 or source_rect["h"] <= 0:
        raise ProjectCoordinateError(
            translate(
                "AutomationMessages",
                "capture_context.raw_size_px должен иметь положительный размер",
            )
        )
    return {"source_space": source_space, "source_rect": source_rect}


def _project_coordinate_context(
    data: Mapping[str, Any], *, window_binding: ProjectWindowBinding | None = None,
) -> Dict[str, Any]:
    """Resolve the live execution target after validating source coordinates."""
    projection = _project_source_coordinate_context(data)
    if projection["source_space"] == "screen_physical_px":
        return projection

    capture_context = data["capture_context"]
    target = capture_context.get("capture_target")
    if not isinstance(target, Mapping):
        raise ProjectCoordinateError(
            translate(
                "AutomationMessages",
                "Проект не содержит достоверную capture_target для экранной проекции",
            )
        )
    if str(target.get("coordinate_space") or "").strip() != "screen_physical_px":
        raise ProjectCoordinateError(
            translate(
                "AutomationMessages",
                "capture_target.coordinate_space должен быть 'screen_physical_px'",
            )
        )
    target_kind = str(target.get("kind") or "").strip()
    if target_kind == "monitor":
        target_rect = _resolve_monitor_target(target)
    elif target_kind == "window":
        project_window_hint(data)
        target_rect = _resolve_window_target(window_binding)
    elif target_kind == "region":
        rect = target.get("rect")
        if not isinstance(rect, Mapping):
            raise ProjectCoordinateError(
                translate(
                    "AutomationMessages",
                    "capture_target.rect отсутствует для области экрана",
                )
            )
        target_rect = _physical_rect(rect, field="capture_target.rect")
    else:
        raise ProjectCoordinateError(
            translate(
                "AutomationMessages",
                "Неподдерживаемый capture_target.kind: {target_kind!r}",
            ).format(target_kind=target_kind)
        )
    return {**projection, "target_rect": target_rect}


def _source_bounding_box(
    bounding_box: Mapping[str, Any],
    projection: Mapping[str, Any],
) -> Dict[str, int]:
    source_box = {
        "x1": _required_int(bounding_box.get("x1"), field="bounding_box.x1"),
        "y1": _required_int(bounding_box.get("y1"), field="bounding_box.y1"),
        "width": _required_int(
            bounding_box.get("width"),
            field="bounding_box.width",
        ),
        "height": _required_int(
            bounding_box.get("height"),
            field="bounding_box.height",
        ),
    }
    if source_box["width"] <= 0 or source_box["height"] <= 0:
        raise ProjectCoordinateError(
            translate(
                "AutomationMessages",
                "bounding_box должен иметь положительные width и height",
            )
        )
    if projection["source_space"] == "screen_physical_px":
        return source_box

    source_rect = projection["source_rect"]
    if (
        source_box["x1"] < 0
        or source_box["y1"] < 0
        or source_box["x1"] + source_box["width"] > source_rect["w"]
        or source_box["y1"] + source_box["height"] > source_rect["h"]
    ):
        raise ProjectCoordinateError(
            translate(
                "AutomationMessages",
                "bounding_box выходит за границы исходного снимка {w}x{h}: {source_box}",
            ).format(w=source_rect['w'], h=source_rect['h'], source_box=source_box)
        )

    return source_box


def _project_bounding_box(
    bounding_box: Mapping[str, Any],
    projection: Mapping[str, Any],
) -> Dict[str, int]:
    source_box = _source_bounding_box(bounding_box, projection)
    if projection["source_space"] == "screen_physical_px":
        return source_box
    source_rect = projection["source_rect"]
    target_rect = projection["target_rect"]
    # Floor the inclusive origin and ceil the exclusive end. Rounding both
    # edges and forcing width=1 could put a small downscaled box outside target.
    x1 = target_rect["x"] + source_box["x1"] * target_rect["w"] // source_rect["w"]
    y1 = target_rect["y"] + source_box["y1"] * target_rect["h"] // source_rect["h"]
    x2 = target_rect["x"] + (
        (source_box["x1"] + source_box["width"]) * target_rect["w"]
        + source_rect["w"] - 1
    ) // source_rect["w"]
    y2 = target_rect["y"] + (
        (source_box["y1"] + source_box["height"]) * target_rect["h"]
        + source_rect["h"] - 1
    ) // source_rect["h"]
    return {
        "x1": int(x1),
        "y1": int(y1),
        "width": x2 - x1,
        "height": y2 - y1,
    }


def _materialize_project_elements(
    document: GuiProjectDocument,
    report: GuiProjectValidationReport,
    *, window_binding: ProjectWindowBinding | None = None, project_files=None,
) -> List[GuiElement]:
    data = document.payload
    if isinstance(window_binding, ProjectWindowBinding):
        try:
            window_binding.validate_document(document)
        except ProjectWindowBindingError as exc:
            raise ProjectCoordinateError(str(exc)) from exc
    projection = _project_coordinate_context(data, window_binding=window_binding)
    live_binding = window_binding if project_window_hint(data) is not None else None
    elements: List[GuiElement] = []
    for element_payload in data["gui_elements"]:
        element_id = str(element_payload["id"])
        template_assets = report.assets_for_element(element_id)
        selected_asset = report.selected_asset(element_id)
        source_bounding_box = dict(element_payload["bounding_box"])
        elements.append(
            GuiElement(
                id=element_id,
                display_id=str(element_payload["display_id"]),
                _bounding_box=_project_bounding_box(
                    source_bounding_box,
                    projection,
                ),
                description=str(element_payload.get("description_human", "")),
                image_path=(
                    None if selected_asset is None
                    else str(selected_asset.resolved_path) if project_files is not None
                    else selected_asset.relative_path
                ),
                source_bounding_box=source_bounding_box,
                source_coordinate_space=str(projection["source_space"]),
                template_assets=template_assets,
                selected_template_sha256=(
                    None if selected_asset is None else selected_asset.sha256
                ),
                _source_projection=projection,
                _window_binding=live_binding,
            )
        )
    return elements


def load_project_elements(
    json_path: Union[str, Path], *, window_binding: ProjectWindowBinding | None = None,
    project_files=None,
) -> List[GuiElement]:
    resolved_path = _require_project_json_path(json_path)
    document, report = load_and_validate_gui_project(resolved_path, project_files=project_files)
    return _materialize_project_elements(document, report, window_binding=window_binding,
                                         project_files=project_files)


def load_project(
    json_path: Union[str, Path],
    threshold: Optional[float] = None,
    *, window_binding: ProjectWindowBinding | None = None, project_files=None,
) -> Tuple[GuiBotController, List[GuiElement]]:
    """Open an independent controller. The caller owns it and must close it.

    Keep the window binding alive around both loading and use. Enter
    ``with bot:`` immediately after unpacking the returned pair.
    """
    json_path = _require_project_json_path(json_path)
    document, report = load_and_validate_gui_project(json_path, project_files=project_files)
    elements = _materialize_project_elements(document, report, window_binding=window_binding,
                                             project_files=project_files)
    value = _resolve_threshold(threshold)
    # Validation and load_project_elements must not import the capture stack.
    from .core import GuiBotController
    from screph_input.actuation import common_input_actuation_config

    config = common_input_actuation_config({
        "templates_dir": str(document.path.parent),
        "threshold": value,
        "autoload_templates": False,
        "project_diagnostics": report.diagnostics(),
    })
    with ExitStack() as opening:
        controller = opening.enter_context(GuiBotController(template_config=config))
        for element in elements:
            selected_asset = report.selected_asset(element.id)
            if selected_asset is None:
                continue
            from screen_selector.cv.image_artifacts.reader import image_reader, is_image_view

            template = (
                image_reader.read(
                    selected_asset.resolved_path,
                    expected_sha256="sha256:" + selected_asset.sha256, verify=True,
                    project_files=project_files,
                    project_ref=selected_asset.relative_path if project_files is not None else None,
                )
                if is_image_view(selected_asset.relative_path)
                else str(selected_asset.resolved_path)
            )
            if not controller.add_template(element.id, template):
                raise GuiProjectValidationError(
                    f"template recognizer rejected {element.id!r} asset "
                    f"{selected_asset.relative_path!r}"
                )
        # Transfer ownership only when every template has been registered.
        controller.session.raise_if_cancelled()
        opening.pop_all()
    return controller, elements


def validate_project(
    json_path: Union[str, Path],
    *,
    require_gui_targets: bool = False,
) -> Tuple[bool, List[str]]:
    """Validate saved project data, assets and source bounds without live I/O.

    Saving/generating a program must work when its captured window has closed
    or its monitor is disconnected. The executing loader resolves the live
    target separately; a successful offline validation is not input readiness.
    GUI script delivery requests ``require_gui_targets`` because its generated
    entrypoint operates on GUI regions, not feature-only Industrial/SLAM data.
    """
    errors: List[str] = []
    try:
        json_path = _require_project_json_path(json_path)
    except (FileNotFoundError, ValueError) as exc:
        return False, [str(exc)]

    try:
        document = read_gui_project_document(json_path)
        report = validate_gui_project_document(document)
    except GuiProjectValidationError as exc:
        return False, [str(exc)]
    if not report.ok:
        return False, [issue.render() for issue in report.errors]
    data = document.payload
    if require_gui_targets and not data["gui_elements"]:
        return False, [
            "GUI script delivery requires at least one GUI region target; "
            "use the Screph CV consumer for a project without GUI targets"
        ]

    try:
        projection = _project_source_coordinate_context(data)
        project_window_hint(data)
    except ProjectCoordinateError as exc:
        return False, [translate(
            "AutomationMessages",
            "Неверные исходные координаты проекта: {exc}",
        ).format(exc=exc)]

    for index, element_payload in enumerate(data["gui_elements"]):
        element_id = element_payload.get("id", f"element_{index}")

        bounding_box = element_payload.get("bounding_box")
        if isinstance(bounding_box, Mapping):
            try:
                element_projection = projection
                geometry = element_payload.get("geometry")
                if isinstance(geometry, Mapping):
                    source = geometry.get("source")
                    element_projection = _project_source_coordinate_context({
                        "coordinate_contract": geometry,
                        "capture_context": {"raw_size_px": (
                            source.get("size_px") if isinstance(source, Mapping) else None)},
                    })
                _source_bounding_box(bounding_box, element_projection)
            except ProjectCoordinateError as exc:
                errors.append(
                    translate(
                        "AutomationMessages",
                        "Элемент {element_id!r}: неверные исходные координаты: {exc}",
                    ).format(element_id=element_id, exc=exc)
                )

    return not errors, errors
