"""Code handoff and training preference controls, without execution actions."""

from settings_modules.control_bindings import ControlBinding, ViewModelBinding, control


def bind_training(page):
    attrs = {
        "training.execution.default_executor": "executor_combo",
        "training.execution.local_lifecycle": "lifecycle_combo",
        "training.execution.ray.dashboard_url": "dashboard_edit",
        "training.execution.ray.auth_token_path": "auth_token_edit",
        "training.execution.ray.local_exchange_root": "local_exchange_edit",
        "training.execution.ray.cluster_exchange_root": "cluster_exchange_edit",
        "training.execution.ray.storage_path": "storage_edit",
        "training.execution.ray.num_workers": "workers_spin",
        "training.execution.ray.use_gpu": "gpu_checkbox",
    }
    return ControlBinding(
        page,
        {k: control(getattr(page, a)) for k, a in attrs.items()},
        after_sync=lambda _: page._sync_enabled(),
    )


def bind_code(page):
    fields = {
        "ide.selected_ide": "selected_ide",
        "ide.send_to_ide_enabled": "send_to_ide_enabled",
        "agent_handoff.default_projection_strategy": "default_projection_strategy",
        "code.mode": "code_mode",
    }
    for f in (
        "retention_settled_age_days",
        "retention_max_deliveries_per_workspace",
        "retention_max_workspace_mib",
        "retention_generation_age_days",
        "retention_max_generations_per_project",
        "retention_background_enabled",
    ):
        fields["agent_handoff." + f] = f
    for owner in ("pearai", "codex_vscode"):
        for f in ("executable_path", "workspace", "extra_args"):
            fields[owner + "." + f] = owner + "_" + f
    fields.update(
        {
            "codex_vscode.readiness_strategy": "codex_vscode_readiness_strategy",
            "codex_vscode.readiness_fixed_delay_ms": "codex_vscode_readiness_fixed_delay_ms",
            "codegen.project_dir": "codegen_project_dir",
            "codegen.output_dir": "codegen_output_dir",
        }
    )
    controls = {
        "selected_ide": "ide_combo",
        "send_to_ide_enabled": "send_to_ide_checkbox",
        "default_projection_strategy": "projection_strategy_combo",
        "code_mode": "code_mode_combo",
        "retention_settled_age_days": "retention_settled_days_control",
        "retention_max_deliveries_per_workspace": "retention_delivery_count_control",
        "retention_max_workspace_mib": "retention_workspace_mib_control",
        "retention_generation_age_days": "retention_generation_days_control",
        "retention_max_generations_per_project": "retention_generation_count_control",
        "retention_background_enabled": "retention_background_checkbox",
        "codex_vscode_readiness_fixed_delay_ms": "codex_vscode_fixed_delay_control",
        "codegen_project_dir": "codegen_project_edit",
        "codegen_output_dir": "codegen_output_edit",
    }
    for owner, prefix in (("pearai", "pearai"), ("codex_vscode", "codex_vscode")):
        for f, a in (
            ("executable_path", "exec_edit"),
            ("workspace", "workspace_edit"),
            ("extra_args", "args_edit"),
        ):
            controls[owner + "_" + f] = prefix + "_" + a

    def project(model):
        page._view_model = model
        page._sync_public_state_from_view_model()
        page._apply_view_model_to_widgets()

    return ViewModelBinding(
        page,
        fields,
        read_model=page._build_view_model_from_widgets,
        apply_model=project,
        controls=controls,
    )
