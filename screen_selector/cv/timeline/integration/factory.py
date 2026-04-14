from __future__ import annotations

import logging

from PySide6.QtWidgets import QWidget

from ..adapters.error_timeline_adapter import ErrorTimelineAdapter
from ..bridges.settings_bridge import SettingsBridge
from ..contracts import TimelineAdapter
from .host_context import TimelineHostContext
from .toggle_resolver import resolve_timeline_implementation
from .validation import (
    TimelineRuntimeValidationReport,
    validate_advanced_timeline_runtime,
)


logger = logging.getLogger(__name__)


class TimelineImplementationFactory:
    def create_capture_timeline(
        self,
        host: QWidget,
        context: TimelineHostContext,
    ) -> TimelineAdapter:
        settings = SettingsBridge(context.settings_provider).resolve_settings()
        implementation = resolve_timeline_implementation(settings)

        if implementation == "advanced":
            report = validate_advanced_timeline_runtime(context, settings)
            if not report.is_valid:
                logger.error(
                    "Advanced timeline runtime validation failed: %s",
                    report.summary,
                )
                return ErrorTimelineAdapter(host, report)
            try:
                from ..adapters.advanced_timeline_adapter import AdvancedTimelineAdapter

                return AdvancedTimelineAdapter(host, context, settings=settings)
            except Exception as exc:
                logger.exception("Failed to create advanced timeline adapter")
                return ErrorTimelineAdapter(
                    host,
                    TimelineRuntimeValidationReport.from_runtime_error(str(exc)),
                )

        from ..adapters.legacy_timeline_adapter import LegacyTimelineAdapter

        return LegacyTimelineAdapter(host, context)
