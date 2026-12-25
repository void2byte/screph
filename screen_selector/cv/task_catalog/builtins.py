"""Built-in local-first CV tasks backed by existing linear pipeline steps."""

from __future__ import annotations

from screen_selector.cv.image_mode_policy import task_output_modes

from screen_selector.cv.pipeline.builtin_specs import (
    CANNY_CONTOURS_PIPELINE_ID,
    GRABCUT_CONTOURS_PIPELINE_ID,
    HSV_MASK_CONTOURS_PIPELINE_ID,
    OMNIPARSER_ELEMENTS_PIPELINE_ID,
    SHAPE_LAYOUT_PIPELINE_ID,
    TEXT_OCR_PIPELINE_ID,
    THRESHOLD_COMPONENTS_PIPELINE_ID,
    build_builtin_pipeline_spec,
    builtin_pipeline_native_ref,
)

from .contracts import (
    DataEgress,
    RecipeDefinition,
    RecipeKind,
    RecipeStep,
    RecipeSupport,
    SourceKind,
    TaskDefinition,
    TaskInputSlot,
    TaskMaturity,
)
from .method_graph_adapter import builtin_method_graph_native_ref
from .registry import TaskCatalogRegistry
from .builtin_parameters import COLOR_PARAMETERS, COMPONENT_PARAMETERS, OCR_PARAMETERS


CV_RUNTIME = "runtime.dependency.cv.runtime"
OCR_RUNTIME = "runtime.dependency.ocr.runtime"
ML_RUNTIME = "runtime.dependency.ml.runtime"
OMNIPARSER_ASSETS = "cv.asset.omniparser"


def build_builtin_task_catalog() -> TaskCatalogRegistry:
    recipes = _builtin_recipes()
    tasks = _builtin_tasks()
    return TaskCatalogRegistry(tasks=tasks, recipes=recipes)


def _builtin_tasks() -> tuple[TaskDefinition, ...]:
    return (
        _task(
            "cv.extract_text",
            "Extract text",
            "Extract text regions and recognized content from an image or ROI.",
            "text",
            "cv.output.text_regions",
            "cv.recipe.extract_text.ocr",
            required=(OCR_RUNTIME,),
            alternatives=(
                "cv.recipe.extract_text.ocr_cleanup_graph",
            ),
            tags=("ocr", "text"),
        ),
        _task(
            "cv.segment_by_color",
            "Find regions by color",
            "Build a mask and contours for regions inside an HSV color range.",
            "segmentation",
            "cv.output.mask_contours",
            "cv.recipe.segment_by_color.hsv",
            tags=("hsv", "mask", "contours"),
        ),
        _task(
            "cv.detect_edges_contours",
            "Detect edges and contours",
            "Detect Canny edges and convert them into inspectable contours.",
            "structure",
            "cv.output.contours",
            "cv.recipe.detect_edges_contours.canny",
            tags=("edges", "canny", "contours"),
        ),
        _task(
            "cv.find_components",
            "Find connected components",
            "Separate foreground regions and enumerate connected components.",
            "structure",
            "cv.output.components",
            "cv.recipe.find_components.threshold",
            tags=("components", "threshold"),
        ),
        _task(
            "cv.segment_foreground",
            "Segment foreground",
            "Separate foreground from background and produce clean contours.",
            "segmentation",
            "cv.output.mask_contours",
            "cv.recipe.segment_foreground.grabcut",
            tags=("grabcut", "foreground", "mask"),
        ),
        _task(
            "cv.analyze_shapes_layout",
            "Analyze shapes and layout",
            "Detect contours and derive simple shape and layout information.",
            "structure",
            "cv.output.shape_layout",
            "cv.recipe.analyze_shapes_layout.classical",
            tags=("shape", "layout", "contours"),
        ),
        _task(
            "cv.map_ui_elements",
            "Map UI elements",
            "Detect and describe interface elements for review in Selector.",
            "ui",
            "cv.output.ui_elements",
            "cv.recipe.map_ui_elements.omniparser",
            required=(ML_RUNTIME, OMNIPARSER_ASSETS),
            maturity=TaskMaturity.EXPERIMENTAL,
            tags=("ui", "omniparser", "elements"),
        ),
    )


def _builtin_recipes() -> tuple[RecipeDefinition, ...]:
    return (
        _linear_recipe(
            "cv.recipe.extract_text.ocr",
            "OCR text regions",
            "cv.output.text_regions",
            TEXT_OCR_PIPELINE_ID,
            required=(OCR_RUNTIME,),
        ),
        _method_graph_recipe(
            "cv.recipe.extract_text.ocr_cleanup_graph",
            "OCR with cleanup graph",
            "cv.output.text_regions",
            "preprocess_ocr_cleanup",
            required=(OCR_RUNTIME,),
            parameters=OCR_PARAMETERS,
        ),
        _linear_recipe(
            "cv.recipe.segment_by_color.hsv",
            "HSV mask and contours",
            "cv.output.mask_contours",
            HSV_MASK_CONTOURS_PIPELINE_ID,
            parameters=COLOR_PARAMETERS,
        ),
        _linear_recipe(
            "cv.recipe.detect_edges_contours.canny",
            "Canny edges and contours",
            "cv.output.contours",
            CANNY_CONTOURS_PIPELINE_ID,
        ),
        _linear_recipe(
            "cv.recipe.find_components.threshold",
            "Threshold and connected components",
            "cv.output.components",
            THRESHOLD_COMPONENTS_PIPELINE_ID,
            parameters=COMPONENT_PARAMETERS,
        ),
        _linear_recipe(
            "cv.recipe.segment_foreground.grabcut",
            "GrabCut foreground and contours",
            "cv.output.mask_contours",
            GRABCUT_CONTOURS_PIPELINE_ID,
        ),
        _linear_recipe(
            "cv.recipe.analyze_shapes_layout.classical",
            "Classical shape and layout analysis",
            "cv.output.shape_layout",
            SHAPE_LAYOUT_PIPELINE_ID,
        ),
        _linear_recipe(
            "cv.recipe.map_ui_elements.omniparser",
            "OmniParser UI map",
            "cv.output.ui_elements",
            OMNIPARSER_ELEMENTS_PIPELINE_ID,
            required=(ML_RUNTIME, OMNIPARSER_ASSETS),
            support=RecipeSupport.EXPERIMENTAL,
        ),
    )


def _task(
    task_id: str,
    title: str,
    summary: str,
    category: str,
    output_contract_id: str,
    recipe_id: str,
    *,
    required: tuple[str, ...] = (CV_RUNTIME,),
    maturity: TaskMaturity = TaskMaturity.PREVIEW,
    alternatives: tuple[str, ...] = (),
    tags: tuple[str, ...] = (),
) -> TaskDefinition:
    effective_required = tuple(dict.fromkeys((CV_RUNTIME, *required)))
    return TaskDefinition(
        task_id=task_id,
        task_version="0.2.0",
        title=title,
        summary=summary,
        category=category,
        cv_modes=task_output_modes(output_contract_id),
        input_slots=(
            TaskInputSlot(
                slot_id="source",
                source_kind=SourceKind.IMAGE,
            ),
        ),
        output_contract_id=output_contract_id,
        recipe_ids=(recipe_id, *alternatives),
        default_recipe_id=recipe_id,
        maturity=maturity,
        required_capability_ids=effective_required,
        data_egress_ceiling=DataEgress.LOCAL_ONLY,
        tags=tags,
    )


def _linear_recipe(
    recipe_id: str,
    title: str,
    output_contract_id: str,
    native_pipeline_id: str,
    *,
    required: tuple[str, ...] = (CV_RUNTIME,),
    support: RecipeSupport = RecipeSupport.PREVIEW,
    parameters=(),
) -> RecipeDefinition:
    effective_required = tuple(dict.fromkeys((CV_RUNTIME, *required)))
    native_spec = build_builtin_pipeline_spec(native_pipeline_id)
    return RecipeDefinition(
        recipe_id=recipe_id,
        recipe_version="0.3.0" if parameters else "0.2.0",
        parameters=parameters,
        title=title,
        kind=RecipeKind.LINEAR_PIPELINE,
        support_state=support,
        cv_modes=task_output_modes(output_contract_id),
        source_kinds=(SourceKind.IMAGE, SourceKind.ROI),
        output_contract_id=output_contract_id,
        steps=tuple(
            RecipeStep(
                step_id=step.id,
                step_type=step.type,
                params=dict(step.params),
                enabled=step.enabled,
            )
            for step in native_spec.steps
        ),
        native_ref=builtin_pipeline_native_ref(native_pipeline_id),
        required_capability_ids=effective_required,
        data_egress=DataEgress.LOCAL_ONLY,
    )


def _method_graph_recipe(
    recipe_id: str,
    title: str,
    output_contract_id: str,
    snippet_id: str,
    *,
    required: tuple[str, ...] = (CV_RUNTIME,),
    support: RecipeSupport = RecipeSupport.PREVIEW,
    parameters=(),
) -> RecipeDefinition:
    effective_required = tuple(dict.fromkeys((CV_RUNTIME, *required)))
    return RecipeDefinition(
        recipe_id=recipe_id,
        recipe_version="0.3.0" if parameters else "0.2.0",
        parameters=parameters,
        title=title,
        kind=RecipeKind.METHOD_GRAPH,
        support_state=support,
        cv_modes=task_output_modes(output_contract_id),
        source_kinds=(SourceKind.IMAGE, SourceKind.ROI),
        output_contract_id=output_contract_id,
        native_ref=builtin_method_graph_native_ref(snippet_id),
        required_capability_ids=effective_required,
        data_egress=DataEgress.LOCAL_ONLY,
    )
