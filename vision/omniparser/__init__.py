"""OmniParser models and storage; Qt download workers are imported on demand."""

from importlib import import_module


_EXPORTS = {
    **dict.fromkeys(
        (
            "OmniParserModel", "OMNIPARSER_MODELS", "get_model_info",
            "get_icon_detect_models", "get_icon_caption_models", "get_recommended_models",
        ),
        ".models_registry",
    ),
    "OmniParserModelManager": ".model_manager",
    "OMNIPARSER_MODELS_DIR": ".model_manager",
    "OmniParserDownloadWorker": ".download_worker",
    "OmniParserBatchDownloader": ".download_worker",
}
__all__ = list(_EXPORTS)


def __getattr__(name):
    module_name = _EXPORTS.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(module_name, __name__), name)
    globals()[name] = value
    return value
