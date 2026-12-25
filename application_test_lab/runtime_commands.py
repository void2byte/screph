"""Finite demo subprocess entry points for source and installed Screph."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from utils.runtime_detection import is_packaged_runtime

HELPERS = ('encode', 'decode-video', 'capture-target', 'applied-capture-target', 'screen-capture')


def packaged() -> bool:
    return is_packaged_runtime(module_globals=globals())


def helper_command(name: str, arguments, *, python_executable=None) -> list[str]:
    if name not in HELPERS:
        raise ValueError('Unknown demonstration helper')
    if packaged():
        return [sys.executable, '--application-demo-helper', name,
                '--application-demo-arguments', *map(str, arguments)]
    return [str(python_executable or sys.executable), '-m',
            'application_test_lab.runtime_commands', name, *map(str, arguments)]


def application_command(root: Path, python: Path, arguments) -> list[str]:
    if packaged():
        return [sys.executable, *map(str, arguments)]
    return [str(python), str((root / 'main.py').resolve(strict=True)), *map(str, arguments)]


def script_python(settings, configured: str | Path) -> Path:
    """An installed application executable must never masquerade as Python."""
    selected = Path(configured).resolve()
    if not packaged() or selected != Path(sys.executable).resolve():
        return selected
    from runtime.dependencies import RuntimeDependencyService
    from .journeys.base import PrerequisiteUnavailable
    try:
        command = RuntimeDependencyService(settings_manager=settings).python_command_for_component('script.runtime')
    except RuntimeError as exc:
        raise PrerequisiteUnavailable(str(exc)) from exc
    if len(command) != 1:
        raise PrerequisiteUnavailable('Для демонстрации нужен выбранный Python без дополнительных аргументов')
    return Path(command[0]).resolve(strict=True)


def run_helper(name: str, arguments) -> int:
    if name == 'encode':
        from .guided_tour.encode import main
        return main(arguments)
    if name == 'capture-target':
        from .guided_tour.capture_target import main
        return main(arguments)
    if name == 'applied-capture-target':
        from .applied_capture_demo.source_window import main
        return main(arguments)
    if name == 'screen-capture':
        from .guided_tour.screen_capture import fixture_main
        return fixture_main(arguments)
    if name == 'decode-video':
        import imageio_ffmpeg
        parser = argparse.ArgumentParser()
        parser.add_argument('video', type=Path)
        parser.add_argument('receipt', type=Path)
        args = parser.parse_args(arguments)
        reader = imageio_ffmpeg.read_frames(str(args.video), output_params=['-fps_mode', 'passthrough'])
        meta = next(reader)
        count = sum(1 for _ in reader)
        args.receipt.write_text(json.dumps(dict(meta=meta, frame_count=count)), encoding='utf-8')
        return 0
    raise ValueError('Unknown demonstration helper')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('helper', choices=HELPERS)
    parser.add_argument('arguments', nargs=argparse.REMAINDER)
    options = parser.parse_args()
    raise SystemExit(run_helper(options.helper, options.arguments))
