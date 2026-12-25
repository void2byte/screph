"""Persistent image-model inference API used by Run and inspect."""

from .contracts import (
    MODEL_FRAME_PREDICTION_VERSION,
    IMAGE_MODEL_RUNTIME_CONFIG_VERSION,
    STREAMING_INFERENCE_PROTOCOL_VERSION,
    SUPPORTED_MODEL_TASKS,
    SUPPORTED_RUNTIME_DEVICES,
    ModelFramePrediction,
    ImageModelRuntimeConfig,
    StreamingInferenceCancelledError,
    StreamingInferenceContractError,
    StreamingInferenceError,
    StreamingInferenceSession,
    StreamingInferenceWorkerError,
    frame_ref_from_document,
    frame_ref_to_document,
)
from .session import PersistentStreamingInferenceSession

__all__ = [
    "MODEL_FRAME_PREDICTION_VERSION",
    "IMAGE_MODEL_RUNTIME_CONFIG_VERSION",
    "STREAMING_INFERENCE_PROTOCOL_VERSION",
    "SUPPORTED_MODEL_TASKS",
    "SUPPORTED_RUNTIME_DEVICES",
    "ModelFramePrediction",
    "PersistentStreamingInferenceSession",
    "ImageModelRuntimeConfig",
    "StreamingInferenceCancelledError",
    "StreamingInferenceContractError",
    "StreamingInferenceError",
    "StreamingInferenceSession",
    "StreamingInferenceWorkerError",
    "frame_ref_from_document",
    "frame_ref_to_document",
]
