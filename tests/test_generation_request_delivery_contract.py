from __future__ import annotations

import inspect

import pytest


@pytest.mark.parametrize(
    "backend_type",
    [
        pytest.param(
            "ide_interaction.code_interaction.CodeInteractionBase",
            id="base",
        ),
        pytest.param(
            "optional_features.contracts.CodegenBackendContract",
            id="protocol",
        ),
        pytest.param(
            "optional_features.pro_agent.ProAgentCodegenBackend",
            id="pro-agent",
        ),
        pytest.param(
            "ide_interaction.codex_cli.CodexCLIInteraction",
            id="codex-cli",
        ),
        pytest.param(
            "ide_interaction.codex_vscode.codex_vscode_launcher.CodexVSCodeInteraction",
            id="codex-vscode",
        ),
        pytest.param(
            "ide_interaction.generic_manual.GenericManualInteraction",
            id="generic-manual",
        ),
        pytest.param(
            "ide_interaction.pearai.pearai_launcher.PearAIInteraction",
            id="pearai",
        ),
        pytest.param(
            "ide_interaction.trae.trae_main.TraeInteraction",
            id="trae",
        ),
    ],
)
def test_generation_request_accepts_optional_delivery_contract(backend_type):
    module_name, class_name = backend_type.rsplit(".", 1)
    module = __import__(module_name, fromlist=[class_name])
    parameters = inspect.signature(
        getattr(module, class_name).send_generation_request
    ).parameters

    delivery_resources = parameters["delivery_resources"]
    objective = parameters["objective"]
    assert delivery_resources.kind is inspect.Parameter.KEYWORD_ONLY
    assert delivery_resources.default == ()
    assert objective.kind is inspect.Parameter.KEYWORD_ONLY
    assert objective.default is None
    assert parameters["auto_generate"].kind is inspect.Parameter.KEYWORD_ONLY
    assert parameters["auto_generate"].default is True


def test_generic_manual_generation_forwards_delivery_contract(monkeypatch, tmp_path):
    from ide_interaction.generic_manual import GenericManualInteraction

    adapter = GenericManualInteraction()
    delivery_resource = object()
    captured = {}

    def materialize(**kwargs):
        captured.update(kwargs)
        return tmp_path / "request.json"

    monkeypatch.setattr(adapter, "_materialize", materialize)

    request_path = adapter.send_generation_request(
        tmp_path,
        tmp_path / "project.json",
        None,
        delivery_resources=[delivery_resource],
        objective="Generate from the recorded workflow.",
    )

    assert request_path == tmp_path / "request.json"
    assert captured["delivery_resources"] == (delivery_resource,)
    assert captured["objective"] == "Generate from the recorded workflow."
