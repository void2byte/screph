from ide_interaction.agent_handoff_v2.project_file_policy import all_project_file_policy
"""Run the actual Python and compiled bridge consumers on the same bytes."""

import base64
import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
from ide_interaction.agent_handoff_v2.adapters import load_and_validate_delivery_bundle
from ide_interaction.agent_handoff_v2.control_store import ControlStore
from ide_interaction.agent_handoff_v2.errors import InvalidContractError
from ide_interaction.agent_handoff_v2.readable_documents import render_json_markdown

BRIDGE = (
    Path(__file__).resolve().parents[1]
    / "ide_interaction/codex_vscode/codex_vscode_bridge_extension/out"
)


def _node(script, payload):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for the bridge consumer check")
    result = subprocess.run(
        [node, "-e", script],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        timeout=30,
        check=True,
    )
    return json.loads(result.stdout)


@pytest.mark.parametrize(
    "raw",
    [
        b'{"values":[null,0,false,"",{},[],1.00,9007199254740993,1e-400,-0]}',
        '{"2":"二","1":"one","text":"a\\nb [c] <tag>","empty":"\\u0085","keep":"\\ufeff"}'.encode(),
        b'{"a":1,"b":2,"a":3}',
        b'"\\ud800"',
        b'{"bad":NaN}',
        b"\xef\xbb\xbf{}",
    ],
)
def test_readable_renderers_preserve_the_same_values_and_reject_invalid_unicode(raw):
    try:
        expected = {
            "bytes": base64.b64encode(
                render_json_markdown(
                    raw,
                    source_ref="canonical.json",
                    title_key="canonical.json",
                    max_bytes=16 * 1024 * 1024,
                )
            ).decode()
        }
    except (InvalidContractError, UnicodeError):
        expected = {"invalid": True}
    actual = _node(
        """
const fs = require('fs'); const p = JSON.parse(fs.readFileSync(0, 'utf8'));
const {renderJsonMarkdown} = require(p.module);
try { console.log(JSON.stringify({bytes: renderJsonMarkdown(Buffer.from(p.bytes, 'base64'), 'canonical.json', 'canonical.json').toString('base64')})); }
catch (_) { console.log(JSON.stringify({invalid: true})); }
""",
        {
            "module": str(BRIDGE / "readableDocuments.js"),
            "bytes": base64.b64encode(raw).decode(),
        },
    )
    assert actual == expected


@pytest.mark.parametrize(
    "damage", [None, "missing_copy", "edited_copy", "duplicate_id", "invalid_necessity"]
)
def test_both_bundle_consumers_reject_incomplete_or_forged_readable_documents(
    tmp_path, damage
):
    project = tmp_path / "project.json"
    from test_agent_handoff_v2 import _canonical_payload

    project.write_text(json.dumps(_canonical_payload()), "utf-8")
    preparation = prepare_agent_handoff(
        project_file_policy=all_project_file_policy(),
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="codex_vscode_manual_bridge",
        objective="Read project",
        control_store=ControlStore(tmp_path / "control.sqlite3"),
    )
    bundle = preparation.bundle
    transport = json.loads(bundle.transport_path.read_bytes())
    readable = next(
        item
        for item in transport["resources"]
        if item["semantic_role"] == "human_readable_document"
    )
    if damage == "missing_copy":
        transport["resources"].remove(readable)
    elif damage == "edited_copy":
        raw = b"An unrelated readable document\n"
        (bundle.root / readable["path_ref"]).write_bytes(raw)
        readable.update(
            size_bytes=len(raw),
            sha256_bytes="sha256:" + hashlib.sha256(raw).hexdigest(),
        )
    elif damage == "duplicate_id":
        transport["resources"].append(dict(readable))
    elif damage == "invalid_necessity":
        readable["necessity"] = "unknown"
    bundle.transport_path.write_text(json.dumps(transport), "utf-8")
    request = tmp_path / "codex_artifacts/requests/probe.json"
    request.parent.mkdir(parents=True)
    request.write_text("{}", "utf-8")
    metadata = {
        key: transport[key]
        for key in (
            "delivery_id",
            "task_id",
            "task_sha256_bytes",
            "generation_id",
            "manifest_sha256_bytes",
        )
    }
    metadata.update(
        workspace=str(tmp_path),
        request_path=str(request),
        bundle_path=str(bundle.transport_path),
        adapter_profile_id=transport["adapter_profile"]["id"],
        adapter_profile_version=transport["adapter_profile"]["version"],
        maximum_state=transport["adapter_profile"]["maximum_state"],
        projection_strategy_id=transport["projection_strategy"]["id"],
        projection_strategy_version=transport["projection_strategy"]["version"],
        attachments=[],
    )
    for ref in transport["startup_attachment_refs"]:
        path = bundle.root / ref
        raw = path.read_bytes()
        metadata["attachments"].append(
            dict(
                path=str(path),
                resource_id=ref,
                size_bytes=len(raw),
                sha256=hashlib.sha256(raw).hexdigest(),
            )
        )
    result = _node(
        """
const fs = require('fs'); const p = JSON.parse(fs.readFileSync(0, 'utf8'));
const Module = require('module'); const original = Module._load;
Module._load = function(id, ...args) {
  if (id === 'vscode') return { window: {createOutputChannel: () => ({appendLine(){}})}, workspace: {workspaceFolders: [{uri: {fsPath: p.handoff.workspace}}]} };
  return original.call(this, id, ...args);
};
require(p.module).validateAgentHandoffV2Bundle(p.handoff).then(
  () => console.log(JSON.stringify({valid: true})),
  (error) => console.log(JSON.stringify({valid: false, message: String(error)})),
);
""",
        {"module": str(BRIDGE / "extension.js"), "handoff": metadata},
    )
    if damage is None:
        load_and_validate_delivery_bundle(
            transport_path=bundle.transport_path, workspace=tmp_path
        )
        assert result["valid"], result
    else:
        with pytest.raises(InvalidContractError):
            load_and_validate_delivery_bundle(
                transport_path=bundle.transport_path, workspace=tmp_path
            )
        assert not result["valid"], result
