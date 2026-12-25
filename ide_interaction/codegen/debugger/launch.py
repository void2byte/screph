"""Freeze target Python and debug adapter independently, without changing either."""
from __future__ import annotations

from dataclasses import dataclass, replace
import io
from pathlib import Path
import sys
import tokenize
import uuid

from runtime.process_host import ProcessLaunchSpec, ProcessProtocolMode
from ..runtime_launch import build_python_final_code_launch_spec, resolve_python_command
from ..navigation.contracts import text_digest


@dataclass(frozen=True)
class DebugOptions:
    stop_on_entry: bool = True
    just_my_code: bool = True
    break_on_uncaught: bool = True

    def __post_init__(self):
        if any(type(value) is not bool for value in (
                self.stop_on_entry, self.just_my_code, self.break_on_uncaught)):
            raise ValueError('Debug options must be boolean')


@dataclass(frozen=True)
class DebugLaunch:
    session_id: str
    process: ProcessLaunchSpec
    target: ProcessLaunchSpec
    target_python: tuple[str, ...]
    adapter_python: tuple[str, ...]
    source_text: str
    text_sha256: str
    script_arguments: tuple[str, ...]
    options: DebugOptions

    def dap_arguments(self):
        return dict(name='Screph Code', type='python', request='launch',
            program=self.target.subject.file_path, cwd=self.target.cwd,
            python=list(self.target_python), debugLauncherPython=self.adapter_python[0],
            args=list(self.script_arguments), console='internalConsole', redirectOutput=True,
            justMyCode=self.options.just_my_code, stopOnEntry=self.options.stop_on_entry,
            subProcess=False, showReturnValue=True, env=dict(self.target.environment))


def build_debug_launch(path: Path, *, settings_manager=None, python_command=None,
                       adapter_command=None, script_arguments=(), environment_source=None,
                       options: DebugOptions | None = None) -> DebugLaunch:
    """Run off the GUI thread with snapshotted settings/environment.

    Explicit commands are composition seams for tests or a caller that already
    owns runtime selection. Normal UI uses the existing dependency service.
    """
    path = Path(path).resolve(strict=True)
    if isinstance(python_command, (str, bytes)):
        raise ValueError('Target Python command must be a sequence of arguments')
    command = tuple(python_command) if python_command is not None else resolve_python_command(
        path, settings_manager=settings_manager)
    target = build_python_final_code_launch_spec(path, settings_manager=settings_manager,
        python_command=command, script_arguments=script_arguments, environment_source=environment_source)
    if adapter_command is None:
        from runtime.dependencies import RuntimeDependencyService
        adapter_command = RuntimeDependencyService(settings_manager=settings_manager).python_command_for_component('codegen.runtime')
    if (isinstance(adapter_command, (str, bytes)) or not adapter_command
            or any(not isinstance(part, str) or not part or '\0' in part for part in adapter_command)):
        raise ValueError('Debug adapter requires an explicit Python command')
    adapter = tuple(adapter_command)
    session_id = uuid.uuid4().hex
    process = replace(target, launch_id=f'code-debug:{session_id}', executable=adapter[0],
        argv=(*adapter[1:], '-u', '-m', 'debugpy.adapter'), subject_payload=None,
        protocol_mode=ProcessProtocolMode.RAW_DUPLEX, linux_session_containment=sys.platform.startswith('linux'))
    raw = target.subject_payload
    encoding, _ = tokenize.detect_encoding(io.BytesIO(raw).readline)
    text = raw.decode(encoding)
    return DebugLaunch(session_id, process, target, command, adapter, text, text_digest(text),
                       tuple(script_arguments), options or DebugOptions())
