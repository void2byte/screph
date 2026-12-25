"""What a server announced beyond the original contract, and the context reduced to it.

A distributed program refuses a capability list with an unknown value, so formats
added later are announced only in the separate ``additional_schemas`` list. That
program ignores the list; this one ignores the names in it that it does not know.
"""

from dataclasses import replace
import json

from ui_common.context_picker.contracts import ContextEnvelope, ProjectedUIObservation
from ui_common.context_picker.runtime_identity import BASIC_SCHEMA
from .ui_selection import CAPTION_SCHEMA, without_caption

MAX_ANNOUNCED = 32


def additional_schemas(support: object) -> frozenset[str]:
    names = support.get("additional_schemas", []) if type(support) is dict else []
    if (type(names) is not list or len(names) > MAX_ANNOUNCED
            or any(type(name) is not str or not 1 <= len(name) <= 128 for name in names)):
        raise ValueError("Invalid additional context schemas")
    return frozenset(names)


def required_schemas(context: ContextEnvelope) -> frozenset[str]:
    """Names from the separate list that the server must know to accept this context."""
    needed = {json.loads(item.properties_json)["schema"] for item in context.observations
              if isinstance(item, ProjectedUIObservation)} & {CAPTION_SCHEMA}
    if context.runtime is not None and context.runtime.schema != BASIC_SCHEMA:
        needed.add(context.runtime.schema)
    return frozenset(needed)


def for_server(context: ContextEnvelope, support: object) -> ContextEnvelope:
    """The context without the facts that this server cannot accept yet."""
    missing = required_schemas(context) - additional_schemas(support)
    if not missing:
        return context
    runtime, observations = context.runtime, context.observations
    if runtime is not None and runtime.schema in missing:
        runtime = runtime.basic()
    if CAPTION_SCHEMA in missing:
        observations = tuple(without_caption(item) if isinstance(item, ProjectedUIObservation) else item
                             for item in observations)
    return replace(context, runtime=runtime, observations=observations)
