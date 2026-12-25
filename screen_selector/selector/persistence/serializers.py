"""Public serializers API.

Implementation is divided by responsibility in :mod:`.serialization`.
"""

from .serialization.contracts import (
    FEATURE_SCHEMA_VERSION,
    PROJECT_FOR_AI_AGENT_SCHEMA_URI,
    PROJECT_FOR_AI_AGENT_SCHEMA_VERSION,
    PROJECT_JSON_ROLE_CANONICAL,
    PROJECT_JSON_ROLE_FOR_AI_AGENT,
    PROJECT_JSON_ROLE_TREE_MODULE,
    PROJECT_SCHEMA_URI,
    PROJECT_SCHEMA_VERSION,
    PROJECT_TREE_MODULE_SCHEMA_URI,
    PROJECT_TREE_MODULE_SCHEMA_VERSION,
)
from .serialization.elements import (
    image_annotation_entry_from_dict,
    image_annotation_entry_to_dict,
    screen_element_data,
    screen_element_from_dict,
    screen_element_to_dict,
)
from .serialization.feature_assets import (
    feature_assets_from_feature_data,
    normalize_pattern_contract,
    strip_feature_legacy_asset_fields,
)
from .serialization.feature_matches import (
    feature_match_from_dict,
    feature_match_to_dict,
)
from .serialization.feature_projection import project_image_primitive_feature_dict
from .serialization.features import (
    feature_asset_envelope_for_slot,
    feature_assets_from_feature,
    image_primitive_feature_from_dict,
    image_primitive_feature_to_dict,
)
from .serialization.geometry import (
    feature_geometry_from_dict,
    feature_geometry_to_dict,
    feature_point_from_dict,
    feature_point_to_dict,
)
from .serialization.relations_and_groups import (
    edge_data,
    edge_from_dict,
    edge_to_dict,
    markup_group_from_dict,
    markup_group_member_from_dict,
    markup_group_member_to_dict,
    markup_group_to_dict,
)

__all__ = [
    "FEATURE_SCHEMA_VERSION",
    "PROJECT_FOR_AI_AGENT_SCHEMA_URI",
    "PROJECT_FOR_AI_AGENT_SCHEMA_VERSION",
    "PROJECT_JSON_ROLE_CANONICAL",
    "PROJECT_JSON_ROLE_FOR_AI_AGENT",
    "PROJECT_JSON_ROLE_TREE_MODULE",
    "PROJECT_SCHEMA_URI",
    "PROJECT_SCHEMA_VERSION",
    "PROJECT_TREE_MODULE_SCHEMA_URI",
    "PROJECT_TREE_MODULE_SCHEMA_VERSION",
    "edge_data",
    "edge_from_dict",
    "edge_to_dict",
    "feature_asset_envelope_for_slot",
    "feature_assets_from_feature",
    "feature_assets_from_feature_data",
    "feature_geometry_from_dict",
    "feature_geometry_to_dict",
    "feature_match_from_dict",
    "feature_match_to_dict",
    "feature_point_from_dict",
    "feature_point_to_dict",
    "image_annotation_entry_from_dict",
    "image_annotation_entry_to_dict",
    "image_primitive_feature_from_dict",
    "image_primitive_feature_to_dict",
    "markup_group_from_dict",
    "markup_group_member_from_dict",
    "markup_group_member_to_dict",
    "markup_group_to_dict",
    "normalize_pattern_contract",
    "project_image_primitive_feature_dict",
    "screen_element_data",
    "screen_element_from_dict",
    "screen_element_to_dict",
    "strip_feature_legacy_asset_fields",
]
