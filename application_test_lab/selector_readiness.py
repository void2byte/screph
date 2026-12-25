"""Public Selector readiness shared by managed application scenarios."""


def selector_ready(selector) -> bool:
    return (
        not selector.frame_service.startup_pending
        and not selector.screenshot_service.is_screenshot_pending()
        and not selector.screen_capture_widget.is_media_import_pending()
        and not selector.isMinimized()
    )
