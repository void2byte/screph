from __future__ import annotations

from contextlib import contextmanager
import logging
import threading
from typing import Any


_LITELLM_LOGGING_LOCK = threading.RLock()


class _LiteLLMEnterpriseNoiseFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        return not (
            "GenericAPILogger" in message
            and "LiteLLM Enterprise Feature" in message
        )


_LITELLM_ENTERPRISE_NOISE_FILTER = _LiteLLMEnterpriseNoiseFilter()


def _install_litellm_noise_filter(
    loggers: list[logging.Logger],
) -> list[logging.Filterer]:
    targets: list[logging.Filterer] = []
    for logger in [logging.getLogger(), *dict.fromkeys(loggers)]:
        targets.append(logger)
        targets.extend(logger.handlers)

    installed_on: list[logging.Filterer] = []
    for target in dict.fromkeys(targets):
        filters = getattr(target, "filters", [])
        if _LITELLM_ENTERPRISE_NOISE_FILTER not in filters:
            target.addFilter(_LITELLM_ENTERPRISE_NOISE_FILTER)
            installed_on.append(target)
    return installed_on


@contextmanager
def suppress_litellm_payload_logging():
    """Disable LiteLLM request dumps while binary/audio payloads are in-flight."""

    loggers: list[logging.Logger] = [
        logging.getLogger("LiteLLM"),
        logging.getLogger("LiteLLM Router"),
        logging.getLogger("LiteLLM Proxy"),
    ]

    with _LITELLM_LOGGING_LOCK:
        installed_filters = _install_litellm_noise_filter(loggers)
        import litellm

        litellm_logging = None
        try:
            import litellm._logging as litellm_logging  # type: ignore[no-redef]

            for attr in ("verbose_logger", "verbose_router_logger", "verbose_proxy_logger"):
                candidate = getattr(litellm_logging, attr, None)
                if isinstance(candidate, logging.Logger) and candidate not in loggers:
                    loggers.append(candidate)
            installed_filters.extend(_install_litellm_noise_filter(loggers))
        except Exception:
            litellm_logging = None

        previous_attrs: dict[tuple[object, str], Any] = {}
        for module in (litellm, litellm_logging):
            if module is None:
                continue
            for attr, value in (
                ("set_verbose", False),
                ("turn_off_message_logging", True),
                ("suppress_debug_info", True),
            ):
                if hasattr(module, attr):
                    previous_attrs[(module, attr)] = getattr(module, attr)
                    setattr(module, attr, value)

        previous_loggers = [
            (log, log.level, log.disabled)
            for log in dict.fromkeys(loggers)
        ]
        for log, _level, _disabled in previous_loggers:
            log.setLevel(logging.WARNING)
            log.disabled = True

        try:
            yield
        finally:
            for log, level, disabled in previous_loggers:
                log.setLevel(level)
                log.disabled = disabled
            for (module, attr), value in previous_attrs.items():
                setattr(module, attr, value)
            for target in reversed(installed_filters):
                try:
                    target.removeFilter(_LITELLM_ENTERPRISE_NOISE_FILTER)
                except ValueError:
                    pass
