"""Runtime services with inert imports for offline pack inspection tools."""

from importlib import import_module

_EXPORTS = {
    "DependencyComponent": ("runtime.dependencies.manifest", "DependencyComponent"),
    "DependencyPackage": ("runtime.dependencies.manifest", "DependencyPackage"),
    "RuntimeDependencyManifest": ("runtime.dependencies.manifest", "RuntimeDependencyManifest"),
    "default_runtime_dependency_manifest": ("runtime.dependencies.manifest", "default_runtime_dependency_manifest"),
    "RuntimeDependencyService": ("runtime.dependencies.service", "RuntimeDependencyService"),
    "RuntimeDependencyInstaller": ("runtime.dependencies.installer", "RuntimeDependencyInstaller"),
    "RuntimeDependencyStateStore": ("runtime.dependencies.state_store", "RuntimeDependencyStateStore"),
    "RuntimeDependencySubscriptionHub": ("runtime.dependencies.subscriptions", "RuntimeDependencySubscriptionHub"),
    "get_runtime_dependency_subscription_hub": ("runtime.dependencies.subscriptions", "get_runtime_dependency_subscription_hub"),
}
__all__ = list(_EXPORTS)


def __getattr__(name):
    if name not in _EXPORTS:
        raise AttributeError(name)
    module, attribute = _EXPORTS[name]
    value = getattr(import_module(module), attribute)
    globals()[name] = value
    return value
