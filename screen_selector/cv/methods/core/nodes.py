from __future__ import annotations

from .base import BaseCVMethod
from .types import (
    CVDataKind,
    CVInputPort,
    CVNodeFamily,
    CVOutputPort,
)


class TypedCVMethod(BaseCVMethod):
    node_family = CVNodeFamily.GENERAL
    input_ports = (
        CVInputPort("image", CVDataKind.IMAGE, "Image"),
    )
    output_ports = ()


class ImageToMaskMethod(TypedCVMethod):
    node_family = CVNodeFamily.IMAGE_TO_MASK
    input_ports = (
        CVInputPort("image", CVDataKind.IMAGE, "Image"),
    )
    output_ports = (
        CVOutputPort("mask", CVDataKind.MASK, "Mask"),
        CVOutputPort("contours", CVDataKind.CONTOURS, "Contours", optional=True),
        CVOutputPort("preview", CVDataKind.PREVIEW, "Preview", optional=True),
    )


class ImageToContoursMethod(TypedCVMethod):
    node_family = CVNodeFamily.IMAGE_TO_CONTOURS
    input_ports = (
        CVInputPort("image", CVDataKind.IMAGE, "Image"),
    )
    output_ports = (
        CVOutputPort("contours", CVDataKind.CONTOURS, "Contours"),
    )


class ImageToDetectionsMethod(TypedCVMethod):
    node_family = CVNodeFamily.IMAGE_TO_DETECTIONS
    input_ports = (
        CVInputPort("image", CVDataKind.IMAGE, "Image"),
    )
    output_ports = (
        CVOutputPort("detections", CVDataKind.DETECTIONS, "Detections"),
        CVOutputPort("mask", CVDataKind.MASK, "Mask", optional=True),
        CVOutputPort("contours", CVDataKind.CONTOURS, "Contours", optional=True),
        CVOutputPort("preview", CVDataKind.PREVIEW, "Preview", optional=True),
    )


class ImageToElementsMethod(TypedCVMethod):
    node_family = CVNodeFamily.IMAGE_TO_ELEMENTS
    input_ports = (
        CVInputPort("image", CVDataKind.IMAGE, "Image"),
    )
    output_ports = (
        CVOutputPort("elements", CVDataKind.ELEMENTS, "Elements"),
        CVOutputPort("mask", CVDataKind.MASK, "Mask", optional=True),
        CVOutputPort("contours", CVDataKind.CONTOURS, "Contours", optional=True),
        CVOutputPort("preview", CVDataKind.PREVIEW, "Preview", optional=True),
    )


class ImageToTextMethod(TypedCVMethod):
    node_family = CVNodeFamily.IMAGE_TO_TEXT
    output_ports = (
        CVOutputPort("text", CVDataKind.TEXT, "Text"),
        CVOutputPort("mask", CVDataKind.MASK, "Mask", optional=True),
        CVOutputPort("contours", CVDataKind.CONTOURS, "Contours", optional=True),
        CVOutputPort("preview", CVDataKind.PREVIEW, "Preview", optional=True),
    )


class ImageToImageStep(TypedCVMethod):
    node_family = CVNodeFamily.IMAGE_TO_IMAGE
    pipeline_only = True
    supports_ui = False
    input_ports = (
        CVInputPort("image", CVDataKind.IMAGE, "Image"),
    )
    output_ports = (
        CVOutputPort("image", CVDataKind.IMAGE, "Image"),
        CVOutputPort("preview", CVDataKind.PREVIEW, "Preview", optional=True),
    )


class PromptSegmentationMethod(ImageToMaskMethod):
    node_family = CVNodeFamily.PROMPT_SEGMENTATION
    supports_point_prompt = True
    input_ports = (
        CVInputPort("image", CVDataKind.IMAGE, "Image"),
        CVInputPort("point", CVDataKind.POINT_PROMPT, "Point prompt", optional=True),
    )


class BaseMaskTransformStep(TypedCVMethod):
    pipeline_only = True
    supports_ui = False
    input_ports = (
        CVInputPort("mask", CVDataKind.MASK, "Mask"),
    )


class MaskToMaskStep(BaseMaskTransformStep):
    node_family = CVNodeFamily.MASK_TO_MASK
    output_ports = (
        CVOutputPort("mask", CVDataKind.MASK, "Mask"),
        CVOutputPort("contours", CVDataKind.CONTOURS, "Contours", optional=True),
    )


class MaskToContoursStep(BaseMaskTransformStep):
    node_family = CVNodeFamily.MASK_TO_CONTOURS
    output_ports = (
        CVOutputPort("contours", CVDataKind.CONTOURS, "Contours"),
    )
