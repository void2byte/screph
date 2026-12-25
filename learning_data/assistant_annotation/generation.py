"""Import reviewed synthetic images as ordinary, still-unlabeled draft samples."""

from dataclasses import dataclass
from uuid import uuid4

from ..image_draft import ImageSampleImport, MediaSourceKind
from ..source_evidence import encode_source_evidence_link


@dataclass(frozen=True)
class GeneratedCandidate:
    candidate_id: str
    path: str
    width: int
    height: int
    content_sha256: str
    profile_id: str
    model_id: str
    request_id: str


def prepare_generated_import(artifacts, candidates, *, job_id, prompt_sha256):
    candidates = tuple(candidates)
    if (
        not candidates
        or len(candidates) > 100
        or len({c.candidate_id for c in candidates}) != len(candidates)
    ):
        raise ValueError("Select distinct generated images")
    if len({c.content_sha256 for c in candidates}) != len(candidates):
        raise ValueError("Selected generated images contain duplicate content")
    samples = []
    group = "synthetic:" + job_id
    for candidate in candidates:
        sample_id = "sample:" + uuid4().hex
        image = artifacts.write_file(
            f"synthetic/{job_id}/{candidate.candidate_id}.png",
            candidate.path,
            expected_source_digest=candidate.content_sha256,
            max_bytes=24 * 1024 * 1024,
            media_type="image/png",
            file_ext="png",
            producer="learning_data.assistant_generation",
        )
        evidence = artifacts.write_json(
            f"synthetic/{job_id}/{candidate.candidate_id}.json",
            {
                "format": "screph.synthetic-image.v1",
                "entry": {
                    "entry_id": sample_id,
                    "width": candidate.width,
                    "height": candidate.height,
                    "split_group_id": group,
                    "image_ref": image.artifact_ref,
                    "content_sha256": image.content_sha256,
                },
                "provenance": {
                    "route": "assistant_image_generation",
                    "representation": "synthetic_full_image",
                    "synthetic": True,
                    "profile_id": candidate.profile_id,
                    "model_id": candidate.model_id,
                    "provider_request_id": candidate.request_id,
                    "prompt_sha256": prompt_sha256,
                    "labels": "unannotated",
                },
            },
            producer="learning_data.assistant_generation",
        )
        samples.append(
            ImageSampleImport(
                sample_id,
                image,
                candidate.width,
                candidate.height,
                "synthetic-image.png",
                MediaSourceKind.IMPORT,
                encode_source_evidence_link(
                    evidence.artifact_ref, evidence.content_sha256, sample_id, group
                ),
            )
        )
    return tuple(samples)


def commit_generated_import(store, samples, *, draft_id, revision):
    if store is None or not samples:
        raise ValueError("An editable destination and images are required")
    with store.atomic_write():
        if store.draft_id != draft_id or store.revision != revision:
            raise ValueError("The destination dataset changed")
        if store.existing_media_digests(s.artifact.content_sha256 for s in samples):
            raise ValueError(
                "Selected generated images duplicate existing dataset content"
            )
        store.add_samples(samples, expected_revision=revision)
        for expected in samples:
            actual = store.get_sample(expected.sample_id)
            if (
                actual.content_sha256 != expected.artifact.content_sha256
                or actual.source_ref != expected.source_ref
                or (actual.width, actual.height) != (expected.width, expected.height)
            ):
                raise ValueError(
                    "Imported synthetic image does not match its reviewed source"
                )
    return tuple(item.sample_id for item in samples)
