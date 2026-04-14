import logging

logger = logging.getLogger(__name__)


def apply_auto_tuned_params(
    panel,
    mode: str,
    params: dict,
    *,
    fallback_output_modes=None,
):
    try:
        editor = getattr(panel, "method_params_editor", None)
        if not editor:
            return False
        editor.set_mode(mode)
        effective_params = dict(params or {})
        if (
            str(mode or "").strip() == "Text / OCR"
            and "language" not in effective_params
            and "ocr_language" not in effective_params
            and "lang" not in effective_params
        ):
            effective_params["language"] = "auto"
        if fallback_output_modes and "output_mode" not in effective_params:
            effective_params["output_mode"] = list(fallback_output_modes)
        editor.apply_external_params(effective_params)
        return True
    except Exception as e:
        logger.warning(f"Ошибка применения параметров: {e}")
        return False
