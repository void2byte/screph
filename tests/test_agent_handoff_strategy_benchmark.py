from __future__ import annotations

import importlib.util
import json
from pathlib import Path


def _load_benchmark_module():
    path = (
        Path("tools/benchmarks")
        / "agent_handoff"
        / "run_current_strategy_benchmark.py"
    )
    spec = importlib.util.spec_from_file_location(
        "screph_agent_handoff_strategy_benchmark",
        path,
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_current_agent_handoff_strategy_baseline_is_reproducible(tmp_path):
    module = _load_benchmark_module()
    benchmark_root = Path("tools/benchmarks") / "agent_handoff"
    generated = tmp_path / "current_strategy_structural.json"

    module.run(
        fixtures_path=benchmark_root / "fixtures.json",
        output_path=generated,
    )

    actual = json.loads(generated.read_text(encoding="utf-8"))
    expected = json.loads(
        (benchmark_root / "current_strategy_structural.json").read_text(
            encoding="utf-8"
        )
    )
    assert actual == expected
    assert actual["production_default"] == "indexed_bundle"
    assert actual["strategies"] == [
        "minimal_contract",
        "indexed_bundle",
        "contextual_resources",
        "simplified_documents",
    ]
    assert actual["delivery_performed"] is False
