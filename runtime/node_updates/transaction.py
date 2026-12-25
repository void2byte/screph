"""Side-by-side staging. Only package directories and their manifest take part in the switch."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
from uuid import uuid4

from .feed import INDEXES, MODULES, canonical, check, checksum, unpack, verify_kit, write


def directory(path):
    path = Path(path)
    check(path.is_absolute() and path.resolve(strict=True) == path and path.is_dir(), "installation")
    return path


def next_stage(base):
    # mkdtemp sets Windows' 0700 ACL. An elevated transfer session can then leave
    # only Administrators able to import the code in the interactive user's task.
    # Inherit the installation's ACL for the new files, just like node/ itself.
    path = base / ("runtime-next-" + uuid4().hex)
    path.mkdir()
    return directory(path)


SYSTEM_LIBRARIES = ("pywintypes312.dll", "pythoncom312.dll")


def runtime_libraries(stage):
    # Isolated ._pth deployments do not execute pywin32's site bootstrap.
    for name in SYSTEM_LIBRARIES:
        source = stage / "packages" / "pywin32_system32" / name
        if source.exists():
            shutil.copyfile(source, stage / name)


def swap(src, dst):
    check(src.parent.parent == dst.parent.parent and src.name == dst.name
          and src.name in (*MODULES, *INDEXES.values(), *SYSTEM_LIBRARIES, "packages")
          and src.resolve(strict=True) == src and dst.resolve() == dst and not dst.exists(), "unsafe_move")
    src.rename(dst)


class Installation:
    """The Python installation, credentials, device configuration and journals stay in place."""

    def __init__(self, base, kind, services):
        self.base = directory(base)
        self.node = directory(self.base / "node")
        self.kind = kind
        self.services = services
        self.state = self.base / "runtime-current.json"
        self.transaction = self.base / "runtime-switch.json"

    def _area(self, name):
        check(name.startswith("runtime-") and Path(name).name == name and "/" not in name
              and "\\" not in name and ":" not in name, "unsafe_stage")
        return directory(self.base / name)

    def rollback(self, pending):
        old = self._area(pending["backup"])
        new = self._area(pending["stage"])
        # A previous interrupted rollback can be resumed from the directory names.
        self.services.stop(recovering=True)
        for name in reversed(pending["names"]):
            if (old / name).exists():
                if (self.node / name).exists():
                    swap(self.node / name, new / name)
                swap(old / name, self.node / name)
            elif name in pending["added"] and not (new / name).exists() and (self.node / name).exists():
                swap(self.node / name, new / name)
        verify_kit(self.node, self.kind, pending["prior"])
        self.services.start()
        self.transaction.unlink()

    def recover(self):
        if self.transaction.exists():
            pending = json.loads(self.transaction.read_bytes())
            if self.state.is_file() and json.loads(self.state.read_bytes()) == pending["target"]:
                verify_kit(self.node, self.kind, pending["target"]["index"])
                self.transaction.unlink()
            else:
                self.rollback(pending)

    def apply(self, target, stage, changed_packages):
        old = directory(Path(tempfile.mkdtemp(prefix="runtime-prev-", dir=self.base)))
        names = [name for name in (*MODULES, INDEXES[self.kind])
                 if (self.node / name).exists() or (stage / name).exists()]
        if changed_packages:
            names.append("packages")
            names.extend(name for name in SYSTEM_LIBRARIES if (stage / name).is_file())
        pending = dict(backup=old.name, stage=stage.name, target=target, names=names,
                       prior=checksum(self.node / INDEXES[self.kind]),
                       added=[n for n in names if not (self.node / n).exists()])
        write(self.transaction, canonical(pending))
        try:
            if not self.services.stop(recovering=False):
                self.transaction.unlink()
                old.rmdir()
                return "busy"
            for name in names:
                if (self.node / name).exists():
                    swap(self.node / name, old / name)
                if (stage / name).exists():
                    swap(stage / name, self.node / name)
            verify_kit(self.node, self.kind, target["index"], exact=True)
            self.services.validate(self.node)
            self.services.start()
            write(self.state, canonical(target))
        except BaseException:
            self.rollback(pending)
            raise
        self.transaction.unlink()
        stage.rmdir()
        return "installed"

    def update(self, manifest, fetch, *, activate):
        with closing(sqlite3.connect(self.base / "runtime-update.lock", timeout=0)) as lock:
            lock.execute("BEGIN IMMEDIATE")
            if self.transaction.exists() and not activate:
                return "interrupted"
            self.recover()
            old = json.loads(self.state.read_bytes()) if self.state.exists() else {}
            part = manifest["parts"][self.kind]
            deps = manifest["parts"].get("packages") if self.kind == "window" else None
            target = dict(generation=manifest["generation"], layout=1, index=part["index"],
                          packages=deps["sha256"] if deps else None)
            check(target["generation"] > old.get("generation", 0) or old == target, "downgrade")
            if old == target and checksum(self.node / INDEXES[self.kind]) == target["index"]:
                return "current"
            current = verify_kit(self.node, self.kind)
            change = deps and (old.get("packages") != target["packages"] or old.get("layout") != 1)
            if not change and checksum(self.node / INDEXES[self.kind]) == target["index"]:
                if activate:
                    write(self.state, canonical(target))
                return "identical"
            source = fetch(part)
            packages = fetch(deps) if change else None
            stage = next_stage(self.base)
            try:
                unpack(source, stage, self.kind)
                staged = verify_kit(stage, self.kind, target["index"], exact=True)
                check(staged["schema"] == current["schema"], "incompatible_pair")
                if packages:
                    (stage / "packages").mkdir()
                    unpack(packages, stage / "packages", "packages")
                    runtime_libraries(stage)
                self.services.validate(stage)
                if not activate:
                    return "staged"
                return self.apply(target, stage, bool(change))
            finally:
                # Only a private temp directory of this invocation, never an old kit or a live slot.
                if stage.exists() and not self.transaction.exists() and self._area(stage.name) == stage:
                    shutil.rmtree(stage)
