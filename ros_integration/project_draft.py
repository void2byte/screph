"""Explicit unsaved-project ROS intent, scoped to one Canvas incarnation."""
from dataclasses import dataclass
from weakref import WeakKeyDictionary

from .node_input import configured_input
from .project_input import _project_id, program_projection, write_project_input
from .settings_schema import RosConfig


@dataclass(frozen=True)
class _Draft:
    identity: tuple[int, str]
    config: RosConfig


_drafts = WeakKeyDictionary()


def project_owner_identity(owner):
    generation = getattr(owner, "_project_generation", None)
    project_id = getattr(getattr(owner, "data_manager", None), "current_project_id", None)
    if type(generation) is not int or generation < 0 or not isinstance(project_id, str) or not project_id:
        raise ValueError("ROS program draft requires an explicit current Canvas project owner")
    return generation, project_id


def stage_program_draft(owner, config):
    identity = project_owner_identity(owner)
    # Detached narrow copy: no bridge interpreter, global selection or launch data.
    frozen = RosConfig(node_input=configured_input(config), domain_id=config.domain_id, **program_projection(config))
    _drafts[owner] = _Draft(identity, frozen)


def consume_program_draft(owner, canonical_path):
    """After canonical Save, before output/archive. Failed writes retain intent."""
    draft = _drafts.get(owner)
    if draft is None:
        return False
    identity = project_owner_identity(owner)
    if identity != draft.identity:
        _drafts.pop(owner, None)
        return False
    if _project_id(canonical_path) != identity[1]:
        raise ValueError("ROS program draft belongs to another project")
    write_project_input(canonical_path, draft.config.node_input, expected_project_id=identity[1], domain_id=draft.config.domain_id,
                        **program_projection(draft.config))
    if _drafts.get(owner) is draft:
        _drafts.pop(owner, None)
    return True


def pending_program_config(owner):
    draft = _drafts.get(owner)
    if draft is None:
        return None
    if project_owner_identity(owner) != draft.identity:
        _drafts.pop(owner, None)
        return None
    # Return a detached snapshot, never the stored mutable input mapping.
    return RosConfig(node_input=configured_input(draft.config), domain_id=draft.config.domain_id,
                     **program_projection(draft.config))
