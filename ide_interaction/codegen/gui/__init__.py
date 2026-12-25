"""GUI module for codegen."""

__all__ = ["CodegenWidget"]


def __getattr__(name: str):
    if name == "CodegenWidget":
        from .codegen_widget import CodegenWidget

        return CodegenWidget
    raise AttributeError(name)
