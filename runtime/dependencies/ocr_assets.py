"""Pinned RapidOCR model payloads in the common managed asset catalog.

Versions and hashes are owned by assets.lock.json. Inference never downloads.
"""

from .assets import RuntimeManagedAssetSpec


def neural_ocr_asset_specs() -> tuple[RuntimeManagedAssetSpec, ...]:
    models = (
        ("PP-OCRv6", "det", "PP-OCRv6_det_tiny.onnx"),
        ("PP-OCRv6", "rec", "PP-OCRv6_rec_tiny.onnx"),
        ("PP-OCRv6", "det", "PP-OCRv6_det_small.onnx"),
        ("PP-OCRv6", "rec", "PP-OCRv6_rec_small.onnx"),
        ("PP-OCRv5", "det", "ch_PP-OCRv5_det_mobile.onnx"),
        ("PP-OCRv5", "rec", "cyrillic_PP-OCRv5_rec_mobile.onnx"),
    )
    return tuple(RuntimeManagedAssetSpec(
        id="rapidocr." + filename.removesuffix(".onnx"),
        component_id="ocr.neural.runtime",
        title=filename.removesuffix(".onnx"), kind="file", filename=filename,
        sha256="", size_bytes=0,
        resource_path_parts=("dependencies", "artifacts", "ocr", "neural", filename),
        target_path_parts=("deps", "ocr", "neural", filename),
        source_url=("https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/"
                    f"v3.10.0/onnx/{version}/{task}/{filename}"),
        license_name="Apache-2.0",
        description="PaddleOCR weights converted by RapidAI; RapidOCR 3.10.0 model pins.",
        strip_single_root=False,
    ) for version, task, filename in models)
