"""Encode a turn-owned image on the model worker; never store it in tool JSON."""

from io import BytesIO

from PIL import Image


def tool_image_png(image) -> bytes:
    with Image.frombytes("RGBA", (image.width, image.height), image.rgba) as pixels:
        stream = BytesIO()
        pixels.save(stream, format="PNG")
        return stream.getvalue()
