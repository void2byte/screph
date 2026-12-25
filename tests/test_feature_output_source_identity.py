from screen_selector.selector.domain.features import FeatureGeometry, FeatureKind, ImagePrimitiveFeature
from screen_selector.selector.persistence.feature_output_projection_builder import FeatureOutputProjectionBuilder
from screen_selector.selector.persistence.serializers import image_primitive_feature_to_dict


def test_feature_preview_preserves_own_source_when_another_frame_is_displayed():
    feature = ImagePrimitiveFeature(
        id="foreign-frame", kind=FeatureKind.PATTERN,
        geometry=FeatureGeometry(bbox={"x": 11, "y": 14, "w": 2, "h": 12},
                                 source_revision="a" * 64, source_size=(50, 42)),
        source={"source_image_id": "own-image", "source_image_sha256": "b" * 64,
                "source_image_ref": "own.png"},
    )
    original = image_primitive_feature_to_dict(feature)
    projection = FeatureOutputProjectionBuilder.build_for_feature(feature, capture_context={
        "source_image_hash": "c" * 64, "raw_size_px": {"w": 1282, "h": 915},
    })
    assert projection["geometry"]["source"] == original["geometry"]["source"]
    assert projection["geometry"]["bbox"] == original["geometry"]["bbox"]
    assert projection["source"] == original["source"]
    assert image_primitive_feature_to_dict(feature) == original
