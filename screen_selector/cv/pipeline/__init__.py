"""CV pipeline package.

Import concrete contracts and services from their owning modules.  The package
root intentionally performs no eager imports so Qt-free runtime consumers do
not load the CV execution stack.
"""

__all__: list[str] = []
