"""Serialization: contracts."""

from __future__ import annotations

import logging

from screen_selector.selector.domain.image_coordinates import COORDINATE_SPACE_ALIASES

_FEATURE_COORDINATE_SPACE_ALIASES = COORDINATE_SPACE_ALIASES


logger = logging.getLogger("screen_selector.selector.persistence.serializers")


PROJECT_JSON_ROLE_CANONICAL = "canonical_project"


PROJECT_JSON_ROLE_FOR_AI_AGENT = "for_ai_agent"


PROJECT_JSON_ROLE_TREE_MODULE = "tree_module"


PROJECT_SCHEMA_VERSION = "0.3.0"


PROJECT_SCHEMA_URI = "https://screph.local/schemas/screph-project-0.3.0.schema.json"


PROJECT_FOR_AI_AGENT_SCHEMA_VERSION = "0.1.0"


PROJECT_FOR_AI_AGENT_SCHEMA_URI = (
    "https://screph.local/schemas/screph-for-ai-agent-0.1.0.schema.json"
)


PROJECT_TREE_MODULE_SCHEMA_VERSION = "0.1.0"


PROJECT_TREE_MODULE_SCHEMA_URI = (
    "https://screph.local/schemas/screph-tree-module-0.1.0.schema.json"
)


FEATURE_SCHEMA_VERSION = "0.2.0"


_FEATURE_ASSET_SLOTS = (
    ("crop", "source_crop", "asset_ref", "asset_path"),
    ("mask", "mask", "mask_ref", "mask_path"),
    ("preview", "preview", "preview_ref", "preview_path"),
)
