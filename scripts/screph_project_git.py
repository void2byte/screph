"""Git for a Screph project folder: init, readable diff, merge resolution.

    python scripts/screph_project_git.py init <project folder or canonical .json>
    python scripts/screph_project_git.py commit -m "message" [--repo DIR]
    python scripts/screph_project_git.py resolve [--repo DIR] [--dry-run]
        [--ours "element 1173"] [--theirs "field platform_target"] ...
    python scripts/screph_project_git.py textconv <file>      (called by git diff)

Workflow: each author works on a branch in an own clone and own Screph instance.
Close the project in Screph before `git merge`, run `resolve` when the merge
stops on Screph documents, open the result in Screph, check it, Save, then
`git add` and `git commit`. See docs/implementation/PROJECT_VERSION_CONTROL.md.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _textconv(path):
    from screen_selector.selector.persistence.project_vcs.render import render_project
    data = Path(path).read_bytes()
    try:
        document = json.loads(data.decode("utf-8-sig"))
    except ValueError:
        sys.stdout.buffer.write(data)
        return 0
    sys.stdout.buffer.write(render_project(document).encode("utf-8"))
    return 0


def _init(target):
    from screen_selector.selector.persistence.project_vcs.repository import setup_repository
    command = f'"{Path(sys.executable).as_posix()}" "{Path(__file__).resolve().as_posix()}" textconv'
    result = setup_repository(Path(target), textconv_command=command)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print("Next: git add -A && git commit -m \"Screph project\" (in the repository folder)")
    return 0


def _commit(args):
    from screen_selector.selector.persistence.project_vcs.repository import commit_project
    print(json.dumps(commit_project(Path(args.repo), args.message), ensure_ascii=False))
    return 0


def _resolve(args):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from screen_selector.selector.persistence.project_vcs.repository import resolve_merge
    resolutions = {subject: "ours" for subject in args.ours}
    resolutions.update({subject: "theirs" for subject in args.theirs})
    report = resolve_merge(Path(args.repo), resolutions=resolutions, dry_run=args.dry_run)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["written"]:
        print("\nMerged and validated. Open the project in Screph, check it, Save, then "
              "`git add -A` and `git commit`.")
        return 0
    if args.dry_run and not report["unresolved"] and not any(p["conflicts"] for p in report["projects"]):
        return 0
    print("\nNothing written. Decide each conflict with --ours/--theirs \"<subject>\" and run resolve again; "
          "handle the files under \"unresolved\" yourself.")
    return 2


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="make a project folder a Git repository tuned for Screph")
    init.add_argument("target")
    commit = commands.add_parser("commit", help="git add -A + commit between two Saves of a running Screph")
    commit.add_argument("-m", "--message", required=True)
    commit.add_argument("--repo", default=".")
    resolve = commands.add_parser("resolve", help="merge Screph documents of a stopped git merge")
    resolve.add_argument("--repo", default=".")
    resolve.add_argument("--dry-run", action="store_true")
    resolve.add_argument("--ours", action="append", default=[], metavar="SUBJECT")
    resolve.add_argument("--theirs", action="append", default=[], metavar="SUBJECT")
    textconv = commands.add_parser("textconv", help="readable view of a canonical project (git diff)")
    textconv.add_argument("path")
    args = parser.parse_args(argv)
    if args.command == "textconv":
        return _textconv(args.path)
    if args.command == "init":
        return _init(args.target)
    if args.command == "commit":
        return _commit(args)
    return _resolve(args)


if __name__ == "__main__":
    # A project and its folder are named in any language, also one that the code
    # page of a redirected output cannot hold.
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    raise SystemExit(main())
