"""Explicit image references shared by GUI comparison operations."""

from __future__ import annotations

from typing import Any

import numpy as np

from vision.cv_algorithms.gui_features import as_uint8_image, load_image

from ..core.types import (
    CVExecutionContext,
    CVExecutionMode,
    CVFrame,
    CVResult,
    CVResultStatus,
)


class ReferenceInputError(ValueError):
    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


def resolve_explicit_reference(
    params: dict[str, Any],
    connected_inputs: dict[str, Any] | None,
    *,
    port_key: str,
    path_param: str,
) -> tuple[np.ndarray | None, str]:
    # Presence is intentional: a connected but empty/invalid edge must not
    # silently change the recipe to a configured file path.
    if connected_inputs is not None and port_key in connected_inputs:
        try:
            image = as_uint8_image(connected_inputs[port_key])
        except (TypeError, ValueError) as exc:
            raise ReferenceInputError(
                f"Connected {port_key} must be a nonempty uint8 image: {exc}",
                "reference_input_invalid",
            ) from exc
        return image, f"graph:{port_key}"

    raw_path = str(params.get(path_param, "") or "").strip()
    from screen_selector.cv.reference_assets import PREFIX, PIXELS_KEY
    if raw_path.startswith(PREFIX):
        frozen = params.get(PIXELS_KEY)
        if not isinstance(frozen, dict) or raw_path not in frozen:
            raise ReferenceInputError("Project reference image was not frozen by its owner.", "reference_asset_unavailable")
        return as_uint8_image(frozen[raw_path]), raw_path
    if raw_path:
        try:
            return load_image(raw_path), f"{path_param}:{raw_path}"
        except Exception as exc:
            raise ReferenceInputError(
                f"{path_param} failed to load: {exc}",
                "reference_load_failed",
            ) from exc
    return None, ""


class ExplicitReferenceMethod:
    """Use the graph's keyed invocation inputs without changing linear state."""

    def run_node_result(
        self,
        frame: CVFrame,
        params: dict[str, Any],
        *,
        context: CVExecutionContext | None = None,
    ) -> CVResult:
        if (
            context is None
            or context.mode != CVExecutionMode.PIPELINE
            or context.connected_inputs is None
        ):
            return super().run_node_result(frame, params, context=context)
        img = frame.working_image
        if img is None:
            return CVResult.failure(
                "No input image for pipeline step",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="no_input_image",
                source=self.step_type,
            )
        payload = dict(params or {})
        result = self._run(img, payload, dict(context.connected_inputs))
        builder = getattr(self, "_build_output_image", None)
        if callable(builder) and result.image is None:
            try:
                result.image = builder(img, result.mask, payload)
            except Exception:
                pass
        return result
