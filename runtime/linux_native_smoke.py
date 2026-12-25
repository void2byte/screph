"""Finite, offline CPU checks for the full native Linux runtime payload.

This is dependency/extension qualification, not model inference or training.
The same entrypoint runs from source and the compiled application.
"""

from __future__ import annotations

import io
import json
import sys


def check_native_operations() -> dict:
    if sys.platform != "linux":
        raise RuntimeError("Native Linux runtime smoke requires Linux")
    import numpy as np
    from PIL import Image
    from scipy import ndimage
    import torch
    import torchvision
    from torchvision.ops import nms

    previous_threads = torch.get_num_threads()
    torch.set_num_threads(1)
    try:
        matrix = np.array([[1, 2], [3, 4]], dtype=np.float32)
        tensor = torch.from_numpy(matrix).to(device="cpu")
        np.testing.assert_array_equal((tensor @ tensor).numpy(), [[7, 10], [15, 22]])

        boxes = torch.tensor([[0, 0, 10, 10], [1, 1, 9, 9], [20, 20, 30, 30]],
                             dtype=torch.float32, device="cpu")
        scores = torch.tensor([0.9, 0.8, 0.7], dtype=torch.float32, device="cpu")
        kept = nms(boxes, scores, 0.5).tolist()
        if kept != [0, 2]:
            raise RuntimeError(f"Unexpected torchvision native NMS result: {kept}")

        pixels = np.arange(8 * 8 * 3, dtype=np.uint8).reshape(8, 8, 3)
        stream = io.BytesIO()
        Image.fromarray(pixels).save(stream, format="PNG")
        stream.seek(0)
        with Image.open(stream) as image:
            decoded = np.asarray(image).copy()
        np.testing.assert_array_equal(decoded, pixels)
        np.testing.assert_array_equal(torch.from_numpy(decoded).numpy(), pixels)

        impulse = np.zeros((5, 5), dtype=np.uint8)
        impulse[2, 2] = 1
        expected = np.zeros_like(impulse)
        expected[1:4, 1:4] = 1
        np.testing.assert_array_equal(ndimage.maximum_filter(impulse, size=3), expected)
        return {
            "torch_version": torch.__version__, "torchvision_version": torchvision.__version__,
            "device": str(tensor.device), "cpu_threads_during_check": 1,
            "checks": {"torch_numpy_matmul": True, "torchvision_native_nms": True,
                       "pillow_numpy_torch_png": True, "scipy_native_filter": True},
        }
    finally:
        torch.set_num_threads(previous_threads)


def main() -> int:
    result = {"smoke": "packaged-linux-native", "passed": False}
    try:
        result.update(check_native_operations(), passed=True)
    except Exception as exc:
        result.update(error_type=type(exc).__name__, error=str(exc))
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
