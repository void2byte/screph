"""Vision preference projections use local controls and typed Capture editors."""

from settings_modules.control_bindings import ControlBinding, ViewModelBinding, control


def bind_cv(page):
    attrs = {
        "cv.panel.auto_recalculate_result": "cv_auto_recalculate_chk",
        "cv.panel.save_params_history": "cv_save_history_chk",
        "cv.results.save_data": "cv_save_results_data_chk",
        "cv.panel.confirm_factory_reset": "cv_confirm_reset_chk",
        "cv.panel.preview_max_size": "cv_preview_size_spin",
        "cv.overlay.default_alpha": "cv_default_alpha_spin",
        "cv.panel.show_metrics": "cv_show_metrics_chk",
        "cv.panel.show_llm_debug_panel": "cv_show_llm_debug_chk",
        "cv.ocr.tesseract_path": "ocr_tesseract_path_edit",
        "cv.ocr.language": "ocr_lang_edit",
        "cv.ocr.save_images": "cv_save_ocr_images_chk",
        "cv.ocr.neural.threads": "ocr_neural_threads_spin",
        "cv.ocr.neural.device": "ocr_neural_device_combo",
        "cv.ocr.remote.enabled": "ocr_remote_enabled_chk",
        "cv.ocr.remote.host": "ocr_remote_host_edit",
        "cv.ocr.remote.port": "ocr_remote_port_spin",
        "cv.ocr.remote.fallback": "ocr_remote_fallback_combo",
        "cv.ocr.server.bind_address": "ocr_server_bind_edit",
        "cv.ocr.server.port": "ocr_server_port_spin",
        "cv.ocr.server.allowed_clients": "ocr_server_clients_edit",
        "cv.ocr.server.projects": "ocr_server_projects_edit",
        "cv.ocr.server.autostart": "ocr_server_autostart_chk",
        "cv.panel.geometry_commit_policy": "cv_geometry_policy_combo",
        "cv.panel.stale_result_policy": "cv_stale_policy_combo",
        "cv.autotune.mode": "cv_tuning_mode_combo",
        "cv.autotune.llm.timeout": "cv_autotune_timeout_spin",
        "cv.autotune.llm.delegate_algorithm_selection": "cv_delegate_algo_chk",
        "cv.autotune.llm.include_full_image_context": "cv_include_full_context_chk",
        "capture.frame_bound.geometry_change_policy": "frame_bound_geometry_policy_combo",
    }
    controls = {k: control(getattr(page, a)) for k, a in attrs.items()}
    for name, editor in page.ocr_server.reuse_controls.items():
        controls[f"cv.ocr.server.{name}"] = control(editor)
    controls["cv.autotune.llm.enabled"] = (
        lambda: page.cv_tuning_mode_combo.currentData() != "heuristic",
        lambda _: None,
        page.cv_tuning_mode_combo,
        lambda _: None,
    )
    for index, channel in enumerate(("r", "g", "b")):

        def project_color(value, i=index):
            values = list(page._cv_default_overlay_color)
            values[i] = value
            page._cv_default_overlay_color = tuple(values)
            page._update_color_button()

        controls["cv.overlay.default_color." + channel] = (
            lambda i=index: page._cv_default_overlay_color[i],
            project_color,
            page.cv_default_color_btn,
        )
    for f, a in {
        "system": "system_prompt_edit",
        "algorithm_selector": "algo_selector_prompt_edit",
        "combined": "combined_prompt_edit",
        "algorithm_contexts": "algo_contexts_edit",
    }.items():
        controls["cv.prompts." + f] = control(getattr(page, a))
    return ControlBinding(page, controls, after_sync=lambda _: page.ocr_server.update_crop_availability())


def bind_graph(page):
    attrs = {
        "workspace_width": "workspace_width_spin",
        "workspace_height": "workspace_height_spin",
        "snap_to_grid": "snap_to_grid_chk",
        "grid_size": "grid_size_spin",
        "show_minimap": "show_minimap_chk",
        "minimap_width": "minimap_width_spin",
        "minimap_height": "minimap_height_spin",
        "show_edge_labels": "show_edge_labels_chk",
        "show_runtime_badges": "show_runtime_badges_chk",
        "show_validation_badges": "show_validation_badges_chk",
        "auto_layout_h_spacing": "auto_layout_h_spacing_spin",
        "auto_layout_v_spacing": "auto_layout_v_spacing_spin",
        "protect_required_nodes": "protect_required_nodes_chk",
    }
    return ControlBinding(
        page,
        {
            "cv_panel.method_flow." + k: control(getattr(page, a))
            for k, a in attrs.items()
        },
        after_sync=lambda _: page._sync_enabled_state(),
    )


def bind_sam(page):
    controls = {
        k: control(getattr(page, a))
        for k, a in {
            "sam.models_dir": "sam_models_dir_edit",
            "sam.default_backend": "sam_default_backend_combo",
            "sam.autoload": "sam_autoload_chk",
        }.items()
    }
    for name, meta in page._sam_models.items():
        controls[meta["setting_key"]] = control(
            page.sam_models_widgets[name]["path_edit"]
        )
    return ControlBinding(page, controls)


def bind_omniparser(page):
    return ControlBinding(
        page,
        {
            "omniparser.models_dir": control(page.models_dir_edit),
            "omniparser.gpu_enabled": control(page.gpu_checkbox),
        },
    )


def bind_yolo(page):
    attrs = {
        "use_gpu": "gpu_checkbox",
        "models_dir": "models_dir_edit",
        "autoload": "autoload_checkbox",
        "active_segment_model": "active_segment_combo",
        "active_detect_model": "active_detect_combo",
        "active_pose_model": "active_pose_combo",
    }

    def read():
        return page._view_model.from_widget_values(
            **{f: control(getattr(page, a))[0]() for f, a in attrs.items()}
        )

    def project(model):
        directory_changed = model.models_dir != page._view_model.models_dir
        page._view_model = model
        page._apply_view_model_to_widgets(repopulate_models=directory_changed)

    return ViewModelBinding(
        page,
        {"yolo." + f: f for f in attrs},
        read_model=read,
        apply_model=project,
        controls=attrs,
    )


def bind_cv_routing(page):
    service = page._profile_service()

    def displayed_model_id():
        # The CV picker displays the effective ID even when the role follows
        # its profile. Compare drafts against the stored choice, not its label.
        shown = page._current_autotune_view_model()
        if (shown.profile_id, shown.model_id) == service.get_role_model_choice("cv"):
            return service.get_role_model_id("cv")
        return shown.model_id

    def project(_changed):
        choice = service.get_role_selection("cv")
        page._populate_cv_llm_profiles(choice.profile_id)
        page._populate_cv_llm_models(choice.profile_id, choice.model_id)
        page._update_cv_llm_model_status_label()

    # Both controls can display saved choices absent from the local catalog.
    # Project the committed pair once, without reapplying unrelated CV fields.
    return ControlBinding(page, {
        "llm.roles.cv.profile_id": (
            lambda: str(page.cv_llm_provider_combo.currentData() or ""),
            lambda _: None, page.cv_llm_provider_combo, lambda _: None,
        ),
        "llm.roles.cv.model_id": (
            displayed_model_id, lambda _: None, page.cv_llm_model_combo, lambda _: None,
        ),
    }, after_sync=project)
