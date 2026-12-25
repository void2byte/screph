"""Loaded settings owners: preflight drafts, then project committed values."""

from settings_modules.agent_settings import AgentSettingError
from settings_modules.control_bindings import (
    ViewModelBinding,
    prepare_bindings,
    sync_bindings,
)
from .agent_settings_bindings.agent_selector import (
    AGENT_FIELDS,
    AGENT_CONTROLS,
    SELECTION_FIELDS,
    SELECTION_CONTROLS,
    UI_FIELDS,
    UI_CONTROLS,
    FILE_FIELDS,
    FILE_CONTROLS,
    SEMANTIC_FIELDS,
    SEMANTIC_CONTROLS,
)
from .agent_settings_bindings.application import (
    GeneralBinding,
    ShortcutBinding,
    bind_tray,
    bind_logging,
    bind_runtime,
)
from .agent_settings_bindings.code_training import bind_code, bind_training
from .agent_settings_bindings.vision import (
    bind_cv,
    bind_graph,
    bind_sam,
    bind_omniparser,
    bind_yolo,
    bind_cv_routing,
)
from screen_selector.capture.settings.agent_bindings import bind_capture
from .agent_settings_bindings.llm import bind_llm, ProfileBinding
from .agent_settings_bindings.input import bind_input
from .agent_settings_bindings.voice import refresh_voice_bindings, writer_keys
from .agent_settings_bindings.native_code import bind_native_card
from .agent_settings_bindings.skills import SkillsBinding


class AgentPageBinding(ViewModelBinding):
    def validate_projection(self, patch):
        # Codex tells the depths of its models later than the page is open; the page adds a saved one to its list.
        super().validate_projection(
            {key: value for key, value in patch.items() if key != "ai_agent.agent.codex_reasoning_effort"})


def register_page(window, attr, page):
    bindings = getattr(window, "_agent_setting_bindings", None)
    if bindings is None:
        bindings = window._agent_setting_bindings = {}
    factories = {
        "settings_tab": GeneralBinding,
        "hotkeys_settings_tab": ShortcutBinding,
        "tray_app_tab": bind_tray,
        "logging_settings_tab": bind_logging,
        "runtime_dependencies_tab": bind_runtime,
        "training_execution_settings_tab": bind_training,
        "ide_interaction_tab": bind_code,
        "yolo_models_tab": bind_yolo,
        "llm_settings_tab": bind_llm,
        "input_emulation_tab": bind_input,
    }
    if attr in factories:
        binding = factories[attr](page)
        if binding is not None:
            bindings[attr] = binding
        if attr == "ide_interaction_tab":
            bindings[attr + ".native"] = bind_native_card(
                page.codex_cli_account, page.codex_cli_model
            )
        if attr == "llm_settings_tab":
            bindings[attr + ".native"] = bind_native_card(page.chatgpt_card)
            bindings[attr + ".profiles"] = ProfileBinding(page)
    elif attr == "agent_settings_tab":
        from ai_agent.settings_view_model import COMPETENCE_KEYS

        fields = {
            **AGENT_FIELDS,
            **{
                f"ai_agent.competencies.{k}.enabled": ("competencies", k)
                for k in COMPETENCE_KEYS
            },
        }
        fields.pop("ai_agent.competencies", None)
        fields.pop("ai_agent.llm.competence_roles", None)
        fields.update(
            {
                f"ai_agent.llm.competence_roles.{k}": ("llm_competence_roles", k)
                for k in page.llm_role_combos
            }
        )
        bindings[attr] = AgentPageBinding(page, fields, controls=AGENT_CONTROLS)
        bindings[attr + ".skills"] = SkillsBinding(page.skills_tab)
    elif attr == "selector_settings_widget":
        bindings[attr + ".selection"] = ViewModelBinding(
            page.selection_tab, SELECTION_FIELDS, controls=SELECTION_CONTROLS
        )
        bindings[attr + ".ui"] = ViewModelBinding(
            page.ui_tab, UI_FIELDS, controls=UI_CONTROLS
        )
        if hasattr(page, "files_tab"):
            bindings[attr + ".files"] = ViewModelBinding(
                page.files_tab, FILE_FIELDS, controls=FILE_CONTROLS
            )
        if hasattr(page, "semantic_tab"):
            bindings[attr + ".semantic"] = ViewModelBinding(
                page.semantic_tab, SEMANTIC_FIELDS, controls=SEMANTIC_CONTROLS
            )
    elif attr == "cv_settings_tab":
        bindings[attr] = bind_cv(page)
        bindings[attr + ".routing"] = bind_cv_routing(page)
        _register_cv_subpages(window, page)
        if not getattr(page, "_agent_subpage_registration_connected", False):
            page.settings_subpage_created.connect(lambda _attr: _register_cv_subpages(window, page))
            page._agent_subpage_registration_connected = True
    elif attr == "ros_settings_tab":
        from ros_integration.ui.settings_binding import bind_ros

        bindings[attr] = bind_ros(page)


def _register_cv_subpages(window, page):
    """Register each mounted owner once, retaining its loaded draft baseline."""
    bindings = window._agent_setting_bindings
    for suffix, factory, child in (
        ("graph", bind_graph, page.pipeline_settings_tab),
        ("sam", bind_sam, page.models_tab),
        ("omniparser", bind_omniparser, page.omniparser_tab),
    ):
        key = "cv_settings_tab." + suffix
        if child is not None and key not in bindings:
            bindings[key] = factory(child)
    capture = page.capture_settings_tab
    if capture is not None and "cv_settings_tab.capture.0" not in bindings:
        for i, binding in enumerate(bind_capture(capture.editor)):
            bindings["cv_settings_tab.capture." + str(i)] = binding


def control_target(window, key):
    for binding in getattr(window, "_agent_setting_bindings", {}).values():
        if key in binding.fields:
            target = binding.target(key)
            if target is not None:
                return target
    return None


# Finite fields still written by the forms below, with no safe projection yet.
# Namespace ownership alone does not make a loaded page a writer of every key.
WRITER_GAPS = {
    "cv_settings_tab": {"capture.scope.window_hint"},
    "agent_settings_tab": set(),
}


def _overlaps(left, right):
    return left == right or left.startswith(right + ".") or right.startswith(left + ".")


def prepare_commit(window, patch):
    registry = window.settings_manager._settings_registry
    voice = getattr(window, "voice_recognition_settings", None)
    selected = patch.get("voice_recognition.recognizer_type")
    if selected is not None and voice is not None:
        voice._ensure_settings_page(selected)
    refresh_voice_bindings(window, getattr(window, "_agent_setting_bindings", {}))
    bound = prepare_bindings(
        getattr(window, "_agent_setting_bindings", {}).values(),
        window.settings_manager,
        patch,
    )
    voice_gaps = writer_keys(window) - bound
    if any(_overlaps(key, gap) for key in patch for gap in voice_gaps):
        raise AgentSettingError("ui_binding_unavailable")
    for attr, gaps in WRITER_GAPS.items():
        if getattr(window, attr, None) is None:
            continue
        if attr == "cv_settings_tab" and window.cv_settings_tab.capture_settings_tab is None:
            continue
        for key in patch:
            if any(_overlaps(key, gap) and gap not in bound for gap in gaps):
                raise AgentSettingError("ui_binding_unavailable")
    # Every affected loaded control must be projected; backend-only siblings are
    # independent and remain accessible even when their owner's page is loaded.
    return {"bound_keys": sorted(bound)}


def sync_committed(window, patch):
    bindings = getattr(window, "_agent_setting_bindings", {})
    if not bindings:
        return
    sync_bindings(bindings.values(), window.settings_manager, patch)
