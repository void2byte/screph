"""A typed object filter shared by graph and linear processing."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from vision.cv_algorithms.detection_records import (
    FILTER_DEFAULTS, MAX_DETECTIONS, filter_detections, validate_filter_params,
)
from .core.nodes import TypedCVMethod
from .core.schema import Choice, ParamDef
from .core.types import CVDataKind, CVInputPort, CVOutputPort, CVResult, CVResultStatus


def _tr(text):
    return QCoreApplication.translate("DetectionFilterStep", text)


class DetectionFilterStep(TypedCVMethod):
    name = "Filter-Detections"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Фильтр объектов")
    step_type = "filter_detections"
    category = "utility"
    pipeline_only = True
    supports_ui = False
    replace_derived_payloads = True
    input_ports = (CVInputPort("detections", CVDataKind.DETECTIONS, "Объекты"),)
    output_ports = (CVOutputPort("detections", CVDataKind.DETECTIONS, "Объекты"),)

    def get_params_schema(self, panel):
        return (
            ParamDef("labels", _tr("Классы"), "str", "",
                     help=_tr("Точные имена через запятую; регистр учитывается. Пустое поле — все классы.")),
            ParamDef("min_score", _tr("Минимальная уверенность"), "float", 0.0, 0.0, 1.0, 0.01,
                     decimals=3, special_value_text=_tr("Не проверять"),
                     help=_tr("Оценка от 0 до 1. Для ненулевого порога каждый входной объект должен иметь score.")),
            ParamDef("min_area", _tr("Минимальная площадь рамки"), "float", 0.0, 0.0, 1e12, 1.0,
                     decimals=2, suffix=_tr(" пикс.²")),
            ParamDef("max_area", _tr("Максимальная площадь рамки"), "float", 0.0, 0.0, 1e12, 1.0,
                     decimals=2, suffix=_tr(" пикс.²"), special_value_text=_tr("Без ограничения"),
                     help=_tr("Площадь прямоугольной рамки во входных координатах; это не площадь маски объекта.")),
            ParamDef("sort_by", _tr("Порядок объектов"), "choice", "input", choices=(
                Choice("input", _tr("Как на входе")), Choice("score", _tr("Сначала уверенные")),
                Choice("area", _tr("Сначала крупные")), Choice("left_to_right", _tr("Слева направо")),
                Choice("top_to_bottom", _tr("Сверху вниз"))),
                help=_tr("При равных значениях сохраняется исходный порядок.")),
            ParamDef("max_objects", _tr("Максимум объектов"), "int", 0, 0, MAX_DETECTIONS, 1,
                     special_value_text=_tr("Все подходящие"),
                     help=_tr("Ограничение применяется после фильтрации и сортировки.")),
        )

    def get_default_params(self, panel):
        return dict(FILTER_DEFAULTS)

    def validate_params(self, params):
        validate_filter_params(params)

    def _filter(self, detections, params):
        try:
            result = filter_detections(detections, params)
        except ValueError as exc:
            return CVResult.failure(
                _tr("Не удалось отфильтровать объекты: {}").format(str(exc)),
                status=CVResultStatus.USER_CONFIG_ERROR, code="invalid_detection_filter",
                source=self.step_type,
            )
        return CVResult(detections=result, replace_derived_payloads=True,
                        status=CVResultStatus.OK if result else CVResultStatus.OK_EMPTY,
                        metrics={"input_count": len(detections), "selected_count": len(result)})

    def run_node_result(self, frame, params, *, context=None):
        inputs = getattr(context, "connected_inputs", None)
        detections = inputs.get("detections") if inputs is not None else frame.detections
        return self._filter(detections, params)

    def run_as_step(self, img, params, state, *, panel=None):
        return self._filter(state.get("detections"), params)
