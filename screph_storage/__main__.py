"""Project storage from the command line (machines without the Screph GUI, agents, schedulers).

    python -m screph_storage usage [PROJECT]            # disk usage of one project or every project
    python -m screph_storage plan PROJECT [--files N]   # what a pass would do; nothing changes
    python -m screph_storage run PROJECT                # one pass now
    python -m screph_storage spawn PROJECT              # start a detached pass when one is due
    python -m screph_storage trash PROJECT              # trash batches with age and size
    python -m screph_storage restore PROJECT [--batch B] [--match TEXT]
    python -m screph_storage purge PROJECT --batch B    # empty one trash batch now
    python -m screph_storage archive PROJECT [--match TEXT]     # archived runs with age and size
    python -m screph_storage unarchive PROJECT PATH     # put one archived run back; for long work `keep` it then
    python -m screph_storage delete-archive PROJECT PATH        # delete one archived run for good
    python -m screph_storage keep FOLDER [--reason TEXT]
    python -m screph_storage temp NAME [--fallback FOLDER]  # create and print a folder for temporary output
    python -m screph_storage settings [--temp-root FOLDER] [--set key=value ...] [--auto on|off] [--add-data-dir FOLDER ...]
"""

from __future__ import annotations

import argparse
from dataclasses import replace
import json
from pathlib import Path
import sys

from . import archive, engine, policy as policy_module, temporary, trash
from .declaration import discover_projects, load_declaration
from .paths import projects_dir


def _project(value: str):
    project = load_declaration(value)
    if project is None:
        raise SystemExit(f"{value} has no screph-storage.json: nothing there is managed.")
    return project


def _value(text: str):
    key, _, raw = text.partition("=")
    if not key or not raw:
        raise SystemExit(f"Expected key=value, got {text!r}.")
    number = float(raw)
    return key, int(number) if number.is_integer() and key in ("tail_frames", "jpeg_quality") else number


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m screph_storage", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    usage = commands.add_parser("usage")
    usage.add_argument("project", nargs="?")
    show = commands.add_parser("plan")
    show.add_argument("project")
    show.add_argument("--files", type=int, default=0)
    run = commands.add_parser("run")
    run.add_argument("project")
    run.add_argument("--max-minutes", type=float)
    spawn = commands.add_parser("spawn")
    spawn.add_argument("project")
    listing = commands.add_parser("trash")
    listing.add_argument("project")
    back = commands.add_parser("restore")
    back.add_argument("project")
    back.add_argument("--batch")
    back.add_argument("--match")
    empty = commands.add_parser("purge")
    empty.add_argument("project")
    empty.add_argument("--batch", required=True)
    archived = commands.add_parser("archive")
    archived.add_argument("project")
    archived.add_argument("--match", default="")
    for name in ("unarchive", "delete-archive"):
        one = commands.add_parser(name)
        one.add_argument("project")
        one.add_argument("path", help="the run's path below the project, as `archive` prints it")
        if name == "unarchive":
            one.description = ("Put an archived run back in its place. Its archive period starts anew. A run you will "
                               "work with for long also needs `keep`, or a later pass archives it again.")
    keep = commands.add_parser("keep")
    keep.add_argument("folder")
    keep.add_argument("--reason", default="")
    temporary_output = commands.add_parser("temp")
    temporary_output.add_argument("name")
    temporary_output.add_argument("--fallback", help="used when no temp_root is set or its disk is absent")
    settings = commands.add_parser("settings")
    settings.add_argument("--temp-root", help="folder for temporary output; an empty value clears it")
    settings.add_argument("--set", nargs="*", default=[], metavar="KEY=VALUE")
    settings.add_argument("--auto", choices=("on", "off"))
    settings.add_argument("--add-data-dir", nargs="*", default=[], metavar="FOLDER",
                          help="a Screph data folder whose projects and timelines protect files")
    args = parser.parse_args(argv)
    current = policy_module.load_settings()
    if args.command == "temp":
        folder = temporary.temp_folder(args.name, current)
        if folder is None:
            if not args.fallback:
                raise SystemExit("temp_root is not set or its disk is not available.")
            folder = Path(args.fallback).absolute()
            folder.mkdir(parents=True, exist_ok=True)
        temporary.request_cleanup(current)
        print(folder)
        return 0
    if args.command == "usage":
        roots = [Path(args.project)] if args.project else discover_projects(projects_dir())
        output = [dict(engine.usage(root), declared=load_declaration(root) is not None) for root in roots]
    elif args.command == "plan":
        planned = engine.preview(_project(args.project), current.policy)
        output = planned.summary()
        if args.files:
            output["actions"] = [dict(path=str(action.path), kind=action.kind, reason=action.reason,
                                      bytes=action.bytes) for action in planned.actions[:args.files]]
    elif args.command == "run":
        project = _project(args.project)
        if not current.project_enabled(project.root):
            output = dict(status="disabled", project=str(project.root))
        else:
            output = engine.prune(project, current.policy, max_minutes=args.max_minutes)
    elif args.command == "spawn":
        output = dict(spawned_pid=engine.spawn_if_due(args.project, settings=current))
    elif args.command == "trash":
        output = trash.describe(_project(args.project))
    elif args.command == "restore":
        output = trash.restore(_project(args.project), batch=args.batch, match=args.match)
    elif args.command == "purge":
        output = trash.purge(_project(args.project), current.policy, only=args.batch)
    elif args.command == "archive":
        output = [{key: row[key] for key in ("path", "state", "changed_at", "archived_at", "files", "bytes",
                                             "archive_bytes")}
                  for row in archive.records(_project(args.project)) if args.match.casefold() in row["path"].casefold()]
    elif args.command in ("unarchive", "delete-archive"):
        try:
            output = (dict(restored=str(archive.restore(_project(args.project), args.path)))
                      if args.command == "unarchive"
                      else dict(freed_bytes=archive.delete(_project(args.project), args.path)))
        except archive.ArchiveError as error:
            raise SystemExit(str(error)) from error
    elif args.command == "keep":
        output = dict(marker=str(engine.keep(args.folder, args.reason)))
    else:
        values = current.policy.to_dict() | dict(_value(item) for item in args.set)
        changed = replace(
            current, policy=policy_module.StoragePolicy.from_mapping(values),
            auto_cleanup=current.auto_cleanup if args.auto is None else args.auto == "on",
            temp_root=current.temp_root if args.temp_root is None else args.temp_root)
        for folder in args.add_data_dir:
            changed = changed.with_data_dir(folder)
        if args.set or args.auto or args.add_data_dir or args.temp_root is not None:
            changed = policy_module.save_settings(changed)
        output = changed.to_dict()
    print(json.dumps(output, ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
