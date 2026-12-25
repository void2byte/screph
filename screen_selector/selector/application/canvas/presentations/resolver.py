"""Resolve safe presentation descriptors into revision-checked runtime frames."""

from __future__ import annotations

from collections.abc import Callable

from screen_selector.selector.application.canvas.presentations.pixel_source_resolver import (
    canvas_payload_to_qimage,
)
from screen_selector.selector.application.canvas.presentations.compositor import (
    CanvasPresentationCompositor,
)
from screen_selector.selector.application.display_transform_processor import (
    DisplayTransformProcessor,
)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasArtifactMaterial,
    CanvasPresentationFrame,
    CanvasPresentationIssue,
    CanvasPresentationKind,
    CanvasPresentationSampleability,
    CanvasPresentationSpec,
    CanvasPresentationStatus,
)
from screen_selector.selector.domain.display_transform import DisplayTransform
from screen_selector.selector.domain.image_source import CanvasImageSource

ArtifactAdapter = Callable[[CanvasPresentationSpec], CanvasArtifactMaterial | None]


class CanvasPresentationResolver:
    def __init__(
        self, canonical_controller, *, display_processor=None, compositor=None
    ) -> None:
        self._controller = canonical_controller
        self._display_processor = display_processor or DisplayTransformProcessor()
        self._compositor = compositor or CanvasPresentationCompositor()
        self._artifact_adapters: dict[str, ArtifactAdapter] = {}

    def register_artifact_adapter(
        self, adapter_id: str, adapter: ArtifactAdapter
    ) -> None:
        normalized = str(adapter_id or "").strip()
        if not normalized or not callable(adapter):
            raise ValueError("A named callable artifact adapter is required")
        self._artifact_adapters[normalized] = adapter

    def resolve(
        self, spec: CanvasPresentationSpec, *, frame_lookup=None
    ) -> CanvasPresentationFrame:
        if spec.status is not CanvasPresentationStatus.READY:
            issue = (
                spec.issues[0]
                if spec.issues
                else CanvasPresentationIssue(
                    code=f"presentation_{spec.status.value}",
                    message=f"Presentation descriptor status is {spec.status.value}.",
                    severity=(
                        "info"
                        if spec.status is CanvasPresentationStatus.LOADING
                        else "error"
                    ),
                )
            )
            return CanvasPresentationFrame(
                presentation_id=spec.presentation_id,
                kind=spec.kind,
                source_revision=spec.source_revision,
                context_revision=spec.context_revision,
                content_revision=spec.content_revision,
                status=spec.status,
                issues=(issue,),
                provenance=spec.provenance,
            )
        current_source_revision = int(getattr(self._controller, "source_revision", 0))
        current_context_revision = int(getattr(self._controller, "context_revision", 0))
        if (
            spec.source_revision != current_source_revision
            or spec.context_revision != current_context_revision
        ):
            return self._failure(
                spec,
                CanvasPresentationStatus.STALE,
                "presentation_revision_stale",
                "Presentation revisions do not match the canonical document.",
            )
        if spec.kind is CanvasPresentationKind.FROZEN_INSPECTION:
            try:
                return self._inspection_frame(spec)
            except (TypeError, ValueError, RuntimeError) as exc:
                return self._failure(
                    spec,
                    CanvasPresentationStatus.INVALID,
                    "inspection_material_invalid",
                    str(exc),
                )
        source = getattr(self._controller, "image_source", None)
        if source is None:
            return self._failure(
                spec,
                CanvasPresentationStatus.UNAVAILABLE,
                "canonical_source_unavailable",
                "The canonical source image is unavailable.",
                interaction_eligible=(spec.kind is CanvasPresentationKind.SOURCE),
            )
        try:
            if spec.kind is CanvasPresentationKind.SOURCE:
                return self._source_frame(spec, source)
            if spec.kind is CanvasPresentationKind.DISPLAY_TRANSFORM:
                return self._display_frame(spec, source, frame_lookup)
            if spec.kind in {
                CanvasPresentationKind.RASTER_ARTIFACT,
                CanvasPresentationKind.MASK_OVERLAY,
                CanvasPresentationKind.PROCESSED_RASTER,
            }:
                return self._artifact_frame(spec, source, frame_lookup)
            if spec.kind is CanvasPresentationKind.PAIR_COMPOSITE:
                return self._pair_frame(spec, source, frame_lookup)
        except (TypeError, ValueError, RuntimeError) as exc:
            return self._failure(
                spec,
                CanvasPresentationStatus.INVALID,
                "presentation_material_invalid",
                str(exc),
            )
        except Exception as exc:
            return self._failure(
                spec,
                CanvasPresentationStatus.ERROR,
                "presentation_resolve_failed",
                str(exc),
            )
        return self._failure(
            spec,
            CanvasPresentationStatus.INVALID,
            "presentation_kind_unsupported",
            f"Unsupported presentation kind: {spec.kind}",
        )

    def _inspection_frame(self, spec) -> CanvasPresentationFrame:
        """A view binding for frozen evidence, independent of canonical geometry.

        source/context revisions guard the *view binding*. The immutable input
        content identity lives in provenance and is never rewritten as Source.
        """
        adapter = self._artifact_adapters.get(
            str(spec.provenance.get("adapter_id", "default"))
        )
        material = adapter(spec) if adapter is not None else None
        if material is None:
            return self._failure(
                spec,
                CanvasPresentationStatus.UNAVAILABLE,
                "inspection_material_unavailable",
                "Frozen inspection pixels are unavailable.",
            )
        if (
            material.source_revision != spec.source_revision
            or material.context_revision != spec.context_revision
            or material.space != spec.presentation_space
            or spec.mapping_ref != "frozen_input_identity"
        ):
            raise ValueError("Frozen inspection binding does not match its descriptor.")
        import hashlib
        import numpy as np

        if (
            not isinstance(material.payload, np.ndarray)
            or material.payload.dtype != np.uint8
        ):
            raise ValueError("Frozen inspection requires a uint8 image/mask.")
        shape = tuple(material.payload.shape)
        if (
            len(shape) not in (2, 3)
            or tuple(material.geometry) != (shape[1], shape[0])
            or material.payload.nbytes > 16 * 1024 * 1024
        ):
            raise ValueError("Frozen inspection geometry/budget is invalid.")
        supplied = str(spec.provenance.get("material_sha256", ""))
        if (
            not supplied
            or hashlib.sha256(material.payload.tobytes()).hexdigest() != supplied
        ):
            raise ValueError("Frozen inspection pixel hash mismatch.")
        input_digest = str(spec.provenance.get("input_sha256", ""))
        if (
            len(input_digest) != 64
            or any(value not in "0123456789abcdef" for value in input_digest)
            or str(material.provenance.get("input_sha256", "")) != input_digest
        ):
            raise ValueError("Frozen inspection input identity differs.")
        display = canvas_payload_to_qimage(material.payload, material.pixel_format)
        return CanvasPresentationFrame(
            presentation_id=spec.presentation_id,
            kind=spec.kind,
            source_revision=spec.source_revision,
            context_revision=spec.context_revision,
            content_revision=spec.content_revision,
            material_payload=material.payload,
            material_kind=material.material_kind,
            pixel_format=material.pixel_format,
            geometry=material.geometry,
            material_space=material.space,
            material_revision=material.material_revision,
            display_payload=display,
            material_display_payload=display,
            sampleability=CanvasPresentationSampleability.NOT_SAMPLEABLE,
            canvas_interaction_eligible=False,
            provenance=spec.provenance,
        )

    def _source_frame(self, spec, source) -> CanvasPresentationFrame:
        return CanvasPresentationFrame(
            presentation_id=spec.presentation_id,
            kind=spec.kind,
            source_revision=spec.source_revision,
            context_revision=spec.context_revision,
            content_revision=spec.content_revision,
            material_payload=source.image,
            material_kind="image",
            pixel_format="rgba8",
            geometry=(source.width, source.height),
            material_space="canvas_image",
            material_revision=spec.source_revision,
            display_payload=source.image,
            material_display_payload=source.image,
            sampleability=CanvasPresentationSampleability.EXACT_IMAGE,
            canvas_interaction_eligible=True,
            provenance=spec.provenance,
        )

    def _display_frame(
        self, spec, source, frame_lookup=None
    ) -> CanvasPresentationFrame:
        options = dict(spec.display_options)
        transform = DisplayTransform(
            channel=options.get("channel", "rgb"),
            low=options.get("low", 0.0),
            high=options.get("high", 255.0),
            lookup_table=tuple(tuple(row) for row in options.get("lookup_table", ())),
        ).normalized()
        input_frame = None
        transform_source = source
        if spec.upstream_presentation_ids:
            if len(spec.upstream_presentation_ids) != 1 or not callable(frame_lookup):
                return self._failure(
                    spec,
                    CanvasPresentationStatus.INVALID,
                    "display_transform_upstream_invalid",
                    "Display transform requires one resolvable exact-image input.",
                )
            input_frame = frame_lookup(spec.upstream_presentation_ids[0])
            if (
                input_frame is None
                or input_frame.status is not CanvasPresentationStatus.READY
                or input_frame.material_kind != "image"
                or input_frame.sampleability
                is not CanvasPresentationSampleability.EXACT_IMAGE
                or tuple(input_frame.geometry) != (source.width, source.height)
                or input_frame.material_payload is None
            ):
                return self._failure(
                    spec,
                    CanvasPresentationStatus.UNAVAILABLE,
                    "display_transform_upstream_unavailable",
                    "Display transform input does not expose current exact image pixels.",
                )
            input_image = canvas_payload_to_qimage(
                input_frame.material_payload,
                input_frame.pixel_format,
            )
            transform_source = CanvasImageSource.from_qimage(
                input_image,
                context=source.context,
                source_ref=source.source_ref,
                frame_ref=source.frame_ref,
            )
        display = self._display_processor.apply(transform_source, transform)
        material_payload = (
            input_frame.material_payload if input_frame is not None else source.image
        )
        pixel_format = input_frame.pixel_format if input_frame is not None else "rgba8"
        material_space = (
            input_frame.material_space if input_frame is not None else "canvas_image"
        )
        material_revision = (
            input_frame.material_revision
            if input_frame is not None
            else spec.source_revision
        )
        return CanvasPresentationFrame(
            presentation_id=spec.presentation_id,
            kind=spec.kind,
            source_revision=spec.source_revision,
            context_revision=spec.context_revision,
            content_revision=spec.content_revision,
            material_payload=material_payload,
            material_kind="image",
            pixel_format=pixel_format,
            geometry=(source.width, source.height),
            material_space=material_space,
            material_revision=material_revision,
            display_payload=display,
            material_display_payload=display,
            sampleability=CanvasPresentationSampleability.EXACT_IMAGE,
            canvas_interaction_eligible=(
                input_frame.canvas_interaction_eligible
                if input_frame is not None
                else True
            ),
            provenance={
                **(dict(input_frame.provenance) if input_frame is not None else {}),
                **dict(spec.provenance),
                "display_transform": options,
                "display_transform_input_presentation_id": (
                    input_frame.presentation_id if input_frame is not None else "source"
                ),
            },
            execution_recipe=(
                input_frame.execution_recipe if input_frame is not None else {}
            ),
            execution_recipe_hash=(
                input_frame.execution_recipe_hash if input_frame is not None else ""
            ),
            applied_pipeline_revision=(
                input_frame.applied_pipeline_revision if input_frame is not None else 0
            ),
        )

    def _artifact_frame(
        self, spec, source, frame_lookup=None
    ) -> CanvasPresentationFrame:
        adapter_id = str(spec.provenance.get("adapter_id", "default"))
        adapter = self._artifact_adapters.get(adapter_id)
        if adapter is None:
            return self._failure(
                spec,
                CanvasPresentationStatus.UNAVAILABLE,
                "artifact_adapter_unavailable",
                f"Artifact adapter is unavailable: {adapter_id}",
            )
        material = adapter(spec)
        if material is None:
            return self._failure(
                spec,
                CanvasPresentationStatus.UNAVAILABLE,
                "artifact_unresolved",
                "Artifact descriptor could not be resolved.",
            )
        if (
            material.source_revision != spec.source_revision
            or material.context_revision != spec.context_revision
        ):
            return self._failure(
                spec,
                CanvasPresentationStatus.STALE,
                "artifact_revision_stale",
                "Artifact revisions do not match the canonical document.",
            )
        expected_material_revision = spec.provenance.get("material_revision")
        expected_artifact_revision = spec.provenance.get("artifact_revision")
        if (
            expected_material_revision is not None
            and int(expected_material_revision) != int(material.material_revision)
        ) or (
            expected_artifact_revision is not None
            and int(expected_artifact_revision) != int(material.artifact_revision)
        ):
            return self._failure(
                spec,
                CanvasPresentationStatus.STALE,
                "artifact_content_revision_stale",
                "Artifact material/content revision changed.",
            )
        if tuple(material.geometry) != (source.width, source.height):
            return self._failure(
                spec,
                CanvasPresentationStatus.INVALID,
                "artifact_geometry_unmapped",
                "ROI-sized or differently sized artifacts require an explicit mapping and composition contract.",
            )
        kind = str(material.material_kind).strip().lower()
        if (
            spec.kind
            in {
                CanvasPresentationKind.RASTER_ARTIFACT,
                CanvasPresentationKind.PROCESSED_RASTER,
            }
            and kind == "image"
        ):
            display = canvas_payload_to_qimage(
                material.payload,
                material.pixel_format,
            )
            material_display = display
            sampleability = CanvasPresentationSampleability.EXACT_IMAGE
        elif (
            spec.kind
            in {
                CanvasPresentationKind.MASK_OVERLAY,
                CanvasPresentationKind.PROCESSED_RASTER,
            }
            and kind == "mask"
        ):
            base_image = source.image
            if (
                spec.kind is CanvasPresentationKind.MASK_OVERLAY
                and spec.upstream_presentation_ids
            ):
                if len(spec.upstream_presentation_ids) != 1 or not callable(
                    frame_lookup
                ):
                    return self._failure(
                        spec,
                        CanvasPresentationStatus.INVALID,
                        "mask_overlay_upstream_invalid",
                        "Mask overlay requires exactly one resolvable image presentation.",
                    )
                upstream = frame_lookup(spec.upstream_presentation_ids[0])
                if (
                    upstream is None
                    or upstream.status is not CanvasPresentationStatus.READY
                    or str(upstream.material_kind) != "image"
                    or tuple(upstream.geometry) != tuple(material.geometry)
                ):
                    return self._failure(
                        spec,
                        CanvasPresentationStatus.UNAVAILABLE,
                        "mask_overlay_upstream_unavailable",
                        "The exact image presentation for this mask is unavailable.",
                    )
                base_image = upstream.display_payload
            display = self._compositor.overlay_mask(
                base_image,
                material.payload,
                color=tuple(spec.display_options.get("color", (255, 0, 255))),
                alpha=int(spec.display_options.get("alpha", 112)),
            )
            material_display = self._compositor.visualize_mask(material.payload)
            sampleability = CanvasPresentationSampleability.NOT_SAMPLEABLE
        else:
            code = (
                "artifact_not_image"
                if spec.kind is CanvasPresentationKind.RASTER_ARTIFACT
                else (
                    "artifact_not_mask"
                    if spec.kind is CanvasPresentationKind.MASK_OVERLAY
                    else "artifact_kind_mismatch"
                )
            )
            expected = (
                "mask"
                if spec.kind is CanvasPresentationKind.MASK_OVERLAY
                else (
                    "image"
                    if spec.kind is CanvasPresentationKind.RASTER_ARTIFACT
                    else "image or mask"
                )
            )
            return self._failure(
                spec,
                CanvasPresentationStatus.INVALID,
                code,
                f"{spec.kind.value} requires typed {expected} material; implicit casts are forbidden.",
            )
        explicitly_read_only = (
            str(spec.provenance.get("sampleability") or "").strip()
            == CanvasPresentationSampleability.NOT_SAMPLEABLE.value
        )
        mapped = str(spec.mapping_ref or "identity") != "identity" or str(
            spec.source_space or ""
        ) != str(spec.presentation_space or "")
        if explicitly_read_only or mapped:
            sampleability = CanvasPresentationSampleability.NOT_SAMPLEABLE
        return CanvasPresentationFrame(
            presentation_id=spec.presentation_id,
            kind=spec.kind,
            source_revision=spec.source_revision,
            context_revision=spec.context_revision,
            content_revision=spec.content_revision,
            material_payload=material.payload,
            material_kind=kind,
            pixel_format=material.pixel_format,
            geometry=tuple(material.geometry),
            material_space=material.space,
            material_revision=material.material_revision,
            display_payload=display,
            material_display_payload=material_display,
            sampleability=sampleability,
            canvas_interaction_eligible=(not explicitly_read_only and not mapped),
            provenance={
                **dict(spec.provenance),
                **dict(material.provenance),
                "artifact_ref": spec.artifact_ref,
                "artifact_revision": material.artifact_revision,
            },
            execution_recipe=material.execution_recipe,
            execution_recipe_hash=material.execution_recipe_hash,
            applied_pipeline_revision=material.applied_pipeline_revision,
        )

    def _pair_frame(self, spec, source, frame_lookup) -> CanvasPresentationFrame:
        if not callable(frame_lookup):
            return self._failure(
                spec,
                CanvasPresentationStatus.UNAVAILABLE,
                "pair_inputs_unavailable",
                "Pair-composite input resolver is unavailable.",
            )
        options = dict(spec.display_options)
        ids = tuple(options.get("presentation_ids", ()))
        if len(ids) != 2 or spec.presentation_id in ids:
            return self._failure(
                spec,
                CanvasPresentationStatus.INVALID,
                "pair_inputs_invalid",
                "Pair composite requires two distinct presentation ids.",
            )
        first, second = (frame_lookup(str(item)) for item in ids)
        if (
            first is None
            or second is None
            or first.status is not CanvasPresentationStatus.READY
            or second.status is not CanvasPresentationStatus.READY
        ):
            return self._failure(
                spec,
                CanvasPresentationStatus.UNAVAILABLE,
                "pair_inputs_unavailable",
                "One or both pair inputs are unavailable.",
            )
        if tuple(first.geometry) != tuple(second.geometry) or tuple(first.geometry) != (
            source.width,
            source.height,
        ):
            return self._failure(
                spec,
                CanvasPresentationStatus.INVALID,
                "pair_geometry_mismatch",
                "Pair inputs must share exact canonical geometry.",
            )
        display = self._compositor.compose_pair(
            first.display_payload,
            second.display_payload,
            mode=options.get("mode", "wipe"),
            amount=options.get("amount", 0.5),
        )
        return CanvasPresentationFrame(
            presentation_id=spec.presentation_id,
            kind=spec.kind,
            source_revision=spec.source_revision,
            context_revision=spec.context_revision,
            content_revision=spec.content_revision,
            material_kind="pair_composite",
            pixel_format="rgba8",
            geometry=(source.width, source.height),
            material_space="canvas_image",
            material_revision=max(first.material_revision, second.material_revision),
            display_payload=display,
            material_display_payload=display,
            display_layers=(first.display_payload, second.display_payload),
            sampleability=CanvasPresentationSampleability.NOT_SAMPLEABLE,
            canvas_interaction_eligible=True,
            provenance={
                **dict(spec.provenance),
                "pair": list(ids),
                "mode": options.get("mode", "wipe"),
                "diff_policy": "rgb_per_channel",
            },
        )

    @staticmethod
    def _failure(
        spec,
        status,
        code,
        message,
        *,
        interaction_eligible: bool = False,
    ) -> CanvasPresentationFrame:
        issue = CanvasPresentationIssue(code=code, message=message)
        return CanvasPresentationFrame(
            presentation_id=spec.presentation_id,
            kind=spec.kind,
            source_revision=spec.source_revision,
            context_revision=spec.context_revision,
            content_revision=spec.content_revision,
            status=status,
            issues=(issue,),
            canvas_interaction_eligible=bool(interaction_eligible),
            provenance=spec.provenance,
        )
