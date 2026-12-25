"""Git version control of Selector projects: identity merge, renumbering, resolve flow."""
from copy import deepcopy
import json
import shutil
import subprocess

import pytest

from screen_selector.selector.persistence.project_vcs.branch_merge import (
    BranchMergeError, layout_timeline, merge_project_branches,
)
from screen_selector.selector.persistence.project_vcs.render import render_project
from screen_selector.selector.persistence.project_vcs import repository as repo_mod


def element(id_, uuid, name, parent=None, children=(), x=0):
    return {"id": id_, "uuid_val": uuid, "display_id": id_, "name": name, "parent_id": parent,
            "children_ids": list(children), "geometry": {"bbox": {"x": x, "y": 0, "w": 10, "h": 10}},
            "properties": {}}


def edge(id_, parent, child):
    return {"id": id_, "edge_type": "hierarchy", "source": {"kind": "element", "id": parent},
            "target": {"kind": "element", "id": child}}


def clip(cid, count=1):
    return {"clip_id": cid, "asset_id": "a" + cid, "source_index": 0, "start_frame": 0, "end_frame": 0,
            "frame_count": count}


def timeline(*clip_ids):
    state = {"json_role": "capture_timeline_state", "schema_version": 4, "timeline_id": "t1",
             "timeline_revision": 3, "current_frame": 0, "kind": "media", "recorded": None,
             "sources": [{"clip_id": c, "path": f"{c}.png"} for c in clip_ids],
             "clips": [], "clip_groups": []}
    for index, cid in enumerate(clip_ids):
        state["clips"].append(dict(clip(cid), source_index=index))
    return layout_timeline(state)


@pytest.fixture
def base():
    return {"json_role": "canonical_project", "schema_version": "0.3.0", "artifact_root": "a",
            "project_info": {"project_id": "p1", "annotation_timestamp": "t0"},
            "capture_context": {"frame": 1},
            "gui_elements": [element("1", "u1", "root", children=["2"]), element("2", "u2", "panel", parent="1")],
            "edges": [edge("e12", "1", "2")], "source_images": [], "image_features": [],
            "markup_groups": [], "feature_matches": [],
            "canvas_object_state": {"hidden_ids": {"element": []}, "locked_objects": []}}


def add_child(doc, id_, uuid, name, parent):
    doc["gui_elements"].append(element(id_, uuid, name, parent=parent))
    next(e for e in doc["gui_elements"] if e["id"] == parent)["children_ids"].append(id_)
    doc["edges"].append(edge(f"e{uuid}", parent, id_))


def test_elements_created_on_both_branches_get_distinct_ids(base):
    ours, theirs = deepcopy(base), deepcopy(base)
    add_child(ours, "3", "uo", "ours.button", "2")
    add_child(theirs, "3", "ut", "theirs.button", "1")
    theirs["canvas_object_state"]["hidden_ids"]["element"] = ["3"]
    outcome = merge_project_branches(base, ours, theirs)
    assert outcome.ok, outcome.report
    by_name = {e["name"]: e for e in outcome.payload["gui_elements"]}
    assert by_name["ours.button"]["id"] == "3" and by_name["theirs.button"]["id"] == "4"
    assert by_name["theirs.button"]["display_id"] == "4"
    assert by_name["root"]["children_ids"] == ["2", "4"] and by_name["panel"]["children_ids"] == ["3"]
    assert {(e["source"]["id"], e["target"]["id"]) for e in outcome.payload["edges"]} == {
        ("1", "2"), ("2", "3"), ("1", "4")}
    assert outcome.payload["canvas_object_state"]["hidden_ids"]["element"] == ["4"]
    assert outcome.report["renumbered"] == {"3": "4"}
    assert outcome.report["added"]["gui_elements"] == ["4 theirs.button"]


def test_source_usage_follows_uuid_and_preserves_a_removed_membership(base):
    base['source_images'] = [{'id': 'shared', 'created_at': 'base',
                              'used_by': {'element_ids': ['2', 'historic'], 'region_ids': ['3']}}]
    ours, theirs = deepcopy(base), deepcopy(base)
    add_child(ours, '3', 'uo', 'ours.button', '2')
    add_child(theirs, '3', 'ut', 'theirs.button', '1')
    ours['source_images'][0]['used_by']['element_ids'] = ['historic', '3']
    theirs['source_images'][0]['used_by']['element_ids'].append('3')
    theirs['source_images'].append({'id': 'new', 'used_by': {'element_ids': ['3']}})
    merged = merge_project_branches(base, ours, theirs)
    assert merged.ok and merged.report['renumbered'] == {'3': '4'}
    shared, new = merged.payload['source_images']
    assert shared['used_by'] == {'element_ids': ['historic', '3', '4'], 'region_ids': ['3']}
    assert new['used_by'] == {'element_ids': ['4']}
    assert merged.report['changed']['source_images'] == ['shared']
    assert theirs['source_images'][0]['used_by']['element_ids'] == ['2', 'historic', '3']

    ours['source_images'][0]['created_at'] = 'ours'
    theirs['source_images'][0]['created_at'] = 'theirs'
    for choice in ('ours', 'theirs'):
        merged = merge_project_branches(base, ours, theirs, resolutions={'source_image shared': choice})
        shared = merged.payload['source_images'][0]
        assert merged.ok and shared['created_at'] == choice
        assert shared['used_by']['element_ids'] == ['historic', '3', '4']


def test_source_usage_keeps_concurrent_addition_when_other_branch_clears_list(base):
    base['source_images'] = [{'id': 'shared', 'used_by': {'element_ids': ['2']}}]
    ours, theirs = deepcopy(base), deepcopy(base)
    ours['source_images'][0]['used_by'] = {}
    add_child(theirs, '3', 'ut', 'theirs.button', '1')
    theirs['source_images'][0]['used_by']['element_ids'].append('3')
    merged = merge_project_branches(base, ours, theirs)
    assert merged.ok and merged.payload['source_images'][0]['used_by'] == {'element_ids': ['3']}


def test_overlapping_change_is_a_conflict_until_a_side_is_chosen(base):
    ours, theirs = deepcopy(base), deepcopy(base)
    ours["gui_elements"][1]["geometry"]["bbox"]["x"] = 5
    theirs["gui_elements"][1]["geometry"]["bbox"]["x"] = 7
    theirs["gui_elements"][1]["properties"]["note"] = "theirs"  # another field merges cleanly
    outcome = merge_project_branches(base, ours, theirs)
    assert [c.subject for c in outcome.conflicts] == ["element 2"]
    assert outcome.conflicts[0].path == "geometry.bbox.x"
    chosen = merge_project_branches(base, ours, theirs, resolutions={"element 2": "theirs"})
    assert chosen.ok and chosen.payload["gui_elements"][1]["geometry"]["bbox"]["x"] == 7
    combined_ours = deepcopy(ours)
    combined_ours["gui_elements"][1]["geometry"]["bbox"]["x"] = 7
    combined = merge_project_branches(base, combined_ours, theirs)
    assert combined.ok and combined.payload["gui_elements"][1]["properties"]["note"] == "theirs"


def test_save_state_keeps_ours_and_deleted_parent_blocks(base):
    ours, theirs = deepcopy(base), deepcopy(base)
    ours["project_info"]["annotation_timestamp"], theirs["project_info"]["annotation_timestamp"] = "to", "tt"
    ours["capture_context"]["frame"], theirs["capture_context"]["frame"] = 2, 3
    outcome = merge_project_branches(base, ours, theirs)
    assert outcome.ok and outcome.payload["capture_context"]["frame"] == 2
    assert set(outcome.report["kept_ours"]) == {"project_info.annotation_timestamp", "capture_context.frame"}
    # ours deletes the panel, theirs adds a child under it
    ours = deepcopy(base)
    ours["gui_elements"] = [element("1", "u1", "root")]
    ours["edges"] = []
    theirs = deepcopy(base)
    add_child(theirs, "3", "ut", "theirs.button", "2")
    blocked = merge_project_branches(base, ours, theirs)
    assert {c.kind for c in blocked.conflicts} == {"changed_deleted"}
    with pytest.raises(BranchMergeError):
        merge_project_branches(base, ours, dict(theirs, project_info={"project_id": "other"}))


def test_timeline_clips_from_both_branches_are_laid_out_again(base):
    ours_tl, theirs_tl = timeline("c1", "c2"), timeline("c1", "c3")
    outcome = merge_project_branches(base, base, base, timelines=(timeline("c1"), ours_tl, theirs_tl))
    state = outcome.timeline
    assert [c["clip_id"] for c in state["clips"]] == ["c1", "c2", "c3"]
    assert [(c["source_index"], c["start_frame"]) for c in state["clips"]] == [(0, 0), (1, 1), (2, 2)]
    assert state["frame_count"] == 3 and state["timeline_revision"] == 4
    assert layout_timeline(deepcopy(ours_tl)) == ours_tl  # layout is stable on unchanged input
    theirs_only = dict(timeline("c1", "c3"), timeline_revision=9)
    kept = merge_project_branches(base, base, base, timelines=(timeline("c1"), timeline("c1"), theirs_only))
    assert kept.timeline["timeline_revision"] == 9  # theirs layout won: its revision stays


def test_render_names_each_element_and_field(base):
    text = render_project(base)
    assert 'element 2 "panel"' in text and "  geometry.bbox.x: 0" in text
    assert "edge e12 hierarchy element:1 -> element:2" in text


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_resolve_after_git_merge_writes_identity_merge(tmp_path, base, monkeypatch):
    project = tmp_path / "proj" / "SCREPH_SOURCE_PROJECT"
    project.mkdir(parents=True)
    (project / "SOURCE_PROJECT.json").write_text(json.dumps({"project_file": "p.json"}), encoding="utf-8")
    canonical = project / "p.json"
    canonical.write_bytes(repo_mod.serialize_canonical(base))
    timeline_file = project / "p.timeline-state.json"

    def write_timeline(frame):
        state = dict(timeline("c1", "c2", "c3"), current_frame=frame)
        timeline_file.write_bytes(json.dumps(state, indent=2).replace("\n", "\r\n").encode("utf-8"))
    write_timeline(0)
    (tmp_path / "proj" / "PROJECT.md").write_text("generated", encoding="utf-8")
    repo_mod.setup_repository(tmp_path / "proj", textconv_command="cat")
    root = tmp_path / "proj"

    def git(*args):
        return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True).stdout
    git("-c", "user.name=t", "-c", "user.email=t@t", "add", "-A")
    assert "PROJECT.md" not in git("status", "--porcelain", "--ignored=no")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    git("checkout", "-qb", "laptop")
    theirs = deepcopy(base)
    add_child(theirs, "3", "ut", "theirs.button", "1")
    canonical.write_bytes(repo_mod.serialize_canonical(theirs))
    write_timeline(1)
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "laptop")
    git("checkout", "-q", "main")
    ours = deepcopy(base)
    add_child(ours, "3", "uo", "ours.button", "2")
    canonical.write_bytes(repo_mod.serialize_canonical(ours))
    write_timeline(2)
    ours_timeline = timeline_file.read_bytes()
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "main")
    merge = subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t",
                            "merge", "laptop"], capture_output=True, text=True)
    assert merge.returncode != 0 and canonical.read_bytes() == repo_mod.serialize_canonical(ours)
    report = repo_mod.resolve_merge(root, validate=False)
    assert report["written"] and report["projects"][0]["renumbered"] == {"3": "4"}
    merged = json.loads(canonical.read_text(encoding="utf-8"))
    assert sorted(e["name"] for e in merged["gui_elements"]) == ["ours.button", "panel", "root", "theirs.button"]
    assert canonical.read_bytes() == repo_mod.serialize_canonical(merged)  # Screph byte format
    # Timeline: stored relative paths and line endings unchanged; only Save state differed.
    assert timeline_file.read_bytes() == ours_timeline


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_commit_waits_for_save_and_requires_named_material(tmp_path, base):
    root = tmp_path / "proj"
    source = root / "SCREPH_SOURCE_PROJECT"
    (source / "p_artifacts").mkdir(parents=True)
    (source / "SOURCE_PROJECT.json").write_text(json.dumps({"project_file": "p.json"}), encoding="utf-8")
    (source / "p_artifacts" / "frame.png").write_bytes(b"png")
    doc = dict(base, source_images=[{"id": "s1", "path": "p_artifacts/frame.png"}])
    (source / "p.json").write_bytes(repo_mod.serialize_canonical(doc))
    repo_mod.setup_repository(root, textconv_command="cat")
    for key, value in (("user.name", "t"), ("user.email", "t@t")):
        subprocess.run(["git", "-C", str(root), "config", key, value], check=True)
    staging = source / "p_artifacts.__staging"
    staging.mkdir()
    now = [0.0]

    def sleep(seconds):  # a Save is running until the clock passes 3 s
        now[0] += seconds
        if now[0] > 3 and staging.exists():
            staging.rmdir()
    result = repo_mod.commit_project(root, "first", sleep=sleep, clock=lambda: now[0])
    assert result["committed"] and now[0] > 3
    listed = subprocess.run(["git", "-C", str(root), "ls-files"], capture_output=True, text=True).stdout
    assert "SCREPH_SOURCE_PROJECT/p_artifacts/frame.png" in listed
    # A material that exists on disk but is ignored from the stage is refused.
    (source / "p_artifacts" / "late.png").write_bytes(b"png")
    (root / ".git" / "info" / "exclude").write_text("late.png\n", encoding="utf-8")
    doc["source_images"].append({"id": "s2", "path": "p_artifacts/late.png"})
    (source / "p.json").write_bytes(repo_mod.serialize_canonical(doc))
    with pytest.raises(repo_mod.ProjectRepositoryError, match="not staged"):
        repo_mod.commit_project(root, "second", sleep=sleep, clock=lambda: now[0])
