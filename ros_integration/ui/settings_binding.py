"""Agent edits update the ROS draft; running bridge sessions retain their config."""

from settings_modules.control_bindings import ControlBinding, control


def bind_ros(page):
    panel = page.panel
    controls = {
        "ros_integration." + key: control(widget)
        for key, widget in (
            ("mode", panel.mode), ("python_executable", panel.python),
            ("domain_id", panel.domain), ("qos", panel.qos),
            ("output_qos", panel.output_qos),
            ("input_topic", panel.input_topic), ("image_topic", panel.image_topic),
            ("result_topic", panel.result_topic), ("project_path", panel.project_path),
            ("screph_executable", panel.screph_executable),
        )
    }
    controls["ros_integration.screph_arguments"] = (
        lambda: [line for line in panel.screph_arguments.toPlainText().splitlines() if line],
        lambda value: panel.screph_arguments.setPlainText("\n".join(value)),
        panel.screph_arguments,
    )
    controls["ros_integration.node_input"] = (
        panel.node_input.get_input,
        panel.node_input.set_input,
        panel.node_input,
    )
    controls["ros_integration.subject_id"] = (
        panel._selected_subject, panel.subject_id.setEditText, panel.subject_id, lambda value: None,
    )
    # A committed exact ID can belong to the newly selected project/object,
    # which has not been loaded into the old combo yet. Preserve it visibly as
    # unavailable until its owner list verifies membership; never select first.
    controls["ros_integration.code_subject_id"] = (
        lambda: panel.code_subject_id.currentData() or "",
        lambda value: panel._show_code_subjects(value, notify=False),
        panel.code_subject_id, lambda value: None,
    )

    def after_sync(patch):
        project_changed = "ros_integration.project_path" in patch
        if any("ros_integration." + key in patch for key in (
                "node_input", "domain_id", "image_topic", "result_topic", "output_qos")):
            # ControlBinding blocks widget signals during a projection. Revoke
            # pending save authority just as an ordinary form edit would.
            panel._program_input_changed()
        if project_changed or "ros_integration.subject_id" in patch:
            subject = panel._selected_subject()
            code_id = patch.get("ros_integration.code_subject_id", panel.code_subject_id.currentData() or "")
            if project_changed:
                panel._project_changed()
                panel.subject_id.setEditText(subject)
            panel._show_code_subjects(code_id, notify=False)
            panel._pending_code_subject_id = code_id
        panel._draft_changed()
        if project_changed:
            page.refresh_subjects_when_idle()

    return ControlBinding(panel, controls, after_sync=after_sync)
