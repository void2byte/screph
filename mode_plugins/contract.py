"""Machine-readable public extension contract, safe to ship without app source."""
from copy import deepcopy
from screen_selector.selector.application.region_proposal_schema import REGION_INPUT_SCHEMA, REGIONS_SCHEMA
from .api import API_VERSION
from .surfaces import CV_BLOCK_SURFACES, WORKSPACE_SURFACES

SERVICE_METHODS = {
    "plugin.preferences": {
        "snapshot": "snapshot() -> {plugin_id,revision,values}",
        "replace": "replace(values: dict, *, expected_revision: int) -> {plugin_id,revision,values}",
    },
    "selector.authoring": {
        "capture": "capture() -> {snapshot_id,project_id,width,height,source,sha256,image,coordinates,markup_catalog,purposes,shapes,limit}",
        "is_current": "is_current(snapshot_id: str) -> bool",
        "preview_regions": "preview_regions(snapshot_id: str, regions: list[dict]) -> {token,count,regions,...}",
        "apply_regions": "apply_regions(token: str) -> {created_ids,count,image_id,undo_available,dataset_imported}",
        "discard": "discard(token: str) -> None",
    },
    "cv.authoring": {
        "catalog": "catalog() -> tuple[{step_type,title,parameters}]",
        "pipeline": "pipeline() -> dict",
        "preview_pipeline": "preview_pipeline(payload: dict) -> {token,pipeline,previous_pipeline,executed:false}",
        "apply_pipeline": "apply_pipeline(token: str) -> {pipeline,changed,activated:true,processing_mode:pipeline_linear,executed:false}",
        "publish_pipeline": "publish_pipeline(name: str, *, overwrite: bool=False) -> dict",
        "discard": "discard(token: str) -> None",
    },
    "cv.results": {
        "snapshot": "snapshot() -> {snapshot_id,project_id,project_generation,job_id,result_id,recipe_hash,context_digest,method_id,ui_mode,parameter_revision,source,input,roi_rect,input_shape,coordinates:base_roi_px,status,image_sha256,image,contours:[{index,polygon,bbox,largest_dimension_px}]}",
        "is_current": "is_current(snapshot_id: str) -> bool; stale/busy/inactive owner raises",
    },
    "project.target": {
        "location": "location() -> tuple[str,str]",
        "project_identity": "project_identity() -> str",
        "current": "current() -> dict",
        "describe": "describe() -> dict",
        "select": "select(selection: dict) -> dict",
        "prepare": "prepare() -> bool",
        "open_code": "open_code() -> bool",
        "open_package": "open_package(path: str) -> Any",
    },
}

REGION_SCHEMA = REGION_INPUT_SCHEMA

PIPELINE_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "Linear draft input for cv.authoring.preview_pipeline",
    "type": "object", "required": ["steps"], "additionalProperties": False,
    "properties": {
        "metadata": {"type": "object"},
        "steps": {"type": "array", "items": {
            "type": "object", "required": ["id", "type"], "additionalProperties": False,
            "properties": {"id": {"type": "string", "minLength": 1},
                           "type": {"type": "string", "minLength": 1},
                           "enabled": {"type": "boolean"}, "params": {"type": "object"}},
        }},
    },
}


def describe_api():
    """Detached description. Catalog presence is not availability of every owner."""
    return deepcopy({
        "api_version": API_VERSION, "contract_revision": 3,
        "entry_point_group": "screph.mode_plugins",
        "engine_domains": ["general", "gui_automation", "industrial", "uav", "ground_robotics"],
        "public_modules": ["mode_plugins.api", "mode_plugins.jobs", "mode_plugins.contract"],
        "widget_slots": ["cv.header", "cv.workspace"], "action_slots": ["shell.file"],
        "hidden_surfaces": sorted([*WORKSPACE_SURFACES, *CV_BLOCK_SURFACES]),
        "services": SERVICE_METHODS,
        "runtime_helpers": {
            "automation_runtime.match_template_image": {
                "signature": "match_template_image(image, template, *, threshold=0.92, top_k=20, nms_iou=0.25) -> {matches:[{rect,score}],best_score}",
                "coordinates": "rect=x,y,width,height relative to the supplied image",
                "pixels": "uint8 gray or BGR; fixed scale 1; no capture or input",
            },
            "automation_runtime.click_in_area": {
                "guard": "optional keyword-only before_dispatch: Callable[[], None]",
                "timing": "under input operation lock after preparation before movement, and immediately before every mouse_down",
                "failure": "guard exception cancels that dispatch with normal cleanup; no OS-atomic focus guarantee",
            },
        },
        "schemas": {"region": REGION_SCHEMA, "regions": REGIONS_SCHEMA, "pipeline_input": PIPELINE_SCHEMA},
        "coordinates": {"authoring": "source_image_px", "box": "x,y,width,height",
                        "image": "detached read-only uint8 BGR ndarray; not JSON"},
        "lifecycle": {"thread": "GUI", "token_scope": "same service instance",
                      "preview": "one-use; source/project/markup/context revision guarded",
                      "install": "passive", "shutdown": "idempotent; request Stop and retain until drain"},
        "limitations": [
            "Trusted Python; not a sandbox",
            "Restart required after package installation/removal",
            "External Python loading in frozen application is not qualified",
            "Arbitrary native widgets and undocumented shell surfaces are not exposed",
            "CV port edits and publishes linear drafts; execution uses the normal CV UI",
            "Project fields must be mutated through an owner port; plugin sidecars are separate documents",
        ],
    })
