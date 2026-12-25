import json

from application_test_lab.reference_project import missing_referenced_files


def test_cv_reference_images_the_commit_lacks_come_from_the_source_tree(tmp_path):
    repository, source = tmp_path / "copy", tmp_path / "source"
    uri_digest, ref_digest, tracked = "a" * 64, "b" * 64, "c" * 64
    project = {
        "artifact_root": "session_artifacts",
        "elements": [{"cv_compute_binding": {"params": {"template_path": "screph-cv-reference:" + uri_digest}}},
                     {"assets": [{"ref": f"cv/reference_images/{ref_digest}.png"},
                                 {"ref": f"cv/reference_images/{tracked}.png"}]}],
    }
    for root in (repository, source):
        (root / "P").mkdir(parents=True)
        (root / "P" / "session.json").write_text(json.dumps(project), encoding="utf-8")
    images = source / "P" / "session_artifacts" / "cv" / "reference_images"
    images.mkdir(parents=True)
    for digest in (uri_digest, ref_digest, tracked):
        (images / f"{digest}.png").write_bytes(b"png")
    committed = repository / "P" / "session_artifacts" / "cv" / "reference_images"
    committed.mkdir(parents=True)
    (committed / f"{tracked}.png").write_bytes(b"png")

    assert missing_referenced_files(repository, "P/session.json", source) == [
        f"P/session_artifacts/cv/reference_images/{uri_digest}.png",
        f"P/session_artifacts/cv/reference_images/{ref_digest}.png",
    ]
