"""A thin source launcher: checks the conditions and delegates the process to the existing Lab."""
from __future__ import annotations
import argparse
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from .io_utils import write_json
from .scenario import BASE_SHA, load, select
from .catalog import GUIDED_TOUR_SCENARIOS

REQUIRED_FILES = (
    'main.py', 'application_test_lab/batch.py', 'application_test_lab/registry.py',
    'application_test_lab/cv_workflow_base.py', 'application_test_lab/canvas/scene.py',
    'application_test_lab/canvas/cv_fixture.py', 'application_test_lab/authoring_cycle/runtime.py',
    'ui_common/presentation_cursor.py', 'screen_selector/capture/widget.py',
    'screen_selector/selector/application/project_save_flow_service.py',
)


def preflight(repo: Path, *, preset: str, chapter: str, scope: str, platform_name: str) -> dict:
    document = load(chapter=chapter)
    steps, visible = select(document, preset, chapter, scope)
    modules = {name: importlib.util.find_spec(name) is not None for name in ('PySide6', 'numpy', 'cv2')}
    files = {name: (repo / name).is_file() for name in REQUIRED_FILES}
    execution_module = repo / 'application_test_lab' / 'guided_tour' / 'execution.py'
    registered = (any(item.scenario_id == 'demo.guided-tour' for item in GUIDED_TOUR_SCENARIOS)
                  and execution_module.is_file())
    platform_ok = platform_name == 'offscreen' or sys.platform == 'win32'
    reasons = []
    if not all(modules.values()):
        reasons.append('Missing modules in the current Python runtime: ' + ', '.join(k for k, v in modules.items() if not v))
    if not all(files.values()):
        reasons.append('Required source files are missing. Run the package from a complete checkout.')
    if not registered:
        reasons.append('The final registry does not include demo.guided-tour.')
    if not platform_ok:
        reasons.append('The windows GUI requires Windows. Offscreen mode must be selected explicitly and cannot validate the video.')
    if not steps:
        reasons.append('No runnable steps for the selected chapter and scope')
    return {'format': 'screph.tour-preflight.v1', 'status': 'ready_for_lab_dispatch' if not reasons else 'blocked',
            'base_sha': BASE_SHA, 'python': sys.version, 'platform': platform_name,
            'modules': modules, 'source_files': files, 'registered': registered, 'reasons': reasons,
            'preset': preset, 'scope': scope, 'chapter': chapter,
            'selected_ids': [s['id'] for s in steps], 'recorded_ids': sorted(visible),
            'selected_blockers': {s['id']: document['gates'][s['gate']] for s in steps if s['gate']},
            'gates': document['gates'],
            'ffmpeg': bool(shutil.which('ffmpeg')), 'ffprobe': bool(shutil.which('ffprobe')),
            'no_install': True, 'no_training': True, 'no_provider_requests': True,
            'live_checks_pending': ['capability element-selection', 'Russian resources', 'window geometry',
                                    'control visibility', 'accepted CV result', 'Runtime completion receipt']}


def batch_command(repo: Path, root: Path, *, preset: str, chapter: str, scope: str, seed: int,
                  platform_name: str, video: bool, reduced_motion: bool, pause_between_steps: bool = False,
                  pace: str = 'natural', script_runtime_path: str = '') -> list[str]:
    command = [sys.executable, '-m', 'application_test_lab', 'run', '--project-root', str(repo),
               '--config-root', str(root / 'config'), '--workspace-root', str(root / 'workspace'),
               '--report', str(root / 'lab-report.json'), '--python', sys.executable,
               '--platform', platform_name, '--timeout', '2400', '--scenario', 'demo.guided-tour']
    parameters = {'preset': preset, 'scope': scope, 'chapter': chapter, 'seed': seed,
                  'video': video, 'screenshots': True, 'reduced_motion': reduced_motion,
                  'pause_between_steps': pause_between_steps, 'pace': pace,
                  'script_runtime_path': script_runtime_path}
    for key, value in parameters.items():
        command += ['--parameter', f'{key}=' + json.dumps(value, ensure_ascii=True)]
    return command


def create_workspace(root: Path) -> None:
    if root.exists():
        raise FileExistsError('Choose a new run directory. Existing configuration and workspace directories cannot be reused.')
    for parent in (root, *root.parents):
        junction = getattr(parent, 'is_junction', lambda: False)
        if parent.is_symlink() or junction():
            raise ValueError('The workspace path cannot contain a symbolic link or junction.')
    root.mkdir(parents=True, exist_ok=False)
    (root / 'workspace').mkdir()
    (root / 'config').mkdir()
    write_json(root / 'workspace' / '.screph-tour-workspace.json', {
        'format': 'screph.tour-workspace.v1', 'workspace': str((root / 'workspace').resolve()),
        'config': str((root / 'config').resolve()), 'created_utc': datetime.now(timezone.utc).isoformat(),
        'personal_config_imported': False})


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-root', type=Path)
    parser.add_argument('--preset', choices=('full', 'website', 'chapter', 'screenshots'), default='full')
    parser.add_argument('--scope', choices=('connected', 'complete'), default='connected')
    parser.add_argument('--chapter', default='all')
    parser.add_argument('--seed', type=int, default=73129)
    parser.add_argument('--platform', choices=('windows', 'offscreen'), default='windows')
    parser.add_argument('--no-video', action='store_true')
    parser.add_argument('--reduced-motion', action='store_true')
    parser.add_argument('--pause-between-steps', action='store_true')
    parser.add_argument('--pace', choices=('natural', 'slow'), default='natural')
    parser.add_argument(
        '--script-runtime-path', default='',
        help="Use an existing Python interpreter for the agent's program in the Canvas to Screph Code workflow",
    )
    parser.add_argument('--preflight', action='store_true')
    parser.add_argument('--prepare-only', action='store_true')
    args = parser.parse_args(argv)
    repo = Path(__file__).resolve().parents[2]
    if not 0 <= args.seed <= 2147483647:
        parser.error('seed must be between 0 and 2147483647')
    try:
        checks = preflight(repo, preset=args.preset, chapter=args.chapter, scope=args.scope, platform_name=args.platform)
    except (ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(checks, ensure_ascii=False, indent=2), flush=True)
    if args.preflight:
        return 0 if checks['status'] == 'ready_for_lab_dispatch' else 2
    if checks['status'] != 'ready_for_lab_dispatch':
        return 2
    # Do not resolve before the symlink/junction check: otherwise the original path is lost.
    from ..verification_log import temporary_session_root
    root = (args.output_root or temporary_session_root(repo) / 'tour').absolute()
    try:
        create_workspace(root)
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    write_json(root / 'preflight.json', checks)
    command = batch_command(repo, root, preset=args.preset, chapter=args.chapter, scope=args.scope, seed=args.seed,
                            platform_name=args.platform, video=not args.no_video, reduced_motion=args.reduced_motion,
                            pause_between_steps=args.pause_between_steps, pace=args.pace,
                            script_runtime_path=args.script_runtime_path)
    write_json(root / 'launch.json', {'argv': command, 'owner': 'application_test_lab.batch',
                                    'cancel': 'Use ScrephTourCancel or the Test Lab cancel command. Keep the shell running.'})
    if args.prepare_only:
        print(subprocess.list2cmdline(command))
        return 0
    # Batch owns the timeout, cancellation, grace and full shutdown of its managed process.
    result = subprocess.run(command, cwd=repo, check=False)
    outputs = list((root / 'workspace').glob('tour-*/tour-report.json'))
    receipt = {'batch_exit_code': result.returncode, 'tour_reports': [str(p) for p in outputs],
               'status': 'passed' if result.returncode == 0 and len(outputs) == 1 else 'failed',
               'windows_qualification_claimed': False}
    if len(outputs) == 1 and not args.no_video and args.preset != 'screenshots':
        movie = outputs[0].parent / 'movie.json'
        if movie.exists():
            from .encode import encode
            try:
                encoding = encode(outputs[0].parent)
            except (OSError, ValueError, KeyError) as exc:
                encoding = {'status': 'failed', 'error': str(exc)}
            receipt['encoding'] = encoding
            if encoding['status'] != 'passed' or encoding.get('website_duration_ok') is False:
                receipt['status'] = 'failed'
        else:
            receipt['encoding'] = {'status': 'failed', 'error': 'Video recording was requested, but movie.json is missing.'}
            receipt['status'] = 'failed'
    write_json(root / 'launch-receipt.json', receipt)
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    return 0 if receipt['status'] == 'passed' else 2
