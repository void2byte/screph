"""Editable GUI-only circular stroke measurement; no application-specific policy."""
from __future__ import annotations

from PySide6.QtCore import QCoreApplication
from vision.cv_algorithms.circular_progress import circular_progress_probe
from ..core.base import BaseCVMethod
from ..core.schema import ParamDef
from ..core.schema_helpers import defaults_from_schema
from ..core.types import CVDataKind, CVInputPort, CVOutputPort, CVResult, CVResultStatus
from ...programmable.values import CVValuePayload
from ...utils.roi import numpy_mask_to_qimage


class CircularProgressCVMethod(BaseCVMethod):
    name = 'GUI-Circular-Progress'
    step_type = 'gui_circular_progress'
    category = 'gui'
    supports_headless = True
    replace_derived_payloads = True
    presentation_support = 'exact_mask'
    input_ports = (CVInputPort('image', CVDataKind.IMAGE, 'Image'),)
    output_ports = (CVOutputPort('values', CVDataKind.VALUES, 'Progress evidence'),
                    CVOutputPort('mask', CVDataKind.MASK, 'Positive samples'))

    @property
    def display_name(self):
        return QCoreApplication.translate('CVOperationNames', 'Circular GUI progress')

    def get_params_schema(self, panel):
        return (
            ParamDef('center_x', QCoreApplication.translate('CircularProgressCVMethod', 'Center X (-1: image center)'), 'float', -1., -1., 100000., .5),
            ParamDef('center_y', QCoreApplication.translate('CircularProgressCVMethod', 'Center Y (-1: image center)'), 'float', -1., -1., 100000., .5),
            ParamDef('radius', QCoreApplication.translate('CircularProgressCVMethod', 'Stroke radius'), 'float', 29., .5, 10000., .5),
            ParamDef('radial_half_width', QCoreApplication.translate('CircularProgressCVMethod', 'Background sampling distance'), 'float', 2.5, .5, 1000., .5),
            ParamDef('stroke_half_width', QCoreApplication.translate('CircularProgressCVMethod', 'Stroke sampling half-width'), 'float', .9, .5, 1000., .1),
            ParamDef('angle_start', QCoreApplication.translate('CircularProgressCVMethod', 'Sector start (90°: bottom)'), 'float', 90., 0., 360., 1.),
            ParamDef('angle_end', QCoreApplication.translate('CircularProgressCVMethod', 'Sector end (toward lower left)'), 'float', 93.5, 0., 360., .5),
            ParamDef('angle_samples', QCoreApplication.translate('CircularProgressCVMethod', 'Angular samples'), 'int', 3, 3, 65, 1),
            ParamDef('radial_samples', QCoreApplication.translate('CircularProgressCVMethod', 'Radial samples'), 'int', 5, 3, 65, 1),
            ParamDef('contrast_threshold', QCoreApplication.translate('CircularProgressCVMethod', 'White stroke contrast'), 'float', 25., 0., 255., 1.),
            ParamDef('green_threshold', QCoreApplication.translate('CircularProgressCVMethod', 'Green stroke excess'), 'float', 15., 0., 255., 1.),
            ParamDef('green_contrast_threshold', QCoreApplication.translate('CircularProgressCVMethod', 'Green stroke local contrast'), 'float', 5., .1, 510., .1),
        )

    def get_default_params(self, panel):
        return defaults_from_schema(self.get_params_schema(panel))

    def _measure(self, image, params):
        try:
            measured = circular_progress_probe(image, params)
        except (TypeError, ValueError) as exc:
            return CVResult.failure(str(exc), code='circular_progress_invalid_input',
                                    status=CVResultStatus.USER_CONFIG_ERROR, source=self.step_type)
        values = measured['values']
        return CVResult(mask=measured['mask'], values=CVValuePayload(values),
                        metrics={key: values[key] for key in (
                            'pale_contrast', 'green_excess', 'green_local_contrast',
                            'green_active_evidence', 'active_evidence')},
                        data={'circular_progress': {'absence_is_idle': False}},
                        replace_derived_payloads=True,
                        preview_qimg=numpy_mask_to_qimage(measured['mask']))

    def run(self, panel, roi_img, params, *, force_save=False):
        return self._measure(roi_img, params)

    def run_as_step(self, img, params, state, *, panel=None):
        return self._measure(img, params)
