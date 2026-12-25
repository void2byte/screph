"""Sequence input pair publication into the central Canvas workspace."""

from __future__ import annotations

import json

import numpy as np

from screen_selector.selector.application.canvas.presentations.evidence_launcher import (open_canvas_evidence_comparison)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasArtifactMaterial,
    CanvasPresentationKind,
    CanvasPresentationSpec,
)
from screph_process.messages import translate


class SequenceCanvasDualViewPresenter:
    """Show the current Sequence anchor beside one exact context frame."""

    PRESENTATION_ID = "sequence-input-context-frame"
    ARTIFACT_REF = "sequence:input:context-frame"
    EVIDENCE_PLUGIN_ID = "sequence_input_pair"

    def __init__(
        self,
        *,
        source_service,
        presentation_controller,
        open_canvas_comparison,
    ) -> None:
        self._source_service = source_service
        self._controller = presentation_controller
        self._open_comparison = open_canvas_comparison

    def show(
        self,
        *,
        frames: tuple[int, int],
        anchor_frame: int,
        timeline_id: str,
        timeline_revision: int,
    ) -> tuple[str, ...]:
        first_frame, second_frame = (int(value) for value in frames)
        anchor = int(anchor_frame)
        if first_frame >= second_frame or anchor not in frames:
            raise ValueError(
                "Sequence dual view requires an ordered pair containing the anchor."
            )
        context_frame = second_frame if anchor == first_frame else first_frame
        packet = self._source_service.build_live_packet(
            context_frame,
            0,
            color_space="RGB",
        )
        if not packet.has_image:
            raise RuntimeError(translate(
                "SelectorMessages",
                "Кадр {context_frame} недоступен для двойного экрана.",
            ).format(context_frame=context_frame))
        placement = packet.timeline_placement
        if placement is not None and (
            placement.timeline_id != str(timeline_id)
            or placement.timeline_revision != int(timeline_revision)
            or placement.timeline_frame_index != context_frame
        ):
            raise RuntimeError(
                translate(
                    "SelectorMessages",
                    "Таймлайн изменился во время подготовки двойного экрана.",
                )
            )

        source_spec = self._source_spec()
        pixels = np.asarray(packet.image)
        if pixels.ndim == 3 and pixels.shape[2] == 3:
            if str(packet.color_space or "").upper() == "BGR":
                pixels = pixels[:, :, ::-1]
            pixel_format = "rgb8"
        elif pixels.ndim == 2:
            pixel_format = "gray8"
        else:
            raise RuntimeError(translate(
                "SelectorMessages",
                "Формат контекстного кадра не поддерживается Canvas.",
            ))
        pixels = np.ascontiguousarray(pixels)
        content_revision = max(
            1,
            (int(timeline_revision) + 1) * 1_000_000 + context_frame,
        )
        frame_ref = json.dumps(
            packet.source_frame_ref.to_dict(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        context_spec = CanvasPresentationSpec(
            presentation_id=self.PRESENTATION_ID,
            kind=CanvasPresentationKind.RASTER_ARTIFACT,
            label=translate(
                "SelectorMessages",
                "Кадр последовательности {context_frame}",
            ).format(context_frame=context_frame),
            canonical_source_ref=source_spec.canonical_source_ref,
            source_revision=source_spec.source_revision,
            context_revision=source_spec.context_revision,
            frame_ref=frame_ref,
            artifact_ref=self.ARTIFACT_REF,
            content_revision=content_revision,
            source_space="frame_px",
            presentation_space="frame_px",
            mapping_ref=f"sequence_timeline_frame:{timeline_id}:{timeline_revision}",
            provenance={
                "adapter_id": "default",
                "producer": "sequence_dual_view",
                "evidence_plugin_id": self.EVIDENCE_PLUGIN_ID,
                "timeline_id": str(timeline_id),
                "timeline_revision": int(timeline_revision),
                "timeline_frame_index": context_frame,
                "sampleability": "not_sampleable",
                "read_only": True,
            },
        )
        material = CanvasArtifactMaterial(
            payload=pixels,
            material_kind="image",
            pixel_format=pixel_format,
            geometry=(int(pixels.shape[1]), int(pixels.shape[0])),
            space="frame_px",
            material_revision=content_revision,
            artifact_revision=content_revision,
            source_revision=source_spec.source_revision,
            context_revision=source_spec.context_revision,
            provenance={
                "timeline_id": str(timeline_id),
                "timeline_revision": int(timeline_revision),
                "timeline_frame_index": context_frame,
            },
        )
        # Keep the canonical anchor in the primary pane so Canvas tools and
        # the Sequence overlay remain immediately available.
        presentation_ids = (
            source_spec.presentation_id,
            context_spec.presentation_id,
        )
        return open_canvas_evidence_comparison(
            specs=(source_spec, context_spec),
            materials={self.ARTIFACT_REF: material},
            presentation_ids=presentation_ids,
            presentation_controller=self._controller,
            open_canvas_comparison=self._open_comparison,
            layout="split_vertical",
            evidence_plugin_id=self.EVIDENCE_PLUGIN_ID,
        )

    def restore(self) -> tuple[str, ...]:
        source_spec = self._source_spec()
        return open_canvas_evidence_comparison(
            specs=(source_spec,),
            materials={},
            presentation_ids=(source_spec.presentation_id,),
            presentation_controller=self._controller,
            open_canvas_comparison=self._open_comparison,
            layout="single",
            evidence_plugin_id=self.EVIDENCE_PLUGIN_ID,
        )

    def _source_spec(self) -> CanvasPresentationSpec:
        source_id = str(
            getattr(self._controller, "SOURCE_PRESENTATION_ID", "source")
            or "source"
        )
        source_spec = self._controller.spec(source_id)
        if source_spec is None:
            raise RuntimeError(translate(
                "SelectorMessages",
                "Исходное изображение Canvas недоступно.",
            ))
        return source_spec


__all__ = ["SequenceCanvasDualViewPresenter"]
