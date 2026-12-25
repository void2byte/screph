"""Finite UI relationships for the selection demonstration, never desktop slots."""


def selection_relations(page, exporter):
    def ref(name):
        return exporter.reference(getattr(page, name))

    relations = [{"kind": "mirror-number", "left": ref("min_width_spin"),
                  "right": ref("min_height_spin"), "when": ref("link_sizes_btn")}]
    button = page.link_sizes_btn
    checked = button.isChecked()
    pictures = {}
    try:
        for state, name in ((True, "on"), (False, "off")):
            button.setChecked(state)
            pictures[name] = exporter.image(button.icon().pixmap(button.iconSize()).toImage())
            pictures[name + "Title"] = button.toolTip()
    finally:
        button.setChecked(checked)
    relations.append({"kind": "checked-image", "source": ref("link_sizes_btn"), **pictures})
    for source, target in (("darkening_slider", "darkening_value_label"),
                           ("auto_pan_speed_slider", "auto_pan_speed_value_label"),
                           ("cursor_guides_opacity_slider", "cursor_guides_opacity_value_label")):
        relations.append({"kind": "number-label", "source": ref(source), "target": ref(target), "suffix": "%"})
    for source, targets in (
        ("auto_pan_enabled_checkbox", ("auto_pan_speed_label", "auto_pan_speed_slider", "auto_pan_speed_value_label")),
        ("cursor_guides_enabled_checkbox", (
            "cursor_guides_cursor_mode_label", "cursor_guides_cursor_mode_combo",
            "cursor_guides_horizontal_checkbox", "cursor_guides_vertical_checkbox",
            "cursor_guides_color_label", "cursor_guides_color_edit", "cursor_guides_color_btn",
            "cursor_guides_width_label", "cursor_guides_width_spin", "cursor_guides_opacity_label",
            "cursor_guides_opacity_slider", "cursor_guides_opacity_value_label", "cursor_guides_dashed_checkbox")),
    ):
        relations.append({"kind": "enabled-by", "source": ref(source), "targets": [ref(t) for t in targets]})
    for prefix in ("default", "selected", "highlight", "edge", "cursor_guides"):
        relations.append({"kind": "color-input", "button": ref(prefix + "_color_btn"), "field": ref(prefix + "_color_edit")})
    return relations
