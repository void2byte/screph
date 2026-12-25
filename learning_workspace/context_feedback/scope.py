"""Read the already bound Learning scope without opening stores or artifacts."""

from feedback.authoring_policy import identity


def bound_scope(window, panel):
    workspace = getattr(window, "learning_workspace", None)
    controller = getattr(window, "canvas_controller", None)
    if workspace is None or getattr(workspace, "_canvas_controller", None) is not controller:
        raise ValueError("The Learning project binding is unavailable")
    try:
        expected = workspace._project_scope_identity()
    except (AttributeError, RuntimeError, TypeError, ValueError) as error:
        raise ValueError("The Learning project scope is unavailable") from error
    scope = getattr(workspace, "_scope_identity", None)
    artifacts = getattr(workspace, "_artifacts", None)
    store = getattr(workspace, "_store", None)
    if (not scope or scope != expected or artifacts is None
            or getattr(panel, "_artifacts", None) is not artifacts
            or getattr(panel, "_store", None) is not store):
        raise ValueError("The Learning project scope has changed")
    registry = getattr(window, "undo_context_registry", None)
    generation = getattr(registry, "project_generation", getattr(controller, "_project_generation", None))
    if type(generation) is not int or generation < 0:
        raise ValueError("The Selector project generation is unavailable")
    project = identity(controller.data_manager.current_project_id)
    # Scope names and object identities are local freshness guards, never wire metadata.
    return project, (id(workspace), scope, id(artifacts), id(store), generation)
