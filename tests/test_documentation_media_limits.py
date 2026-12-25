"""Resource budgets and repeat validation for documentation media."""

from collections import OrderedDict
import hashlib
from io import BytesIO

from PIL import Image
import pytest

from gui.docs import media


def _asset(content: bytes, kind: str) -> str:
    digest = hashlib.sha256(content).hexdigest()
    return f"{media.MEDIA_ORIGIN}{media.MEDIA_PREFIX}budget.{digest}.{kind}"


def _gif(colors: tuple[str, ...]) -> bytes:
    output = BytesIO()
    frames = [Image.new("RGB", (20, 20), color) for color in colors]
    frames[0].save(output, format="GIF", save_all=True,
                   append_images=frames[1:], duration=80, loop=0)
    return output.getvalue()


def _png(color: str) -> bytes:
    output = BytesIO()
    Image.new("RGB", (9, 7), color).save(output, format="PNG")
    return output.getvalue()


def test_gif_rejects_excess_decoded_pixels(monkeypatch):
    monkeypatch.setattr(media, "_metadata_cache", OrderedDict())
    monkeypatch.setattr(media, "MAX_TOTAL_GIF_PIXELS", 1_000)
    content = _gif(("red", "blue", "green"))
    with pytest.raises(ValueError, match="decoded pixel budget"):
        media.describe_media(_asset(content, "gif"), content)


def test_gif_set_has_aggregate_decoded_pixel_budget(monkeypatch):
    monkeypatch.setattr(media, "_metadata_cache", OrderedDict())
    monkeypatch.setattr(media, "MAX_TOTAL_GIF_PIXELS", 1_300)
    first = _gif(("red", "blue"))
    second = _gif(("yellow", "green"))
    resources = {
        _asset(first, "gif"): media.encode_media(_asset(first, "gif"), first),
        _asset(second, "gif"): media.encode_media(_asset(second, "gif"), second),
    }
    with pytest.raises(ValueError, match="decoded pixel budget"):
        media.decode_media(resources, set(resources))


def test_metadata_cache_skips_pillow_but_rechecks_checksum_and_record(monkeypatch):
    monkeypatch.setattr(media, "_metadata_cache", OrderedDict())
    content = _png("magenta")
    url = _asset(content, "png")
    expected = media.describe_media(url, content)

    def no_decode(*_args, **_kwargs):
        raise AssertionError("Pillow decoded an already verified asset")

    monkeypatch.setattr(media.Image, "open", no_decode)
    assert media.describe_media(url, content) == expected
    assert media.decode_media({url: {**expected, "data": media.base64.b64encode(content).decode("ascii")}}, {url}) == {url: content}
    with pytest.raises(ValueError, match="checksum"):
        media.describe_media(url, content + b"changed")
    with pytest.raises(ValueError, match="metadata"):
        media.decode_media({url: {**expected, "width": 8,
                                  "data": media.base64.b64encode(content).decode("ascii")}}, {url})


def test_metadata_cache_is_bounded_and_contains_no_image_bytes(monkeypatch):
    monkeypatch.setattr(media, "_metadata_cache", OrderedDict())
    monkeypatch.setattr(media, "_METADATA_CACHE_SIZE", 2)
    for color in ("red", "green", "blue"):
        content = _png(color)
        media.describe_media(_asset(content, "png"), content)
    assert len(media._metadata_cache) == 2
    assert all(isinstance(description, dict) and isinstance(pixels, int)
               for description, pixels in media._metadata_cache.values())
