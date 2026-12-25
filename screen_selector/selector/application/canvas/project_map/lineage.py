"""Project trusted owner records without running tracking or training."""

from __future__ import annotations

from hashlib import sha256
import json

from screen_selector.selector.application.authoring.frame_scope import parse_source_frame_ref

from .model import Link, Node, ObservationTarget, Ref
from .timeline import frame_key


def add_tracks(graph, snapshot, elements, check_cancelled):
    for track in snapshot.tracks:
        check_cancelled()
        key = graph.add(Ref("track", track.track_id), track.label, "current")
        lineage = track.identity_lineage
        if lineage:
            for origin in lineage.source_track_ids:
                if origin != key.id:
                    parent = Ref("track", origin)
                    if parent not in graph.nodes:
                        graph.add(parent, state="historical")
                    graph.link("track_origin", key, parent, lineage.operation)
        confirmed = []
        for observation in track.observations:
            check_cancelled()
            source = observation.source_frame_ref
            if source.source_frame_ordinal is None:
                graph.issues.add("unresolved_observation")
                continue
            frame = graph.add(frame_key(source))
            # The full source reference, including optional timing, identifies the command target.
            identifier = sha256(json.dumps(source.to_dict(), sort_keys=True).encode()).hexdigest()
            ref = Ref("observation", identifier, key.id)
            membership = observation.element_membership
            state = observation.source
            target = ObservationTarget(key.id, source, snapshot.revision,
                                       observation.source, observation.state,
                                       membership.element_id if membership else "",
                                       membership.element_uuid if membership else "")
            if membership:
                item = elements.get(membership.element_id)
                if item and observation.matches_element(
                        item.id, item.uuid_val, parse_source_frame_ref(item.properties.get("geometry_source_frame_ref"))):
                    state = "confirmed"
                    confirmed.append((source.asset_id, source.asset_revision_id, source.source_frame_ordinal, frame))
                else:
                    state = "orphaned"
                    graph.issues.add("orphaned_membership")
            graph.nodes[ref] = Node(ref, state=state, observation=target)
            graph.link("track_observation", key, ref)
            graph.link("observed_on", ref, frame)
            if state == "confirmed":
                graph.link("confirmed_member", Ref("element", target.element_id), ref)
        # A deterministic witness chain, not a temporal ordering across distinct assets.
        confirmed.sort()
        for i in range(1, len(confirmed)):
            left, right = confirmed[i - 1][-1], confirmed[i][-1]
            if left != right:
                graph.links.append(Link("same_track", left, right, key.id, reason="confirmed_member"))


def add_training(graph, lineage, check_cancelled):
    graph.issues.update(lineage.issues)
    versions = {}
    for version in lineage.versions:
        check_cancelled()
        dataset = graph.add(Ref("dataset", version.dataset_id))
        ref = graph.add(Ref("dataset_version", version.version_digest, dataset.id), version.version_id)
        versions[version.version_ref, version.version_digest] = ref
        graph.link("version_of", ref, dataset, str(version.draft_revision))
    for member in lineage.memberships:
        check_cancelled()
        version = versions[member.version_ref, member.version_digest]
        ref = (Ref("annotation", member.annotation_id, member.dataset_id) if member.annotation_id
               else Ref("sample", member.sample_id, member.dataset_id))
        if version.scope != member.dataset_id or ref not in graph.nodes:
            graph.issues.add("unresolved_training_member")
            continue
        graph.links.append(Link(member.role, ref, version, member.element_id,
                                revisions=(member.materialized_revision, member.receipt_annotation_revision,
                                           member.annotation_revision)))
    runs = {}
    for run in lineage.runs:
        check_cancelled()
        version = versions[run.version_ref, run.version_digest]
        ref = graph.add(Ref("training_run", run.run_id, version.id), state=run.state)
        runs[run.run_id, run.version_ref, run.version_digest] = ref
        graph.link("run_version", ref, version)
    for model in lineage.models:
        check_cancelled()
        version = versions[model.version_ref, model.version_digest]
        run = runs[model.run_id, model.version_ref, model.version_digest]
        ref = graph.add(Ref("trained_model", model.model_id, version.scope), model.name,
                        "active" if model.is_active else "published")
        graph.link("published_model", run, ref)
        if model.is_active:
            logical = graph.add(Ref("dataset_model", version.scope))
            graph.link("model_for", logical, Ref("dataset", version.scope))
            graph.link("active_model", logical, ref)
