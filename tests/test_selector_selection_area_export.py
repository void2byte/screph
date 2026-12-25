from screen_selector.selector.persistence.result_export_service import ResultExportService


def test_result_export_adds_selection_area_summary():
    service = ResultExportService()
    elements = [
        {
            "id": "1",
            "element_type": "selection_area",
            "children_ids": ["2"],
            "properties": {
                "entity_kind": "selection_area",
                "source_mode": "geometry_only",
                "selection_area": {"automation": {"role": "toolbar"}},
            },
        },
        {
            "id": "2",
            "image_series": [{"image_path": "child.png"}],
        },
    ]

    exported = service._build_elements(
        elements,
        feature_ids_by_owner={"1": ["feat_1"]},
        cv_run_ids_by_owner={},
        cv_output_assets_by_run_kind={},
    )

    area = exported[0]
    assert area["source_mode"] == "geometry_only"
    assert area["selection_area"]["child_element_ids"] == ["2"]
    assert area["selection_area"]["owned_image_feature_ids"] == ["feat_1"]
    assert area["selection_area"]["child_image_series_count"] == 1
    assert area["selection_area"]["automation"]["role"] == "toolbar"
