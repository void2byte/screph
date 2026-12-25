"""Composition root for core and mode-specific CV method packs."""

from __future__ import annotations

from ..app_mode import AppMode
from ..image_mode_policy import domain_method_modes, image_method_modes
from .core.registry import MethodRegistry, configure_method_registry


def register_general_methods(registry: MethodRegistry) -> None:
    from .depth.method import DepthCVMethod
    from .adaptive_threshold.method import AdaptiveThresholdCVMethod
    from .color.method import ColorCVMethod
    from .color_kmeans.method import ColorKMeansCVMethod
    from .connected_components.method import ConnectedComponentsCVMethod
    from .contours.method import ContoursCVMethod
    from .edges.method import EdgesCVMethod
    from .gui_features.method import (
        AlignToReferenceCVMethod,
        BeforeAfterDiffCVMethod,
        FeatureMatchCVMethod,
        LineRectLayoutCVMethod,
        PointRegionGrowCVMethod,
        ShapeAnalyzeCVMethod,
        TargetTrackKltCVMethod,
        TemplateMatchCVMethod,
        UiLayoutParserLocalCVMethod,
        VisualReIdCVMethod,
    )
    from .hough.method import HoughCirclesCVMethod, HoughLinesCVMethod
    from .mser.method import MSERCVMethod
    from .omniparser.method import OmniParserCVMethod
    from .sam_efficient.method import EfficientSAMCVMethod
    from .sam_fast.method import FastSAMCVMethod
    from .sam_mobile.method import MobileSAMCVMethod
    from .seg_grabcut.method import GrabCutCVMethod
    from .seg_superpixels.method import SuperpixelsCVMethod
    from .seg_watershed.method import WatershedCVMethod
    from .seg_yolo.method import YoloSegCVMethod
    from .text_ocr.method import TextOCRCVMethod
    from .text_anchor_region.method import TextAnchorRegionCVMethod
    from .layout_regions.method import LayoutRegionsCVMethod

    registry.register(DepthCVMethod(), modes=(
        AppMode.GENERAL, AppMode.INDUSTRIAL, AppMode.UAV, AppMode.GROUND_ROBOTICS,
    ))
    for method in (
        EdgesCVMethod(),
        ColorCVMethod(),
        ColorKMeansCVMethod(),
        GrabCutCVMethod(),
        WatershedCVMethod(),
        SuperpixelsCVMethod(),
        YoloSegCVMethod(),
        HoughLinesCVMethod(),
        HoughCirclesCVMethod(),
        MSERCVMethod(),
        ConnectedComponentsCVMethod(),
        TextOCRCVMethod(),
        TextAnchorRegionCVMethod(),
        LayoutRegionsCVMethod(),
        OmniParserCVMethod(),
        ContoursCVMethod(),
        AdaptiveThresholdCVMethod(),
        TemplateMatchCVMethod(),
        PointRegionGrowCVMethod(),
        ShapeAnalyzeCVMethod(),
        LineRectLayoutCVMethod(),
        FeatureMatchCVMethod(),
        BeforeAfterDiffCVMethod(),
        AlignToReferenceCVMethod(),
        TargetTrackKltCVMethod(),
        UiLayoutParserLocalCVMethod(),
        VisualReIdCVMethod(),
        MobileSAMCVMethod(),
        FastSAMCVMethod(),
        EfficientSAMCVMethod(),
    ):
        registry.register(
            method,
            modes=image_method_modes(method.name),
        )
    from .image_math import IMAGE_MATH_METHODS
    for method_class in IMAGE_MATH_METHODS:
        method = method_class()
        registry.register(method, modes=image_method_modes(method.name))


def register_shared_pipeline_methods(registry: MethodRegistry) -> None:
    from .detection_filter import DetectionFilterStep
    from .preprocess.calibration import CameraUndistortStep
    registry.register(CameraUndistortStep(), modes=(AppMode.GENERAL, AppMode.INDUSTRIAL, AppMode.UAV, AppMode.GROUND_ROBOTICS))
    from .lighting import LightingCVMethod
    from .custom import PythonCodeCVMethod, AIRequestCVMethod
    from .preprocess.method import (
        BrightnessContrastStep,
        ClaheStep,
        CropPadStep,
        DeskewStep,
        GammaCorrectionStep,
        GaussianBlurStep,
        GrayscaleStep,
        MedianBlurStep,
        ResizeStep,
        RotateStep,
    )
    from .utils_steps.method import (
        ApplyMaskToImageStep,
        ExtractContoursStep,
        InvertMaskStep,
        MorphStep,
    )

    modes = (
        AppMode.GENERAL,
        AppMode.GUI_AUTOMATION,
        AppMode.INDUSTRIAL,
        AppMode.UAV,
        AppMode.GROUND_ROBOTICS,
    )
    for method in (
        DetectionFilterStep(),
        LightingCVMethod(),
        PythonCodeCVMethod(),
        AIRequestCVMethod(),
        GrayscaleStep(),
        BrightnessContrastStep(),
        GammaCorrectionStep(),
        GaussianBlurStep(),
        MedianBlurStep(),
        ClaheStep(),
        ResizeStep(),
        CropPadStep(),
        RotateStep(),
        DeskewStep(),
        ApplyMaskToImageStep(),
        InvertMaskStep(),
        MorphStep(),
        ExtractContoursStep(),
    ):
        registry.register(method, modes=modes)


def register_industrial_methods(registry: MethodRegistry) -> None:
    from ..industrial.steps.calibrated_plane import CalibratedPlaneMeasureStep
    from ..industrial.steps import (
        AlignReferenceEccStep,
        CheckToleranceStep,
        ConnectedComponentsStep,
        EmitResultStep,
        ExportGcodeBasicStep,
        ExportVectorStep,
        FilterContoursStep,
        FindContoursStep,
        MeasureAngleStep,
        MeasureCircleStep,
        MeasureContourStep,
        MeasureDistanceStep,
        MeasureRotatedRectStep,
        MorphologyStep,
        NormalizeLightingStep,
        ReferenceDiffStep,
        RoiExtractStep,
        StopOnFailStep,
        TemplateMatchStep,
        ThresholdMaskStep,
    )

    for method in (
        CalibratedPlaneMeasureStep(),
        RoiExtractStep(),
        NormalizeLightingStep(),
        ThresholdMaskStep(),
        MorphologyStep(),
        ConnectedComponentsStep(),
        FindContoursStep(),
        FilterContoursStep(),
        TemplateMatchStep(),
        AlignReferenceEccStep(),
        ReferenceDiffStep(),
        MeasureDistanceStep(),
        MeasureContourStep(),
        MeasureRotatedRectStep(),
        MeasureCircleStep(),
        MeasureAngleStep(),
        CheckToleranceStep(),
        StopOnFailStep(),
        ExportVectorStep(),
        ExportGcodeBasicStep(),
        EmitResultStep(),
    ):
        registry.register(method, modes=domain_method_modes(AppMode.INDUSTRIAL, method.step_type))


def register_uav_methods(registry: MethodRegistry) -> None:
    from ..uav.steps import (
        UavComputeFrameSimilarityStep,
        UavDetectChangesStep,
        UavDetectObjectsStep,
        UavDetectOutlierFramesStep,
        UavEmitResultStep,
        UavExportCocoDatasetStep,
        UavExportCogRasterStep,
        UavExportCsvTablesStep,
        UavExportDotaObbStep,
        UavExportGeotiffRasterStep,
        UavExportGeojsonStep,
        UavExportKmlStep,
        UavExportMlAoiCatalogStep,
        UavExportMotchallengeTracksStep,
        UavExportQualityReportStep,
        UavExportRunManifestStep,
        UavExportStacLabelCatalogStep,
        UavExportStacStaticCatalogStep,
        UavExportTerminalReportStep,
        UavExportVisdroneDetStep,
        UavExportVisdroneMotStep,
        UavFilterBadFramesStep,
        UavGeoreferenceFrameStep,
        UavMapToMarkupStep,
        UavNormalizeImageStep,
        UavProjectToGroundStep,
        UavQualityCheckStep,
        UavRoiExtractStep,
        UavSampleVideoFramesStep,
        UavSegmentRegionsStep,
        UavSelectKeyframesStep,
        UavStabilizeFramesStep,
        UavTrackObjectsStep,
    )

    for method in (
        UavRoiExtractStep(),
        UavNormalizeImageStep(),
        UavSampleVideoFramesStep(),
        UavStabilizeFramesStep(),
        UavQualityCheckStep(),
        UavComputeFrameSimilarityStep(),
        UavDetectChangesStep(),
        UavDetectOutlierFramesStep(),
        UavFilterBadFramesStep(),
        UavSelectKeyframesStep(),
        UavSegmentRegionsStep(),
        UavDetectObjectsStep(),
        UavTrackObjectsStep(),
        UavMapToMarkupStep(),
        UavGeoreferenceFrameStep(),
        UavProjectToGroundStep(),
        UavExportGeojsonStep(),
        UavExportKmlStep(),
        UavExportGeotiffRasterStep(),
        UavExportCogRasterStep(),
        UavExportCsvTablesStep(),
        UavExportCocoDatasetStep(),
        UavExportMotchallengeTracksStep(),
        UavExportDotaObbStep(),
        UavExportVisdroneDetStep(),
        UavExportVisdroneMotStep(),
        UavExportQualityReportStep(),
        UavExportRunManifestStep(),
        UavExportStacLabelCatalogStep(),
        UavExportStacStaticCatalogStep(),
        UavExportMlAoiCatalogStep(),
        UavExportTerminalReportStep(),
        UavEmitResultStep(),
    ):
        registry.register(method, modes=domain_method_modes(AppMode.UAV, method.step_type))


def build_general_method_registry() -> MethodRegistry:
    registry = MethodRegistry()
    register_general_methods(registry)
    return registry


def build_default_method_registry() -> MethodRegistry:
    registry = MethodRegistry()
    register_general_methods(registry)
    from .gui_features.circular_progress import CircularProgressCVMethod
    registry.register(CircularProgressCVMethod(), modes=(AppMode.GUI_AUTOMATION,))
    register_shared_pipeline_methods(registry)
    register_industrial_methods(registry)
    register_uav_methods(registry)
    registry.set_default_pipeline_steps(
        ("canny", "extract_contours"),
        cv_mode=AppMode.GENERAL,
    )
    registry.set_default_pipeline_steps(
        ("canny", "extract_contours"),
        cv_mode=AppMode.GUI_AUTOMATION,
    )
    registry.set_default_pipeline_steps(
        ("threshold_mask", "find_contours"),
        cv_mode=AppMode.INDUSTRIAL,
    )
    return registry


def configure_default_method_registry() -> MethodRegistry:
    registry = build_default_method_registry()
    configure_method_registry(registry)
    return registry
