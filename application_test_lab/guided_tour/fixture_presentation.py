"""Visibility of our own Windows fixture; the HWND is used only for showing."""
from ctypes import wintypes

from screph_process.platform_support import current_platform


def present_fixture(target, visible):
    """A minimized window is available to the picker but does not cover Selector before/after recording."""
    if current_platform() != 'windows':
        raise RuntimeError('Показ учебного окна через HWND доступен только в Windows')
    from screph_capture.win32_targets import get_window_info
    from ctypes import WinDLL
    info = get_window_info(target['hwnd'])
    if info.process_id != target['process_id'] or info.title != target['title']:
        raise RuntimeError('Окно-источник больше не принадлежит учебному сценарию')
    api = WinDLL('user32', use_last_error=True)
    api.ShowWindow.argtypes = [wintypes.HWND, wintypes.INT]
    api.ShowWindow.restype = wintypes.BOOL
    # SHOWNOACTIVATE / SHOWMINNOACTIVE: focus stays with Selector.
    api.ShowWindow(target['hwnd'], 4 if visible else 7)
    if get_window_info(target['hwnd']).minimized == visible:
        raise RuntimeError('Не удалось изменить видимость учебного окна')
