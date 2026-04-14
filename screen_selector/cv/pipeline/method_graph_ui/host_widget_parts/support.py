from __future__ import annotations


def bind_methods(target_cls, namespace: dict[str, object], method_names: list[str]) -> None:
    for method_name in method_names:
        method = namespace.get(method_name)
        if callable(method):
            setattr(target_cls, method_name, method)
