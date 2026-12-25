"""Depth is a numeric artifact; its colour preview is never a measurement."""

from __future__ import annotations

from copy import deepcopy
import hashlib

import numpy as np
from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QImage

from vision.depth import colourize_depth, load_depth
from runtime.ml.depth_process import DepthRuntimeError, estimate_depth_in_runtime
from runtime.job_interruption import JobCancelled, JobDeadlineExceeded
from .runtime_selection import selected_depth_python
from ..core.nodes import TypedCVMethod
from ..core.schema import Choice, ParamDef
from ..core.schema_helpers import defaults_from_schema
from ..core.spatial import ensure_spatial_state
from ..core.types import CVOutputPort, CVDataKind, CVResult, CVResultStatus



class DepthCVMethod(TypedCVMethod):
    name = "Depth"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Карта глубины")
    step_type = "depth_estimation"
    category = "analysis"
    supports_headless = True
    # Numeric artifacts are not ordinary images/masks. Graph payload routing
    # needs a dedicated depth port before this operation can participate there.
    supports_pipeline = False
    replace_derived_payloads = True
    output_ports = (
        CVOutputPort("artifacts", CVDataKind.ARTIFACTS, "Depth map"),
        CVOutputPort("preview", CVDataKind.PREVIEW, "Preview"),
    )

    def get_params_schema(self, panel):
        return (
            ParamDef("source", QCoreApplication.translate('DepthCVMethod', "Источник глубины"), "choice", "model", choices=(
                Choice("model", QCoreApplication.translate('DepthCVMethod', "Оценка по изображению")),
                Choice("file", QCoreApplication.translate('DepthCVMethod', "Готовая численная карта")),
            )),
            ParamDef("profile", QCoreApplication.translate('DepthCVMethod', "Модель"), "choice", "relative_small", choices=(
                Choice("relative_small", QCoreApplication.translate('DepthCVMethod', "Depth Anything V2 Small — относительная")),
                Choice("metric_indoor_small", QCoreApplication.translate('DepthCVMethod', "Depth Anything V2 Small — помещения, до 20 м")),
                Choice("metric_outdoor_small", QCoreApplication.translate('DepthCVMethod', "Depth Anything V2 Small — улица, до 80 м")),
            ), help=QCoreApplication.translate('DepthCVMethod', "Метрическая оценка модели не является измерением датчика. Относительная карта не имеет масштаба в метрах.")),
            ParamDef("model_path", QCoreApplication.translate('DepthCVMethod', "Каталог локальной модели"), "str", "",
                     help=QCoreApplication.translate('DepthCVMethod', "Каталог Transformers: config.json, preprocessor_config.json, model.safetensors. Во время расчёта файлы не загружаются из сети.")),
            ParamDef("device", QCoreApplication.translate('DepthCVMethod', "Устройство"), "choice", "cpu", choices=(
                Choice("cpu", QCoreApplication.translate("CVParameterLabels", "CPU")), Choice("cuda", QCoreApplication.translate("CVParameterLabels", "CUDA")),
            ), help=QCoreApplication.translate('DepthCVMethod', "Используется выбранная ML-среда во вкладке «Компоненты и среды». Расчёт выполняется в отдельном процессе; среда приложения не подставляется автоматически.")),
            ParamDef("depth_path", QCoreApplication.translate('DepthCVMethod', "Файл карты глубины"), "str", "",
                     help=QCoreApplication.translate('DepthCVMethod', "NPY, NPZ или одноканальный PNG/TIFF. Карта должна точно соответствовать текущей области изображения; автоматического совмещения нет.")),
            ParamDef("units", QCoreApplication.translate('DepthCVMethod', "Единицы входного файла"), "choice", "m", choices=(
                Choice("m", QCoreApplication.translate('DepthCVMethod', "Метры")), Choice("mm", QCoreApplication.translate('DepthCVMethod', "Миллиметры")),
            ), help=QCoreApplication.translate('DepthCVMethod', "Для NPZ Screph используются сохранённые единицы и происхождение.")),
            ParamDef("palette", QCoreApplication.translate('DepthCVMethod', "Цветовая карта"), "choice", "turbo", choices=(
                Choice("turbo", QCoreApplication.translate("CVParameterLabels", "Turbo")), Choice("viridis", QCoreApplication.translate("CVParameterLabels", "Viridis")),
                Choice("gray", QCoreApplication.translate('DepthCVMethod', "Оттенки серого")),
            )),
        )

    def get_default_params(self, panel):
        return defaults_from_schema(self.get_params_schema(panel))

    def run(self, panel, roi_img, params, *, force_save=False):
        return self._run(roi_img, params, panel=panel)

    def run_node_result(self, frame, params, *, context=None):
        result = self._run(frame.working_image, params,
                           checkpoint=getattr(context, "checkpoint", None),
                           panel=getattr(context, "panel", None),
                           python_executable=getattr(context, "python_executable", None))
        payload = result.artifacts.get("depth_map")
        if payload is not None:
            # The snapshot belongs to these exact processing pixels. It must
            # not inherit a later frame's crop, source revision or mapping.
            payload["provenance"]["coordinate_space"] = "current_roi"
            payload["provenance"]["spatial_state"] = ensure_spatial_state(
                frame.data, base_image=frame.base_image,
                current_image=frame.working_image,
            ).to_data()
            payload["provenance"]["source_identity"] = deepcopy(
                frame.data.get("source_identity", {}))
        return result

    def _run(self, image, params, *, checkpoint=None, panel=None, python_executable=None):
        options = {**self.get_default_params(None), **dict(params or {})}
        try:
            if image is None or not isinstance(image, np.ndarray) or image.size == 0:
                raise ValueError(QCoreApplication.translate('DepthCVMethod', "Нужно исходное изображение или область обработки."))
            if callable(checkpoint) and checkpoint() is False:
                raise InterruptedError("Depth operation cancelled")
            if options["source"] == "model":
                depth = estimate_depth_in_runtime(image, model_path=options["model_path"],
                                       python_executable=selected_depth_python(panel=panel, python_executable=python_executable),
                                       profile=options["profile"], device=options["device"],
                                       checkpoint=checkpoint)
            elif options["source"] == "file":
                depth = load_depth(options["depth_path"], units=options["units"],
                                   expected_shape=image.shape[:2])
            else:
                raise ValueError(QCoreApplication.translate('DepthCVMethod', "Неизвестный источник глубины."))
            if callable(checkpoint) and checkpoint() is False:
                raise InterruptedError("Depth operation cancelled")
            if depth.provenance.get("import_kind") == "depth_npz" and "origin_provenance" not in depth.provenance:
                # Re-association with a new ROI must retain the original
                # model/source identity, even if only dimensions were checked.
                depth.provenance["origin_provenance"] = deepcopy(depth.provenance)
            depth.provenance["source_image_sha256"] = hashlib.sha256(
                np.ascontiguousarray(image).tobytes()).hexdigest()
            raster = np.ascontiguousarray(colourize_depth(depth, palette=options["palette"]))
            preview = QImage(raster.data, raster.shape[1], raster.shape[0],
                             raster.strides[0], QImage.Format.Format_BGR888).copy()
            valid = depth.values[depth.valid_mask]
            return CVResult(
                preview_qimg=preview,
                artifacts={"depth_map": depth.to_payload()},
                metrics={"depth_units": depth.units, "depth_semantics": depth.semantics,
                         "depth_valid_pixels": int(valid.size),
                         "depth_min": float(valid.min()) if valid.size else None,
                         "depth_max": float(valid.max()) if valid.size else None},
                status=CVResultStatus.OK if valid.size else CVResultStatus.OK_EMPTY,
                replace_derived_payloads=True,
            )
        except (ValueError, FileNotFoundError) as exc:
            return CVResult.failure(str(exc), status=CVResultStatus.USER_CONFIG_ERROR,
                                    code="depth_configuration", source=self.step_type)
        except (InterruptedError, JobCancelled, JobDeadlineExceeded):
            raise
        except DepthRuntimeError as exc:
            return CVResult.failure(str(exc), code=exc.code, source=self.step_type)
        except Exception as exc:
            return CVResult.failure(str(exc), code="depth_runtime", source=self.step_type)
