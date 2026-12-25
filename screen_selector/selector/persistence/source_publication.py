"""Verified source publication, separate from immutable CV result provenance."""

from __future__ import annotations

from copy import copy, deepcopy
from dataclasses import dataclass, replace
import hashlib
import math
import re

from PySide6.QtGui import QImage

from screen_selector.cv.deferred_binding import (
    PROPERTY_KEY as BINDING_KEY, validate_binding, binding_recipe_hash,
)
from screen_selector.selector.application.authoring.cv_state import (
    PROPERTY_KEY as LIFECYCLE_KEY, validate_lifecycle,
)
from screen_selector.selector.domain.features import ImagePrimitiveFeature
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.semantic_command_audit import compact_properties_for_project
from .source_material_identity import decode_source_material, image_identity


class SourcePublicationError(ValueError):
    """The source changed, or its stored bytes do not prove pixel equivalence."""


def _rgba(image: QImage) -> QImage:
    return image.convertToFormat(QImage.Format.Format_RGBA8888)


def png_image_metadata(image: QImage) -> tuple:
    """Fields the PNG writer serializes besides pixels; a save must not see them change."""
    return (image.devicePixelRatio(), image.dotsPerMeterX(), image.dotsPerMeterY(),
            bytes(image.colorSpace().iccProfile()), image.offset().x(), image.offset().y(),
            tuple((key, image.text(key)) for key in sorted(image.textKeys())))


@dataclass(frozen=True)
class SourcePublication:
    """A save-scoped proof for one exact Canvas image and frame.

    It cannot authorize a different QImage, even with identical pixels. Workers
    receive their own detached CanvasImageSource before creating this proof.
    """

    image: QImage
    pixels: QImage
    cache_key: int
    source_revision: int
    project_generation: int
    old_ref: str
    old_sha256: str
    frame_ref: str
    geometry_revision: str
    source: CanvasImageSource
    old_context: CanvasImageContext
    png_metadata: tuple
    new_ref: str = ""
    new_sha256: str = ""
    source_image_id: str = ""
    project_ref: str = ""
    published_context: CanvasImageContext | None = None
    verified_frame_preview_sha256: str = ""

    @classmethod
    def capture(cls, canvas, base_image: QImage | None, *, image_digest: str):
        source = getattr(canvas, "image_source", None)
        if not isinstance(source, CanvasImageSource) or base_image is None:
            return None
        if source.image.isNull() or _rgba(source.image) != _rgba(base_image):
            raise SourcePublicationError("Canvas source and saved pixels differ")
        revision_getter = getattr(canvas, "geometry_source_revision_token", None)
        digest = str(source.context.source_image_sha256 or image_digest or "")
        return cls(
            image=source.image, pixels=_rgba(source.image).copy(),
            cache_key=int(source.image.cacheKey()),
            source_revision=int(getattr(canvas, "source_revision", 0)),
            project_generation=int(getattr(canvas, "_project_generation", 0)),
            old_ref=str(source.source_ref or ""), old_sha256=digest,
            frame_ref=str(source.frame_ref or ""),
            geometry_revision=str(revision_getter() if callable(revision_getter) else digest),
            source=source,
            old_context=deepcopy(source.context),
            png_metadata=png_image_metadata(source.image),
        )

    def bound_capture_context(self) -> dict | None:
        """Admit an existing source identity without re-encoding it.

        This identifies the old bound source, never the bytes of a new PNG.
        Incomplete/unbound contexts keep the ordinary identity path.
        """
        context = self.old_context
        if (
            re.fullmatch(r"(?:sha256:)?[0-9a-fA-F]{64}", self.old_sha256) is None
            or context.source_image_sha256 != self.old_sha256
            or str(context.source_image_ref or "") != self.old_ref
            or context.raw_size_px != {"w": self.image.width(), "h": self.image.height()}
            or not isinstance(context.device_pixel_ratio, (int, float))
            or isinstance(context.device_pixel_ratio, bool)
            or not math.isfinite(context.device_pixel_ratio)
            or context.device_pixel_ratio <= 0
        ):
            return None
        return deepcopy(context.to_capture_context())

    def check_saved_image(self, image: QImage | None) -> None:
        if image is not None and (image.isNull() or _rgba(image) != self.pixels):
            raise SourcePublicationError("Saved image differs from captured Canvas source")

    def check_current(self, canvas) -> None:
        source = getattr(canvas, "image_source", None)
        if (
            not isinstance(source, CanvasImageSource)
            or source is not self.source
            or source.image is not self.image
            or int(source.image.cacheKey()) != self.cache_key
            or int(getattr(canvas, "source_revision", 0)) != self.source_revision
            or int(getattr(canvas, "_project_generation", 0)) != self.project_generation
            or str(source.source_ref or "") != self.old_ref
            or str(source.frame_ref or "") != self.frame_ref
            or str(source.context.source_image_sha256 or self.old_sha256) != self.old_sha256
            or source.context != self.old_context
            or png_image_metadata(source.image) != self.png_metadata
            or _rgba(source.image) != self.pixels
        ):
            raise SourcePublicationError("Canvas source changed during project save")

    def with_artifact(self, *, store, source: dict, project_ref: str):
        """Read the staged PNG through its store before admitting a transition."""
        encoded = store.read_bytes(str(source["artifact_ref"]))
        digest = str(source.get("sha256") or "")
        decoded = QImage.fromData(encoded)
        if (
            not digest or hashlib.sha256(encoded).hexdigest() != digest
            or decoded.isNull() or _rgba(decoded) != self.pixels
        ):
            raise SourcePublicationError("Saved source artifact does not match Canvas pixels")
        return replace(
            self, new_ref=str(source["path"]), new_sha256=digest,
            source_image_id=str(source.get("id") or ""), project_ref=str(project_ref),
        )

    def with_published_context(self, payload: dict):
        context = CanvasImageContext.from_capture_context(deepcopy(payload))
        if (context.source_image_ref != self.new_ref
                or context.source_image_sha256 != self.new_sha256):
            raise SourcePublicationError("Published context differs from verified source artifact")
        context = CanvasImageContext.from_capture_context(self.capture_context_after_publication(payload))
        return replace(self, published_context=context)

    def capture_context_after_publication(self, payload: dict) -> dict:
        """Keep a proved Capture frame's authoring identity in the live Canvas."""
        result = deepcopy(payload)
        if self.verified_frame_preview_sha256:
            result.update(source_image_ref=self.old_ref, source_image_hash=self.old_sha256)
            result.pop("source_image_sha256", None)
        return result

    def publish_frame_material(self, *, store, source_images: list[dict]):
        """Publish one active frame mapping, retaining proved earlier bytes.

        A new PNG representation is not a new Capture asset revision. The
        declaration moves only after both materials prove the same pixels.
        Historical materials keep source_frame_origin, never a second active
        source_frame_ref. This runs in Save staging before canonical commit.
        """
        from screen_selector.capture.domain.temporal_identity import SourceFrameRef

        def frame_token(payload):
            ref = SourceFrameRef.from_dict(payload)
            return f"{ref.asset_id}@{ref.asset_revision_id}:{ref.source_frame_ordinal}"

        matches = [(index, row) for index, row in enumerate(source_images)
                   if "source_frame_ref" in row
                   and frame_token(row["source_frame_ref"]) == self.frame_ref]
        if not matches:
            return self
        if len(matches) != 1:
            raise SourcePublicationError("Capture frame has ambiguous material declarations")
        index, previous = matches[0]
        encoded = store.read_bytes(previous["artifact_ref"])
        if hashlib.sha256(encoded).hexdigest() != previous["sha256"]:
            raise SourcePublicationError("Previous frame material bytes changed")
        decoded = decode_source_material(encoded,
            image_identity_sha256=str(previous.get("preview_image_sha256") or ""))
        if _rgba(decoded) != self.pixels:
            raise SourcePublicationError("Previous frame material differs from published pixels")
        preview_digest = image_identity(decoded)
        frame_ref = SourceFrameRef.from_dict(previous["source_frame_ref"]).to_dict()
        binding_ref = f"{frame_ref['asset_id']}@{frame_ref['asset_revision_id']}"
        if self.old_ref != binding_ref or self.old_sha256 != preview_digest:
            raise SourcePublicationError("Capture frame authoring identity differs from verified preview")
        primary = source_images[0]
        if primary["path"] != self.new_ref or primary["sha256"] != self.new_sha256:
            raise SourcePublicationError("Frame mapping does not describe the verified publication")
        earlier = next((row for row in source_images if "source_frame_origin" in row
                        and frame_token(row["source_frame_origin"]) == self.frame_ref
                        and row["sha256"] == previous["sha256"]), None)
        proof = deepcopy(previous.get("frame_material_equivalence")) if previous["sha256"] == self.new_sha256 else None
        if proof is None:
            proof = {"format": "screph.frame-material-equivalence.v1",
                "previous_artifact_ref": (earlier or previous)["artifact_ref"],
                "previous_file_sha256": previous["sha256"], "file_sha256": self.new_sha256,
                "normalized_rgba_sha256": hashlib.sha256(bytes(decoded.constBits())).hexdigest(),
                "size_px": {"w": decoded.width(), "h": decoded.height()}}
        if index:
            if previous["artifact_ref"] != primary["artifact_ref"] and earlier is None:
                previous["source_frame_origin"] = previous.pop("source_frame_ref")
            else:
                source_images.pop(index)
        primary.pop("preview_image_metadata", None)
        primary.update(source_frame_ref=frame_ref, preview_image_sha256=preview_digest,
                       frame_material_equivalence=proof)
        return replace(self, verified_frame_preview_sha256=preview_digest)

    def check_published(self, canvas) -> None:
        source = getattr(canvas, "image_source", None)
        if (
            not isinstance(source, CanvasImageSource)
            or source.image is not self.image
            or int(source.image.cacheKey()) != self.cache_key
            or int(getattr(canvas, "source_revision", 0)) != self.source_revision
            or int(getattr(canvas, "_project_generation", 0)) != self.project_generation
            or str(source.source_ref or "") != (self.old_ref if self.verified_frame_preview_sha256 else self.new_ref)
            or str(source.frame_ref or "") != self.frame_ref
            or str(source.context.source_image_sha256 or "") != (self.old_sha256 if self.verified_frame_preview_sha256 else self.new_sha256)
            or self.published_context is None
            or source.context != self.published_context
            or png_image_metadata(source.image) != self.png_metadata
            or _rgba(source.image) != self.pixels
        ):
            raise SourcePublicationError("Canvas changed while publishing saved source context")

    def matches_subject(self, subject) -> bool:
        if not isinstance(subject, (ScreenElement, ImagePrimitiveFeature)):
            return False
        properties = subject.properties or {}
        geometry = subject.geometry_v1 if isinstance(subject, ScreenElement) else (
            subject.geometry.geometry_v1 if subject.geometry is not None else None
        )
        if geometry is None:
            return False
        if any(
            key in properties and str(properties[key] or "") != expected
            for key, expected in (
                ("geometry_source_sha256", self.old_sha256),
                ("geometry_source_ref", self.old_ref),
                ("geometry_source_frame_ref", self.frame_ref),
            )
        ):
            return False
        if geometry.source_revision not in {"", self.old_sha256, self.geometry_revision}:
            return False
        # Empty provenance cannot be attributed to the displayed source.
        if not properties.get("geometry_source_sha256") and not geometry.source_revision:
            return False
        if self.frame_ref and properties.get("geometry_source_frame_ref") != self.frame_ref:
            return False
        source = subject.source if isinstance(subject, ImagePrimitiveFeature) else {}
        return not any(
            source.get(key) and str(source[key]) != expected
            for key, expected in (
                ("source_image_sha256", self.old_sha256), ("source_image_ref", self.old_ref),
            )
        )

    def project_properties(self, properties: dict) -> dict:
        result = deepcopy(properties)
        if self.verified_frame_preview_sha256:
            # Saving another PNG representation does not replace the Capture
            # frame used by geometry, CV intent or undo history.
            return result
        result.update(
            geometry_source_ref=self.new_ref, geometry_source_sha256=self.new_sha256,
            geometry_source_revision=self.new_sha256,
            geometry_source_frame_ref=self.frame_ref,
        )
        if self.new_ref == self.old_ref and self.new_sha256 == self.old_sha256:
            return result
        # Save As copies the same bytes into the new project's artifact root:
        # only the location changes. The image a result was computed on is
        # still exactly this one, so the result stays current; a re-encoded
        # representation (another file SHA) is a new source and makes it stale.
        relocated = (self.new_sha256.removeprefix("sha256:")
                     == self.old_sha256.removeprefix("sha256:"))
        binding = result.get(BINDING_KEY)
        lifecycle = result.get(LIFECYCLE_KEY)
        if binding is not None:
            old_binding = validate_binding(binding)
            if (
                old_binding["source_sha256"].removeprefix("sha256:") == self.old_sha256.removeprefix("sha256:")
                and old_binding["source_ref"] == self.old_ref
                and not old_binding["presentation_id"]
                and not old_binding["presentation_recipe_hash"]
            ):
                binding = dict(old_binding, source_ref=self.new_ref,
                               source_sha256="sha256:" + self.new_sha256.removeprefix("sha256:"))
                result[BINDING_KEY] = validate_binding(binding)
                if lifecycle is not None:
                    lifecycle = validate_lifecycle(lifecycle)
                    intent = lifecycle["intent"]
                    context = intent["selection_context"]
                    if (
                        intent["binding_recipe_hash"] == binding_recipe_hash(old_binding)
                        and intent["source_identity"].removeprefix("sha256:") == self.old_sha256.removeprefix("sha256:")
                        and context.get("source_ref", "") == self.old_ref
                        and context.get("frame_ref", "") == self.frame_ref
                        # A session counter, renumbered on reopen; identical
                        # bytes already prove the same image after Save As.
                        and (relocated or context.get("source_revision", 0) == self.source_revision)
                    ):
                        lifecycle["intent"] = {
                            "binding_recipe_hash": binding_recipe_hash(binding),
                            "source_identity": self.new_sha256,
                            "selection_context": dict(context, source_ref=self.new_ref, project_ref=self.project_ref),
                        }
                        if relocated:
                            result[LIFECYCLE_KEY] = validate_lifecycle(lifecycle)
                            return result
                        lifecycle.update(state="stale", result_saved=False, result_applied=False, result=None)
            if lifecycle is not None and not relocated:
                lifecycle = validate_lifecycle(lifecycle)
                # Past result receipts stay in their original image series;
                # they do not prove a result for the newly published intent.
                lifecycle.update(state="stale", message="source_published")
                result[LIFECYCLE_KEY] = validate_lifecycle(lifecycle)
        return result

    def prepare_subjects(self, canvas):
        return PreparedSourceSubjects(self, canvas)

    def apply_subject(self, subject) -> bool:
        if not self.matches_subject(subject):
            return False
        if self.verified_frame_preview_sha256:
            return False
        properties = self.project_properties(subject.properties or {})
        changed = properties != subject.properties
        subject.properties = properties
        if isinstance(subject, ImagePrimitiveFeature):
            changed = changed or subject.geometry.source_revision != self.new_sha256
            subject.geometry.source_revision = self.new_sha256
            source = dict(
                subject.source or {}, source_image_ref=self.new_ref,
                source_image_sha256=self.new_sha256, source_image_id=self.source_image_id,
            )
            changed = changed or source != subject.source
            subject.source = source
        return changed

    def project_payload(self, subject, payload: dict) -> None:
        if not self.matches_subject(subject):
            return
        if self.verified_frame_preview_sha256:
            return
        properties = compact_properties_for_project(self.project_properties(subject.properties or {}))
        if isinstance(subject, ScreenElement):
            for key in ("geometry_revision", "geometry_source_revision", "geometry_source_size_px", "geometry_coordinate_space"):
                properties.pop(key, None)
        payload["properties"] = properties
        payload["geometry"]["source"]["revision"] = self.new_sha256
        if isinstance(subject, ImagePrimitiveFeature):
            payload["source"] = dict(
                subject.source or {}, source_image_ref=self.new_ref,
                source_image_sha256=self.new_sha256, source_image_id=self.source_image_id,
            )


class PreparedSourceSubjects:
    """Detached authored metadata changes with exact live-owner guards."""

    def __init__(self, publication: SourcePublication, canvas) -> None:
        self._canvas = canvas
        self._changes = []
        self._committed = False
        self._mappings = {
            field: getattr(canvas, field, {})
            for field in ("elements_map", "features_map")
        }
        for mapping in self._mappings.values():
            for subject_id, subject in mapping.items():
                if not publication.matches_subject(subject):
                    continue
                projected = copy(subject)
                projected.properties = deepcopy(subject.properties)
                if isinstance(projected, ImagePrimitiveFeature):
                    projected.geometry = deepcopy(subject.geometry)
                    projected.source = deepcopy(subject.source)
                publication.apply_subject(projected)
                self._changes.append((mapping, subject_id, subject, projected,
                    deepcopy(subject.properties), deepcopy(subject.geometry_v1.to_payload())
                    if isinstance(subject, ScreenElement) else deepcopy(subject.geometry),
                    deepcopy(subject.source) if isinstance(subject, ImagePrimitiveFeature) else None))

    def check_current(self) -> None:
        if self._committed:
            raise SourcePublicationError("Source metadata plan was already committed")
        if any(getattr(self._canvas, field, None) is not mapping
               for field, mapping in self._mappings.items()):
            raise SourcePublicationError("Authored source owner changed during save")
        for mapping, key, subject, _projected, properties, geometry, source in self._changes:
            if (
                mapping.get(key) is not subject
                or subject.properties != properties
                or (subject.geometry_v1.to_payload() if isinstance(subject, ScreenElement)
                    else subject.geometry) != geometry
                or (isinstance(subject, ImagePrimitiveFeature) and subject.source != source)
            ):
                raise SourcePublicationError("Authored source metadata changed during save")

    def commit(self) -> None:
        self.check_current()
        self._committed = True
        for _mapping, _key, subject, projected, *_before in self._changes:
            subject.properties = projected.properties
            if isinstance(subject, ImagePrimitiveFeature):
                subject.geometry = projected.geometry
                subject.source = projected.source

    def rollback(self) -> None:
        if not self._committed:
            return
        for _mapping, _key, subject, _projected, properties, geometry, source in self._changes:
            subject.properties = deepcopy(properties)
            if isinstance(subject, ImagePrimitiveFeature):
                subject.geometry = deepcopy(geometry)
                subject.source = deepcopy(source)
        self._committed = False
