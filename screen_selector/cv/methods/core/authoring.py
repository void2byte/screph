"""Parameter seeding for new operation intents, independent of importing recipes."""
from copy import deepcopy
from collections.abc import Mapping

from .registry import get_method_by_step_type


def seed_new_operation_params(panel, step_type, *, cv_mode, explicit_params=None):
    """Use owner preferences only for absent fields in a newly created operation.

    Detached authoring has static defaults. Hydration, replay and parameter
    patches on an existing operation must not pass through this helper.
    """
    if explicit_params is not None and not isinstance(explicit_params, Mapping):
        raise ValueError("Operation parameters must be an object")
    explicit = deepcopy(dict(explicit_params or {}))
    method = get_method_by_step_type(step_type, cv_mode=cv_mode)
    if method is None:
        # Structural graph nodes have catalog-owned defaults, applied by their builder.
        return explicit
    if panel is None:
        defaults = method.get_default_params(None)
    else:
        defaults = method.get_authoring_defaults(panel, cv_mode=cv_mode, explicit_params=explicit)
    definition = method.get_step_definition()
    allowed = {param.name for param in definition.params} if definition is not None else set()
    return {**{key: deepcopy(value) for key, value in defaults.items() if key in allowed}, **explicit}
