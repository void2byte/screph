"""Apply plugin-owned restrictions consistently to catalogs, runs and export."""
from dataclasses import replace

from mode_plugins.catalog import PluginUnavailable, get_registry


def panel_context(panel) -> tuple[str, str]:
    from .settings_access import cv_method_catalog_mode_for_panel, cv_settings_manager_for_panel
    from screen_selector.program_submode import program_submode_from_settings
    context = getattr(panel, "execution_context", None)
    if getattr(context, "method_catalog_mode", ""):
        return context.method_catalog_mode, context.method_catalog_submode
    mode = cv_method_catalog_mode_for_panel(panel, context="CVExtensionPolicy")
    if mode is None:
        raise PluginUnavailable("processing_context_unavailable")
    return mode.value, program_submode_from_settings(cv_settings_manager_for_panel(panel), mode)


def panel_policy(panel):
    return get_registry().policy(*panel_context(panel))


def allows_step(panel, step_type):
    try:
        return panel_policy(panel).allows(step_type)
    except PluginUnavailable:
        return False


def step_admission(panel):
    """``allows_step`` for one catalog pass, with its policy resolved once.

    The program mode, the submode and the plugin policy cannot change inside
    a synchronous pass over the operations; reading them again for every
    operation only repeats the same settings lookups.
    """
    try:
        return panel_policy(panel).allows
    except PluginUnavailable:
        return lambda _step_type: False


def filter_graph_catalog(panel, catalog):
    try:
        policy = panel_policy(panel)
    except PluginUnavailable:
        return {}
    return {key: value for key, value in catalog.items()
            if policy.allows(key) or (value.structural and
                (policy.allow_temporal_structure or value.category != "temporal"))}


def require_step_types(panel, step_types):
    policy = panel_policy(panel)
    rejected = sorted({step for step in step_types if not policy.allows(step)})
    if rejected:
        from PySide6.QtCore import QCoreApplication
        raise ValueError(QCoreApplication.translate(
            "CVExtensionPolicy", "Выбранное расширение не поддерживает операции: {operations}. "
            "Схема сохранена. Выберите другой режим или измените схему."
        ).format(operations=", ".join(rejected)))


def admit_recipe(panel, recipe):
    from .methods.core.registry import get_method, get_method_by_step_type
    step_types = []
    for node in recipe.nodes:
        for step in node.steps:
            method = (get_method(step.method_key, cv_mode=recipe.cv_mode)
                      or get_method_by_step_type(step.method_key, cv_mode=recipe.cv_mode))
            step_types.append(method.step_type if method is not None else step.method_key)
    require_step_types(panel, step_types)
    mode, context = panel_context(panel)
    return replace(recipe, execution_settings={**dict(recipe.execution_settings),
                   "processing_extension": {"mode": mode, "context": context, "api_version": 1}})


def admit_export(panel, subject):
    from .code_export.compiler import compile_subject
    plan = compile_subject(subject)
    require_step_types(panel, (operation["step_type"] for operation in plan.payload["operations"]
                              if operation["role"] == "method"))
