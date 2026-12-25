"""The document lesson verifies exact typed image publication, not QImage identity."""
from dataclasses import replace
import json
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtGui import QImage

from application_test_lab.applied_cv_demo.document_workflow import verify_full_lighting_material
from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.cv.methods.lighting.method import LightingCVMethod
from screen_selector.selector.application.presentation_processing_controller import _bgr_to_qimage
from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationFrame, CanvasPresentationKind,
)


def _publication():
    source = np.arange(8 * 12 * 3,dtype=np.uint8).reshape(8,12,3)
    params = {"contrast":1.15,"gamma":.9}
    result = LightingCVMethod().run(None,source,params)
    worker = CVFrame(image=result.image,base_image=source)
    lineage = SimpleNamespace(source_revision=2,context_revision=3)
    request = SimpleNamespace(image=source,params_json=json.dumps(params),
                              execution_recipe_hash="exact-recipe",
                              execution_recipe=lambda:SimpleNamespace(lineage=lineage))
    frame = CanvasPresentationFrame(
        presentation_id="working",kind=CanvasPresentationKind.PROCESSED_RASTER,
        source_revision=2,context_revision=3,content_revision=1,
        material_payload=_bgr_to_qimage(worker.working_image),material_kind="image",
        pixel_format="rgba8",geometry=(12,8),material_revision=1,
        execution_recipe_hash=request.execution_recipe_hash,applied_pipeline_revision=1,
    )
    return source,worker,request,frame


def test_full_lighting_accepts_exact_qimage_publication():
    source,worker,request,frame = _publication()
    assert isinstance(frame.material_payload,QImage)
    assert not np.array_equal(frame.material_payload,worker.image)  # Original regression.
    actual = verify_full_lighting_material(frame,worker,request,(12,8))
    assert actual.dtype == np.uint8 and actual.shape == source.shape
    assert np.array_equal(actual,worker.working_image)
    assert not np.array_equal(actual,source)


@pytest.mark.parametrize("mutation",["recipe","source_revision","crop","kind","pixels"])
def test_full_lighting_rejects_wrong_or_stale_publication(mutation):
    source,worker,request,frame = _publication()
    changes = {
        "recipe":{"execution_recipe_hash":"other-recipe"},
        "source_revision":{"source_revision":99},
        "crop":{"geometry":(6,8),"material_payload":_bgr_to_qimage(worker.image[:,:6])},
        "kind":{"material_kind":"mask"},
        "pixels":{"material_payload":_bgr_to_qimage(source)},
    }
    with pytest.raises(AssertionError):
        verify_full_lighting_material(replace(frame,**changes[mutation]),worker,request,(12,8))


def test_full_lighting_rejects_matching_but_unprocessed_source_pixels():
    source,worker,request,frame = _publication()
    worker.image = source
    frame = replace(frame,material_payload=_bgr_to_qimage(source))
    with pytest.raises(AssertionError,match="Пиксели"):
        verify_full_lighting_material(frame,worker,request,(12,8))
