from enum import Enum


class InteractionMode(Enum):
    CREATE = "create"
    CREATE_ELLIPSE = "create_ellipse"
    CREATE_POLYGON = "create_polygon"
    CREATE_LASSO = "create_lasso"
    CREATE_MAGNETIC_LASSO = "create_magnetic_lasso"
    CREATE_SELECTION_AREA = "create_selection_area"
    CREATE_SELECTION_AREA_ELLIPSE = "create_selection_area_ellipse"
    CREATE_SELECTION_AREA_POLYGON = "create_selection_area_polygon"
    CREATE_SELECTION_AREA_LASSO = "create_selection_area_lasso"
    CREATE_SELECTION_AREA_MAGNETIC_LASSO = (
        "create_selection_area_magnetic_lasso"
    )
    CREATE_DATASET_AREA = "create_dataset_area"
    CREATE_DATASET_AREA_ELLIPSE = "create_dataset_area_ellipse"
    CREATE_DATASET_AREA_POLYGON = "create_dataset_area_polygon"
    CREATE_DATASET_AREA_LASSO = "create_dataset_area_lasso"
    CREATE_DATASET_AREA_MAGNETIC_LASSO = "create_dataset_area_magnetic_lasso"
    CREATE_ROI_DATASET_AREA = "create_roi_dataset_area"
    CREATE_ROI_DATASET_AREA_ELLIPSE = "create_roi_dataset_area_ellipse"
    CREATE_ROI_DATASET_AREA_POLYGON = "create_roi_dataset_area_polygon"
    CREATE_ROI_DATASET_AREA_LASSO = "create_roi_dataset_area_lasso"
    CREATE_ROI_DATASET_AREA_MAGNETIC_LASSO = (
        "create_roi_dataset_area_magnetic_lasso"
    )
    PICK_PIXEL = "pick_pixel"
    CREATE_FEATURE_REGION = "create_feature_region"
    CREATE_FEATURE_ELLIPSE = "create_feature_ellipse"
    CAPTURE_PATTERN = "capture_pattern"
    SET_FEATURE_TARGET = "set_feature_target"
    CREATE_REGION_GRID = "create_region_grid"
    CREATE_FEATURE_POLYGON = "create_feature_polygon"
    CREATE_FEATURE_LASSO = "create_feature_lasso"
    CREATE_FEATURE_MAGNETIC_LASSO = "create_feature_magnetic_lasso"
    SELECT = "select"
    UNIVERSAL = "universal"
    MOVE = "move"
    RESIZE = "resize"
    RELATION = "relation"
    NAVIGATE = "navigate"


class ResizeHandleType(Enum):
    TOP_LEFT = "top_left"
    TOP_MIDDLE = "top_middle"
    TOP_RIGHT = "top_right"
    MIDDLE_LEFT = "middle_left"
    MIDDLE_RIGHT = "middle_right"
    BOTTOM_LEFT = "bottom_left"
    BOTTOM_MIDDLE = "bottom_middle"
    BOTTOM_RIGHT = "bottom_right"
