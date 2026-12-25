"""Revocation, exact images and limits without a network/model dependency."""
from pathlib import Path
from types import SimpleNamespace
import hashlib
import pytest

from llm.core import LLMInvokeResponse, LLMProfile
from llm.plugin_vision_port import PluginVisionAdvicePort


@pytest.fixture
def setup(tmp_path):
    profile = LLMProfile("fixture", "Fixture", "direct", "vision-fixture")
    service = SimpleNamespace(resolve_profile_and_model=lambda **kw: (profile, profile.model))
    calls = []
    def invoke(request, *, profile_service):
        calls.append(request)
        assert profile_service is service
        assert Path(request.image_paths[0]).read_bytes() == b"image fixture"
        return LLMInvokeResponse("{}", profile.id, profile.model, image_sent=True)
    port = PluginVisionAdvicePort(service, lambda: None, invoke=invoke)
    image = tmp_path / "sample.png"
    image.write_bytes(b"image fixture")
    return port, calls, image


def session(port, path, **kwargs):
    return port.open_session(expected_selection=port.selection(), image_root=str(path.parent),
                             allow_images=True, **kwargs)


def advice(worker, path, **kwargs):
    return worker.advise(system_prompt="Inspect", user_prompt="Data",
                        images=[{"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}], **kwargs)


def test_exact_snapshot_and_attempt_budget(setup):
    port, calls, path = setup
    worker = session(port, path, max_calls=1)
    assert advice(worker, path)["image_sent"]
    assert calls[0].expected_profile.id == "fixture"
    assert calls[0].max_tokens is None
    assert calls[0].retry_count == 0 and not calls[0].allow_tool_calls_passthrough
    assert not Path(calls[0].image_paths[0]).exists()
    with pytest.raises(RuntimeError, match="call_limit"):
        advice(worker, path)
    assert len(calls) == 1


def test_revocation_and_cancellation_stop_dispatch(setup):
    port, calls, path = setup
    worker = session(port, path)
    with pytest.raises(RuntimeError, match="revoked"):
        advice(worker, path, cancel_requested=lambda: True)
    port.revoke()
    with pytest.raises(RuntimeError, match="revoked"):
        advice(worker, path)
    with pytest.raises(RuntimeError, match="revoked"):
        port.selection()
    assert not calls


def test_digest_scope_consent_and_selection_are_checked(setup, tmp_path):
    port, calls, path = setup
    worker = session(port, path)
    with pytest.raises(ValueError, match="image_changed"):
        worker.advise(system_prompt="a", user_prompt="b", images=[{"path":str(path),"sha256":"0"*64}])
    other = tmp_path / "folder"
    other.mkdir()
    scoped = port.open_session(expected_selection=port.selection(), image_root=str(other),allow_images=True)
    with pytest.raises(ValueError, match="image_scope"):
        advice(scoped, path)
    with pytest.raises(ValueError, match="consent"):
        port.open_session(expected_selection=port.selection(), image_root=str(other),allow_images=False)
    with pytest.raises(RuntimeError, match="selection_changed"):
        port.open_session(expected_selection={},image_root=str(other),allow_images=True)
    assert not calls


def test_no_result_after_revocation_during_transport(setup):
    port, _, path = setup
    worker = session(port,path)
    def invoke(request, **kwargs):
        port.revoke()
        assert request.cancel_requested()
        return LLMInvokeResponse("{}","fixture","vision-fixture",image_sent=True)
    worker._invoke = invoke
    with pytest.raises(RuntimeError,match="revoked"):
        advice(worker,path)
