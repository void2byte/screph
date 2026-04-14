def update_overlay(panel):
    base = panel.mw.canvas_view.base_pixmap
    if not base or base.isNull():
        return
    if panel.last_mask is None:
        return
    panel.mw.canvas_view.cv_overlay_alpha = panel.alpha_slider.value()
    panel.mw.canvas_view.cv_overlay_stroke_width = panel.stroke_width.value()
    panel.mw.canvas_view.cv_overlay_fill = bool(panel.fill_overlay_chk.isChecked())
    panel.mw.canvas_view.set_cv_overlay(
        base.width(),
        base.height(),
        panel.last_roi_rect,
        panel.last_mask,
        panel.last_contours,
        (panel.color_b.value(), panel.color_g.value(), panel.color_r.value()),
    )


def clear_overlay(panel):
    panel.mw.canvas_view.clear_cv_overlay()
