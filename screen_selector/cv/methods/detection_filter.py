"""A typed object filter shared by graph and linear processing."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from vision.cv_algorithms.detection_records import (
    FILTER_DEFAULTS, MAX_DETECTIONS, filter_detections, validate_filter_params,
)
from .core.nodes import TypedCVMethod
from .core.schema import Choice, ParamDef
from .core.types import CVDataKind, CVInputPort, CVOutputPort, CVResult, CVResultStatus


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
            ParamDef("labels", QCoreApplication.translate("DetectionFilterStep", "Классы"), "str", "",
                     help=QCoreApplication.translate("DetectionFilterStep", "Точные имена через запятую; регистр учитывается. Пустое поле — все классы.")),
            ParamDef("min_score", QCoreApplication.translate("DetectionFilterStep", "Минимальная уверенность"), "float", 0.0, 0.0, 1.0, 0.01,
                     decimals=3, special_value_text=QCoreApplication.translate("DetectionFilterStep", "Не проверять"),
                     help=QCoreApplication.translate("DetectionFilterStep", "Оценка от 0 до 1. Для ненулевого порога каждый входной объект должен иметь score.")),
            ParamDef("min_area", QCoreApplication.translate("DetectionFilterStep", "Минимальная площадь рамки"), "float", 0.0, 0.0, 1e12, 1.0,
                     decimals=2, suffix=QCoreApplication.translate("DetectionFilterStep", " пикс.²")),
            ParamDef("max_area", QCoreApplication.translate("DetectionFilterStep", "Максимальная площадь рамки"), "float", 0.0, 0.0, 1e12, 1.0,
                     decimals=2, suffix=QCoreApplication.translate("DetectionFilterStep", " пикс.²"), special_value_text=QCoreApplication.translate("DetectionFilterStep", "Без ограничения"),
                     help=QCoreApplication.translate("DetectionFilterStep", "Площадь прямоугольной рамки во входных координатах; это не площадь маски объекта.")),
            ParamDef("sort_by", QCoreApplication.translate("DetectionFilterStep", "Порядок объектов"), "choice", "input", choices=(
                Choice("input", QCoreApplication.translate("DetectionFilterStep", "Как на входе")), Choice("score", QCoreApplication.translate("DetectionFilterStep", "Сначала уверенные")),
                Choice("area", QCoreApplication.translate("DetectionFilterStep", "Сначала крупные")), Choice("left_to_right", QCoreApplication.translate("DetectionFilterStep", "Слева направо")),
                Choice("top_to_bottom", QCoreApplication.translate("DetectionFilterStep", "Сверху вниз"))),
                help=QCoreApplication.translate("DetectionFilterStep", "При равных значениях сохраняется исходный порядок.")),
            ParamDef("max_objects", QCoreApplication.translate("DetectionFilterStep", "Максимум объектов"), "int", 0, 0, MAX_DETECTIONS, 1,
                     special_value_text=QCoreApplication.translate("DetectionFilterStep", "Все подходящие"),
                     help=QCoreApplication.translate("DetectionFilterStep", "Ограничение применяется после фильтрации и сортировки.")),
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
                QCoreApplication.translate("DetectionFilterStep", "Не удалось отфильтровать объекты: {}").format(str(exc)),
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
