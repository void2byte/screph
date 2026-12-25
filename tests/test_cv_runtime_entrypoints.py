import ast
from pathlib import Path


def test_cv_processing_package_exports_typed_entrypoint_only():
    from screen_selector.cv import processing

    assert hasattr(processing, "run_mode_frame")
    assert "run_mode_frame" in getattr(processing, "__all__", [])
    assert not hasattr(processing, "run_mode")
    assert "run_mode" not in getattr(processing, "__all__", [])


def test_cv_pipeline_uses_concrete_typed_entrypoint():
    from screen_selector.cv import pipeline
    from screen_selector.cv.pipeline.facade import run_pipeline_frame

    assert callable(run_pipeline_frame)
    assert run_pipeline_frame.__module__ == "screen_selector.cv.pipeline.facade"
    assert not hasattr(pipeline, "run_pipeline_frame")
    assert pipeline.__all__ == []
    assert not hasattr(pipeline, "run_pipeline")
    assert "run_pipeline" not in getattr(pipeline, "__all__", [])


def test_legacy_tuple_wrappers_are_removed_from_runtime_modules():
    algorithms_runner = Path(
        "screen_selector/cv/processing/algorithms_runner.py"
    ).read_text(encoding="utf-8")
    pipeline_facade = Path(
        "screen_selector/cv/pipeline/facade.py"
    ).read_text(encoding="utf-8")
    pipeline_engine = Path(
        "screen_selector/cv/pipeline/engine.py"
    ).read_text(encoding="utf-8")
    legacy_pipeline_adapter = Path("screen_selector/cv/pipeline/legacy_adapters.py")

    assert "def run_mode(" not in algorithms_runner
    assert "def run_pipeline(" not in pipeline_facade
    assert "def run_pipeline_on_roi(" not in pipeline_engine
    assert "def run_pipeline_on_roi_traced(" not in pipeline_engine
    assert not legacy_pipeline_adapter.exists()


def test_base_run_as_step_accepts_typed_cvresult_without_methodresult_adapter():
    from screen_selector.cv.methods.core.base import BaseCVMethod
    from screen_selector.cv.methods.core.types import CVResult

    class _TypedStep(BaseCVMethod):
        def run(self, panel, roi_img, params, *, force_save=False):
            return CVResult(metrics={"typed": True})

    result = _TypedStep().run_as_step(None, {}, {})

    assert isinstance(result, CVResult)
    assert result.metrics == {"typed": True}


def test_cv_runtime_code_does_not_import_methodresult():
    roots = (Path("screen_selector/cv"), Path("vision"))
    for root in roots:
        assert root.exists()
    for root in roots:
        for path in root.rglob("*.py"):
            if "__pycache__" in path.parts:
                continue
            source = path.read_text(encoding="utf-8")

            tree = ast.parse(source.lstrip("\ufeff"), filename=str(path))
            names = {
                node.id for node in ast.walk(tree) if isinstance(node, ast.Name)
            } | {
                node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
            } | {
                alias.name.rsplit(".", 1)[-1]
                for node in ast.walk(tree)
                if isinstance(node, (ast.Import, ast.ImportFrom))
                for alias in node.names
            }
            assert "MethodResult" not in names, str(path)


def test_cv_runtime_code_does_not_reintroduce_tuple_roi_entrypoints():
    forbidden = (
        "def run_pipeline_on_roi(",
        "def run_pipeline_on_roi_traced(",
        "def run_mode(",
    )
    roots = (Path("screen_selector/cv"),)
    for root in roots:
        assert root.exists()
        for path in root.rglob("*.py"):
            if "__pycache__" in path.parts:
                continue
            source = path.read_text(encoding="utf-8")

            for marker in forbidden:
                assert marker not in source, str(path)


def test_method_flow_lazy_runtime_stays_internal_to_public_wrapper():
    internal_import = "method_graph_ui." + "lazy_runtime"
    allowed = {
        Path("screen_selector/cv/pipeline/method_graph_ui/graph_runtime.py"),
    }
    roots = (Path("screen_selector/cv"), Path("tests"))
    for root in roots:
        assert root.exists()
        for path in root.rglob("*.py"):
            if path in allowed or "__pycache__" in path.parts:
                continue
            source = path.read_text(encoding="utf-8")

            assert internal_import not in source, str(path)


def test_cv_methods_do_not_import_methodresult():
    for path in Path("screen_selector/cv/methods").rglob("*.py"):
        source = path.read_text(encoding="utf-8")

        assert "MethodResult" not in source
