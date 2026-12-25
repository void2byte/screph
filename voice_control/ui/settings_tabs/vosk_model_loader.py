"""Compatibility import for the canonical Vosk settings model loader."""

from voice_control.utils.vosk_model_loader import (
    ModelLoadingDialog,
    ModelLoadingThread,
    VoskModelManager,
    VoskModelTester,
)


__all__ = [
    "ModelLoadingDialog",
    "ModelLoadingThread",
    "VoskModelManager",
    "VoskModelTester",
]
