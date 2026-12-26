"""Bounded printable target documents and self-describing target import.

The manifest identifies design geometry, never printer accuracy. SVG is vector
for boards/circles and embeds an exact lossless raster for ChArUco markers.
"""
from dataclasses import asdict
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from PIL import Image, ImageDraw, PngImagePlugin

from .contracts import CalibrationError, TargetSpec
from .targets import target_image

SCHEMA = "screph.calibration-target.v2"
MAX_DOCUMENT = 16 * 1024 * 1024
MAX_PIXELS = 32_000_000


def target_manifest(target):
    fields = asdict(target)
    digest = hashlib.sha256(json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {"schema": SCHEMA, "target": fields, "design_sha256": digest,
            "print_scale": "100%; disable fit-to-page; measure ruler and target pitch",
            "circle_diameter_pitch_ratio": .4 if target.kind.startswith("circles_") else None}


def _checked_manifest(value):
    if not isinstance(value, dict) or value.get("schema") != SCHEMA:
        raise CalibrationError("Unsupported target manifest")
    target = TargetSpec(**value["target"])
    if value != target_manifest(target):
        raise CalibrationError("Target manifest integrity mismatch")
    return target


def import_target_document(path):
    source = Path(path)
    with source.open("rb") as stream:
        data = stream.read(MAX_DOCUMENT + 1)
    if len(data) > MAX_DOCUMENT:
        raise CalibrationError("Target definition exceeds 16 MiB")
    if source.suffix.lower() == ".png":
        with Image.open(io.BytesIO(data)) as image:
            if image.format != "PNG" or not 0 < image.width * image.height <= MAX_PIXELS:
                raise CalibrationError("Target image dimensions or format are invalid")
            if "screph.calibration.recipe" in image.info:
                raise CalibrationError("Corrected images cannot define a printed calibration target")
            manifest = json.loads(image.info.get("screph.calibration.target", "null"))
    elif source.suffix.lower() == ".svg":
        text = data.decode("utf-8-sig")
        try:
            root = ElementTree.fromstring(text, forbid_dtd=True)
        except DefusedXmlException as exc:
            raise CalibrationError("SVG document types and XML entities are not accepted") from exc
        except ElementTree.ParseError as exc:
            raise CalibrationError("Malformed target SVG") from exc
        if root.tag != "{http://www.w3.org/2000/svg}svg":
            raise CalibrationError("Target document is not an SVG")
        metadata = root.find("{http://www.w3.org/2000/svg}metadata")
        manifest = json.loads(metadata.text if metadata is not None else "null")
    elif source.suffix.lower() == ".json":
        manifest = json.loads(data)
    else:
        raise CalibrationError("Import a target JSON, PNG or SVG; PDF uses its JSON companion")
    return {"target": asdict(_checked_manifest(manifest)), "manifest": manifest}


def save_target_document(path, target, *, pixels_per_square=120):
    destination = Path(path)
    extension = destination.suffix.lower()
    if extension not in {".png", ".svg", ".pdf", ".json"}:
        raise CalibrationError("Choose PNG, SVG, PDF or JSON")
    if extension in {".svg", ".pdf"} and not target.metric:
        raise CalibrationError("Set a measured target pitch in millimetres before creating SVG/PDF")
    manifest = target_manifest(target)
    manifest_json = json.dumps(manifest, ensure_ascii=False, sort_keys=True)
    if extension == ".json":
        data = manifest_json.encode("utf-8")
    else:
        image = target_image(target, pixels_per_square=pixels_per_square)
        height, width = image.shape
        footer = max(100, pixels_per_square)
        if width * (height + footer) > MAX_PIXELS:
            raise CalibrationError("Printed target with its ruler exceeds 32 megapixels")
        printable = Image.new("L", (width, height + footer), 255)
        printable.paste(Image.fromarray(image), (0, 0))
        draw = ImageDraw.Draw(printable)
        label = f"Screph {target.kind.replace('_', ' ')} {target.columns}x{target.rows} ID {manifest['design_sha256'][:12]}"
        # Keep the ID and ruler readable even for the smallest allowed raster.
        label_lines = []
        line = ""
        for word in label.split():
            candidate = (line + " " + word).strip()
            if line and draw.textlength(candidate) > width - 24:
                label_lines.append(line)
                line = word
            else:
                line = candidate
        label_lines.append(line)
        for index, line in enumerate(label_lines):
            draw.text((12, height + 8 + index * 14), line, fill=0)
        ruler_y = height + max(50, 20 + 14 * len(label_lines))
        if ruler_y + 40 > height + footer:
            raise CalibrationError("Target raster is too narrow for its printable ruler; increase pixels per square")
        ruler_px = pixels_per_square * 2
        ruler_mm = target.square_size * 2
        draw.line((pixels_per_square, ruler_y, pixels_per_square + ruler_px, ruler_y), fill=0, width=2)
        for x in (pixels_per_square, pixels_per_square + ruler_px):
            draw.line((x, ruler_y - 8, x, ruler_y + 8), fill=0, width=2)
        caption = f"{ruler_mm:g} mm" if target.metric else "2 pitches"
        draw.text((pixels_per_square, ruler_y + 14), caption, fill=0)
        draw.text((pixels_per_square, ruler_y + 28), "100% print" if target.metric else "Scale not measured", fill=0)
        dpi = 25.4 * pixels_per_square / target.square_size if target.metric else 300
        buffer = io.BytesIO()
        if extension == ".png":
            info = PngImagePlugin.PngInfo()
            info.add_itxt("screph.calibration.target", manifest_json)
            printable.save(buffer, format="PNG", pnginfo=info, dpi=(dpi, dpi))
            data = buffer.getvalue()
        elif extension == ".pdf":
            # Lossless drawing is offered by SVG. PDF is an explicitly scaled
            # printable raster with physical MediaBox, not a guessed page fit.
            printable.convert("RGB").save(buffer, format="PDF", resolution=dpi,
                                          title=label, subject=manifest_json)
            data = buffer.getvalue()
        else:
            from xml.sax.saxutils import escape
            mm = target.square_size / pixels_per_square
            parts = [f'<rect width="{width}" height="{height+footer}" fill="white"/>']
            pitch = pixels_per_square
            if target.kind == "checkerboard":
                for y in range(target.rows + 1):
                    for x in range(target.columns + 1):
                        if (x + y) % 2 == 0:
                            parts.append(f'<rect x="{(x+1)*pitch}" y="{(y+1)*pitch}" width="{pitch}" height="{pitch}"/>')
            elif target.kind.startswith("circles_"):
                for y in range(target.rows):
                    for x in range(target.columns):
                        cx = (2*x+y%2 if target.kind == "circles_asymmetric" else x) + 1.5
                        parts.append(f'<circle cx="{cx*pitch}" cy="{(y+1.5)*pitch}" r="{.2*pitch}"/>')
            else:
                Image.fromarray(image).save(buffer, format="PNG")
                png = base64.b64encode(buffer.getvalue()).decode("ascii")
                parts.append(f'<image width="{width}" height="{height}" href="data:image/png;base64,{png}"/>')
            parts.extend(f'<text x="12" y="{height+22+index*14}" font-size="12">{escape(line)}</text>' for index,line in enumerate(label_lines))
            parts.extend([f'<path d="M {pitch} {ruler_y-8} v 16 M {pitch} {ruler_y} h {ruler_px} M {pitch+ruler_px} {ruler_y-8} v 16" fill="none" stroke="black" stroke-width="2"/>',
                          f'<text x="{pitch}" y="{ruler_y+24}" font-size="12">{ruler_mm:g} mm</text>',
                          f'<text x="{pitch}" y="{ruler_y+38}" font-size="12">100% print</text>'])
            data = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width*mm:.9g}mm" '
                    f'height="{(height+footer)*mm:.9g}mm" viewBox="0 0 {width} {height+footer}">'
                    f'<metadata>{escape(manifest_json)}</metadata>'
                    + ''.join(parts) +
                    '</svg>').encode("utf-8")
    if len(data) > MAX_DOCUMENT:
        raise CalibrationError("Printed target exceeds document limit")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".calibration-target-", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return {"path": str(destination), "metadata": manifest}
