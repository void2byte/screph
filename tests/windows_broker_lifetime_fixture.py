"""No model, Capture or input. Hidden test window and brokered lifecycle stub."""
from __future__ import annotations

import ctypes
from ctypes import wintypes as w
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import uuid

from screph_process.windows_broker_launch import (
    atomic_json, launch_brokered_process,
    read_verified_descriptor, verify_broker_claim,
)
from screph_process.windows_process_identity import process_context
from utils.windows_wmi_process import create_process_through_wmi


def game(directory):
    user = ctypes.WinDLL('user32', use_last_error=True)
    user.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, ctypes.c_void_p]
    user.CreateWindowExW.restype = w.HWND
    user.DestroyWindow.argtypes = [w.HWND]
    user.PeekMessageW.argtypes = [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT, w.UINT]
    hwnd = user.CreateWindowExW(0, 'STATIC', 'Screph broker lifecycle fixture', 0, 0, 0, 1, 1,
                                None, None, None, None)
    if not hwnd:
        raise ctypes.WinError(ctypes.get_last_error())
    atomic_json(directory / 'game.json', dict(process_context(), hwnd=int(hwnd)))
    deadline = time.monotonic() + 180
    try:
        message = w.MSG()
        while not (directory / 'close-game').exists() and time.monotonic() < deadline:
            while user.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                user.TranslateMessage(ctypes.byref(message)); user.DispatchMessageW(ctypes.byref(message))
            time.sleep(.02)
    finally:
        if not user.DestroyWindow(hwnd):
            raise ctypes.WinError(ctypes.get_last_error())


def launch(directory):
    nonce = uuid.uuid4().hex
    path = directory / 'descriptor.json'
    atomic_json(path, dict(game=json.loads((directory / 'game.json').read_text(encoding='utf-8')),
                          launch_nonce=nonce, expires_at=time.time() + 60))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    result = launch_brokered_process(
        [sys.executable, '-B', str(Path(__file__).resolve()), 'owner', str(directory), nonce, digest],
        create_process=create_process_through_wmi, cwd=str(directory), environment=dict(os.environ), receipt_path=directory / 'broker.json',
        launch_nonce=nonce, descriptor_sha256=digest, timeout_sec=60)
    return {'status': result['status'], 'launch_nonce': nonce}


def owner(directory, nonce, digest):
    sys.stdout = (directory / 'owner.stdout.log').open('w', encoding='utf-8', buffering=1)
    sys.stderr = (directory / 'owner.stderr.log').open('w', encoding='utf-8', buffering=1)
    descriptor = read_verified_descriptor(directory / 'descriptor.json', digest)
    claim = verify_broker_claim(directory / 'broker.json', launch_nonce=nonce, descriptor_sha256=digest,
                               timeout_sec=descriptor['expires_at'] - time.time())
    from screph_process.windows_window_lifetime import WindowsWindowLifetime
    from vision.ocr_service_contracts import GameIdentity
    raw = descriptor['game']
    lifetime = WindowsWindowLifetime(GameIdentity(raw['hwnd'], raw['pid'], raw['created_at']))
    try:
        while lifetime.alive():
            atomic_json(directory / 'owner.json', dict(status='watching', claim=claim,
                                                       heartbeat_ns=time.time_ns(), cleanup_complete=False))
            time.sleep(.1)
    finally:
        lifetime.close()
        atomic_json(directory / 'owner.json', dict(status='closed', claim=claim, reason=lifetime.reason,
                                                   cleanup_complete=lifetime.cleanup_complete))


def server(directory):
    import anyio
    from mcp.server import Server
    from mcp.server.stdio import stdio_server
    import mcp.types as types
    async def list_tools(ctx, params):
        return types.ListToolsResult(tools=[types.Tool(name='launch_fixture',
            description='Start one model-free lifecycle fixture',
            input_schema={'type': 'object', 'properties': {}})])
    async def call_tool(ctx, params):
        if params.name != 'launch_fixture':
            raise ValueError(params.name)
        result = await anyio.to_thread.run_sync(launch, directory)
        return types.CallToolResult(content=[types.TextContent(type='text', text=json.dumps(result))])
    app = Server('screph-broker-fixture', on_list_tools=list_tools, on_call_tool=call_tool)
    async def serve():
        async with stdio_server() as (read, write):
            await app.run(read, write, app.create_initialization_options())
    anyio.run(serve)


if __name__ == '__main__':
    action, root = sys.argv[1], Path(sys.argv[2])
    if action == 'owner':
        owner(root, sys.argv[3], sys.argv[4])
    elif action == 'game':
        game(root)
    elif action == 'server':
        server(root)
    else:
        raise ValueError(action)
