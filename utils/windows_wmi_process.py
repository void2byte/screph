"""Create a hidden Windows process through local WMI, outside the caller's process tree.

The COM adapter for ``screph_process.windows_broker_launch``, which stays free of
third-party packages and owns the receipt, deadline and identity checks.
"""
from __future__ import annotations

import subprocess


def create_process_through_wmi(command, cwd, environment):
    import pythoncom
    import traceback
    from win32com.client import Dispatch
    pythoncom.CoInitializeEx(pythoncom.COINIT_MULTITHREADED)
    service = startup = method = arguments = result = None
    try:
        service = Dispatch('WbemScripting.SWbemLocator').ConnectServer('.', r'root\cimv2')
        service.Security_.ImpersonationLevel = 3
        startup = service.Get('Win32_ProcessStartup').SpawnInstance_()
        startup.ShowWindow = 0
        # WMI is the OS broker, not the MCP ancestor. Also leave WMI provider
        # quotas explicitly; failure is reported, never replaced by Popen.
        # A detached console can still attach to Windows Terminal and steal focus.
        # Keep the durable process independent, but never allocate a console.
        startup.CreateFlags = 0x01000000 | 0x08000000 | 0x00000200 | 0x00000400
        startup.EnvironmentVariables = [key + '=' + value for key, value in sorted(environment.items())]
        method = service.Get('Win32_Process').Methods_('Create')
        arguments = method.InParameters.SpawnInstance_()
        arguments.CommandLine = subprocess.list2cmdline(command)
        arguments.CurrentDirectory = cwd
        arguments.ProcessStartupInformation = startup
        result = service.ExecMethod('Win32_Process', 'Create', arguments)
        return int(result.ReturnValue), int(result.ProcessId or 0)
    except BaseException as error:
        # Completed pywin32 wrapper frames can retain their `self` COM proxy.
        # Keep the exception type/message/stack, release those local references
        # while the apartment is still initialized. This active frame is cleared
        # explicitly below, including partially acquired objects.
        traceback.clear_frames(error.__traceback__)
        raise
    finally:
        # COM proxies must die before CoUninitialize, not during frame teardown
        # afterwards. Result/arguments can themselves hold upstream interfaces.
        result = arguments = method = startup = service = None
        pythoncom.CoUninitialize()
