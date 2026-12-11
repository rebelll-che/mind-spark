"""Process markers used by the Windows installer and uninstaller."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys


def hold_installer_marker(process_role: str) -> None:
    if sys.platform != "win32":
        return
    kernel = ctypes.WinDLL("kernel32.dll", use_last_error=True)
    create_mutex = kernel.CreateMutexW
    create_mutex.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    create_mutex.restype = wintypes.HANDLE
    # The marker must survive window close and backend cleanup. Windows closes
    # the handle automatically when this process ends.
    if not create_mutex(None, False, f"Local\\MindSpark.v0.4.{process_role}"):
        raise ctypes.WinError(ctypes.get_last_error())
