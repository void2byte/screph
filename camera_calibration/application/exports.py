"""Atomic PNG export carrying the exact optical recipe in one file."""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import tempfile

from PIL import Image, PngImagePlugin
from camera_calibration.persistence import load_profile
from .recipes import parse_recipe

RECIPE_KEY = "screph.calibration.recipe"


def encode_corrected_png(image, recipe, receipt) -> bytes:
    """Publish pixels and their correction evidence together in the worker."""
    optical, profile, _ = parse_recipe(recipe)
    if receipt.get("recipe_digest") != optical["digest"] or receipt.get("profile_digest") != profile.digest:
        raise ValueError("Correction receipt differs from its optical recipe")
    rgb = Image.fromarray(image[..., ::-1])
    metadata = {"schema": "screph.camera-correction.v1", "output_space": "undistorted",
        "input_space": "raw", "output_size": list(rgb.size), "profile_digest": profile.digest,
        "optical_recipe": optical, "receipt": receipt,
        "output_rgb_sha256": hashlib.sha256(rgb.tobytes()).hexdigest()}
    info = PngImagePlugin.PngInfo()
    info.add_itxt(RECIPE_KEY, json.dumps(metadata, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
    with io.BytesIO() as output:
        rgb.save(output, format="PNG", pnginfo=info)
        return output.getvalue()


def export_image(payload: dict, job_directory: Path) -> dict:
    source = Path(payload["image_path"])
    destination = Path(payload["path"]).absolute()
    profile = load_profile(payload["profile_path"])
    with Image.open(source) as original:
        if original.size != profile.image_size or original.width * original.height > 32_000_000:
            raise ValueError("Corrected image dimensions differ from the calibration profile")
        image = original.convert("RGB")
        encoded = original.info.get(RECIPE_KEY)
    if not isinstance(encoded, str) or len(encoded.encode("utf-8")) > 1_000_000:
        raise ValueError("Corrected PNG requires its original correction evidence")
    recipe = json.loads(encoded)
    if (not isinstance(recipe, dict) or recipe.get("schema") != "screph.camera-correction.v1"
            or recipe.get("input_space") != "raw" or recipe.get("output_space") != "undistorted"
            or recipe.get("output_size") != list(image.size)):
        raise ValueError("Invalid corrected PNG evidence")
    optical, exact_profile, _ = parse_recipe(recipe.get("optical_recipe"))
    receipt = recipe.get("receipt")
    if (exact_profile != profile or recipe.get("profile_digest") != profile.digest
            or not isinstance(receipt, dict) or receipt.get("recipe_digest") != optical["digest"]
            or receipt.get("profile_digest") != profile.digest):
        raise ValueError("Corrected PNG belongs to another calibration profile")
    if hashlib.sha256(image.tobytes()).hexdigest() != recipe.get("output_rgb_sha256"):
        raise ValueError("Corrected PNG pixels differ from their correction evidence")
    info = PngImagePlugin.PngInfo()
    info.add_itxt(RECIPE_KEY, encoded)
    staged = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".calibration-", suffix=".tmp", delete=False) as handle:
            staged = Path(handle.name)
        image.save(staged, format="PNG", pnginfo=info)
        with Image.open(staged) as check:
            if check.info.get(RECIPE_KEY) != encoded or hashlib.sha256(check.convert("RGB").tobytes()).hexdigest() != recipe["output_rgb_sha256"]:
                raise ValueError("Corrected PNG read-back failed")
        with staged.open("r+b") as handle:
            os.fsync(handle.fileno())
        os.replace(staged, destination)
        staged = None
        return {"path": str(destination)}
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)
