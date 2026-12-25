"""Source lineage shared by pointer creation, programmatic regions and copies."""


def source_properties(controller):
    source = getattr(controller, "image_source", None)
    if source is None:
        return {}
    context = source.context
    digest = str(context.source_image_sha256 or "")
    if not digest:
        digest = str(
            controller.data_manager.build_capture_context(base_image=source.image).get(
                "source_image_hash"
            )
            or ""
        )
    return {
        "geometry_source_ref": str(source.source_ref or context.source_image_ref or ""),
        "geometry_source_sha256": digest,
        "geometry_source_frame_ref": str(source.frame_ref or ""),
    }
