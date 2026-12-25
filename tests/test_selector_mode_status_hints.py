from screen_selector.selector.application.mode_status_hints import mode_status_message


def test_mode_status_message_describes_feature_modes():
    assert mode_status_message("pick_pixel") == "Пиксель: кликните по изображению."
    assert mode_status_message("create_feature_ellipse") == (
        "Признак-эллипс: протяните эллиптическую область на изображении."
    )
    assert mode_status_message("create_feature_polygon") == (
        "Признак-полигон: кликайте вершины области."
    )
    assert mode_status_message("create_feature_lasso") == (
        "Признак-лассо: нарисуйте свободный контур."
    )


def test_mode_status_message_falls_back_for_unknown_mode():
    assert mode_status_message("custom_mode") == "Режим: custom_mode"
