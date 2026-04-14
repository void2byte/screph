from enum import Enum


class InteractionMode(Enum):
    CREATE = "create"
    CREATE_ELLIPSE = "create_ellipse"
    CREATE_POLYGON = "create_polygon"
    CREATE_LASSO = "create_lasso"
    SELECT = "select"
    MOVE = "move"
    RESIZE = "resize"
    HIERARCHY = "hierarchy"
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


class EdgeType(Enum):
    HIERARCHY = "hierarchy"
    GENERIC = "generic"
