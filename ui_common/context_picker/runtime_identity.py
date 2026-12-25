"""Closed, Qt-free identity of the application that collected a draft."""

from dataclasses import dataclass, replace
import re


BASIC_SCHEMA = "feedback-runtime.v1"
RUNTIME_SCHEMA = "feedback-runtime.v2"
MAX_SCREENS = 8
ARCHITECTURES = ("x86_64", "arm64", "i386", "arm")
THEMES = ("light", "dark")
# What only the second version may carry. An unknown value is None, never a guess.
COMPUTER_FIELDS = ("os_name", "os_version", "architecture", "screens", "gpu_name", "ui_language",
                   "theme", "revision")
_VERSION = re.compile(r"[0-9]+(?:\.[0-9]+){1,4}[A-Za-z0-9.+-]{0,32}\Z")
_COMPONENT = re.compile(r"com\.screph\.boteye(?:\.[a-z0-9_-]+)*\Z")
_OS_VERSION = re.compile(r"[0-9]{1,10}(?:\.[0-9]{1,10}){1,3}\Z")
_LANGUAGE = re.compile(r"[a-z]{2,3}(?:_[A-Z]{2})?\Z")
_REVISION = re.compile(r"(?:[0-9a-f]{40}|snapshot-[0-9a-f]{24})\Z")


def _version(value, *, optional=False):
    if value is None and optional:
        return
    if type(value) is not str or len(value) > 64 or not _VERSION.fullmatch(value):
        raise ValueError("Invalid feedback runtime version")


def _product_name(value, maximum):
    """A name of a product on one line; slashes would let a path through."""
    if value is not None and (type(value) is not str or not 1 <= len(value) <= maximum
                              or value != value.strip() or not value.isprintable()
                              or "/" in value or "\\" in value):
        raise ValueError("Invalid feedback product name")


def _matching(value, pattern):
    if value is not None and (type(value) is not str or not pattern.fullmatch(value)):
        raise ValueError("Invalid feedback computer fact")


def _one_of(value, allowed):
    if value is not None and (type(value) is not str or value not in allowed):
        raise ValueError("Unknown feedback computer fact")


@dataclass(frozen=True)
class ScreenInfo:
    """Physical pixels and the scale at which the program draws on this screen."""

    width: int
    height: int
    scale: float
    primary: bool

    def __post_init__(self):
        if (any(type(side) is not int or not 1 <= side <= 65535 for side in (self.width, self.height))
                or type(self.scale) not in (int, float)
                or not 0.25 <= self.scale <= 16 or type(self.primary) is not bool):
            raise ValueError("Invalid feedback screen")

    def to_dict(self):
        return {"width": self.width, "height": self.height, "scale": self.scale, "primary": self.primary}


@dataclass(frozen=True)
class RuntimeIdentity:
    app_version: str | None
    distribution_profile: str
    execution: str
    python_version: str
    qt_version: str | None = None
    pyside_version: str | None = None
    component_inventory_status: str = "unavailable"
    installed_components: tuple[tuple[str, str], ...] = ()
    runtime_scope: str = "draft_origin"
    schema: str = BASIC_SCHEMA
    os_name: str | None = None
    os_version: str | None = None
    architecture: str | None = None
    screens: tuple[ScreenInfo, ...] | None = None
    gpu_name: str | None = None
    ui_language: str | None = None
    theme: str | None = None
    revision: str | None = None

    def __post_init__(self):
        for value in (self.app_version, self.qt_version, self.pyside_version):
            _version(value, optional=True)
        _version(self.python_version)
        if self.runtime_scope != "draft_origin":
            raise ValueError("Invalid feedback runtime scope")
        if (self.distribution_profile not in ("source", "full", "public", "unknown")
                or self.execution not in ("source", "packaged")
                or (self.execution == "source") != (self.distribution_profile == "source")
                or self.component_inventory_status not in ("available", "unavailable", "not_applicable")):
            raise ValueError("Invalid feedback runtime profile")
        if type(self.installed_components) is not tuple or len(self.installed_components) > 64:
            raise ValueError("Invalid feedback component inventory")
        names = []
        for component in self.installed_components:
            if type(component) is not tuple or len(component) != 2:
                raise ValueError("Invalid feedback component")
            name, version = component
            if type(name) is not str or len(name) > 160 or not _COMPONENT.fullmatch(name):
                raise ValueError("Invalid feedback component ID")
            _version(version)
            names.append(name)
        if names != sorted(set(names)) or (names and self.component_inventory_status != "available"):
            raise ValueError("Invalid feedback component inventory state")
        self._check_computer()

    def _check_computer(self):
        if self.schema == BASIC_SCHEMA:
            if any(getattr(self, name) is not None for name in COMPUTER_FIELDS):
                raise ValueError("This runtime version carries no computer facts")
            return
        if self.schema != RUNTIME_SCHEMA:
            raise ValueError("Unknown feedback runtime version")
        _product_name(self.os_name, 64)
        _matching(self.os_version, _OS_VERSION)
        _one_of(self.architecture, ARCHITECTURES)
        if self.screens is not None and (
                type(self.screens) is not tuple or not 1 <= len(self.screens) <= MAX_SCREENS
                or any(type(item) is not ScreenInfo for item in self.screens)
                or sum(item.primary for item in self.screens) > 1):
            raise ValueError("Invalid feedback screens")
        _product_name(self.gpu_name, 128)
        _matching(self.ui_language, _LANGUAGE)
        _one_of(self.theme, THEMES)
        _matching(self.revision, _REVISION)
        if self.revision is not None and self.execution != "source":
            raise ValueError("Only a source copy has a revision")

    def basic(self):
        """The same program without facts about the computer, for a server that accepts only that."""
        return self if self.schema == BASIC_SCHEMA else replace(
            self, schema=BASIC_SCHEMA, **dict.fromkeys(COMPUTER_FIELDS))

    def to_dict(self):
        value = {"schema": self.schema, "runtime_scope": self.runtime_scope, "app_version": self.app_version,
                 "distribution_profile": self.distribution_profile, "execution": self.execution,
                 "python_version": self.python_version, "qt_version": self.qt_version,
                 "pyside_version": self.pyside_version,
                 "component_inventory_status": self.component_inventory_status,
                 "installed_components": [{"id": name, "version": version}
                                          for name, version in self.installed_components]}
        if self.schema != BASIC_SCHEMA:
            value.update((name, getattr(self, name)) for name in COMPUTER_FIELDS)
            value["screens"] = None if self.screens is None else [item.to_dict() for item in self.screens]
        return value

    @classmethod
    def from_dict(cls, value):
        fields = {"schema", "runtime_scope", "app_version", "distribution_profile", "execution", "python_version",
                  "qt_version", "pyside_version", "component_inventory_status", "installed_components"}
        schema = value.get("schema") if type(value) is dict else None
        if schema not in (BASIC_SCHEMA, RUNTIME_SCHEMA) or set(value) != (
                fields if schema == BASIC_SCHEMA else fields | set(COMPUTER_FIELDS)):
            raise ValueError("Invalid feedback runtime identity")
        components = value["installed_components"]
        if (type(components) is not list or len(components) > 64
                or any(type(item) is not dict or set(item) != {"id", "version"} for item in components)):
            raise ValueError("Invalid feedback component inventory")
        known = dict(value, installed_components=tuple((item["id"], item["version"]) for item in components))
        screens = value.get("screens")
        if screens is not None:
            if type(screens) is not list or len(screens) > MAX_SCREENS or any(
                    type(item) is not dict or set(item) != {"width", "height", "scale", "primary"}
                    for item in screens):
                raise ValueError("Invalid feedback screens")
            known["screens"] = tuple(ScreenInfo(**item) for item in screens)
        return cls(**known)
