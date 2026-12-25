"""Bounded, lossless user objectives for the existing Handoff v2 contract."""

from ide_interaction.agent_handoff_v2.adapters.delivery_resources import DeliveryResource

INLINE_OBJECTIVE_BYTES = 12000
FULL_TASK_ROLE = "agent_task_full_text"


def checked_objective(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("invalid_objective")
    # Match DeliveryResource.from_bytes' existing immutable-resource byte cap,
    # independently of a model context window or an invented character budget.
    if len(value.encode("utf-8")) > 16 * 1024 * 1024:
        raise ValueError("objective_exceeds_delivery_resource_limit")
    return value


def objective_delivery(value):
    """Keep the complete input inline or in one mandatory immutable resource.

    Handoff v2 bounds its inline objective to 16 KiB of UTF-8. The full task is
    never shortened to meet that bound; long tasks use its normal resource path.
    """
    objective = checked_objective(value)
    raw = objective.encode("utf-8")
    if len(raw) <= INLINE_OBJECTIVE_BYTES and objective == objective.strip():
        return objective, ()
    resource = DeliveryResource.from_bytes(data=raw, semantic_role=FULL_TASK_ROLE,
        media_type="text/plain", entity_kind="agent_task", entity_id="full_objective",
        original_name="FULL_TASK.txt", availability="startup", necessity="required")
    inline = (
        "Read the mandatory startup resource with semantic_role=" + FULL_TASK_ROLE
        + ", resource_id=" + resource.resource_id + ", sha256_bytes=" + resource.sha256_bytes
        + ", size_bytes=" + str(resource.size_bytes) + ". It contains the complete user task, "
        "including all final constraints, preserved verbatim. This inline objective is only a delivery "
        "instruction and does not replace or shorten that task. Read the whole resource before making changes."
    )
    return inline, (resource,)
