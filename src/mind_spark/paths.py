"""Local filesystem paths used by Mind Spark."""

from __future__ import annotations

import ctypes
import os
import sys
import tempfile
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path


class DataDirectoryUnavailableError(OSError):
    """Raised when the process cannot safely use the shared data directory."""


class _Guid(ctypes.Structure):
    """Windows GUID structure used by the Known Folder API."""

    _fields_ = (
        ("data1", wintypes.DWORD),
        ("data2", wintypes.WORD),
        ("data3", wintypes.WORD),
        ("data4", ctypes.c_ubyte * 8),
    )


_FOLDERID_LOCAL_APP_DATA = _Guid(
    0xF1B32785,
    0x6FBA,
    0x4FCF,
    (ctypes.c_ubyte * 8)(0x9D, 0x55, 0x7B, 0x8E, 0x7F, 0x15, 0x70, 0x91),
)
_KF_FLAG_NO_PACKAGE_REDIRECTION = 0x00010000
_APPMODEL_ERROR_NO_PACKAGE = 15700
_ERROR_INSUFFICIENT_BUFFER = 122


@dataclass(frozen=True, slots=True)
class AppPaths:
    """Resolved locations for local application data."""

    root: Path
    user_db: Path
    backups: Path
    corpus: Path
    originals: Path
    works: Path
    index_db: Path
    logs: Path


def _windows_process_has_package_identity() -> bool:
    """Return whether Windows treats the current process as a packaged app."""

    try:
        get_package_name = ctypes.windll.kernel32.GetCurrentPackageFullName
    except (AttributeError, OSError) as error:
        raise DataDirectoryUnavailableError(
            "无法检查当前 Windows 进程的软件包身份。"
        ) from error

    get_package_name.argtypes = (
        ctypes.POINTER(wintypes.UINT),
        wintypes.LPWSTR,
    )
    get_package_name.restype = wintypes.LONG
    package_name_length = wintypes.UINT(0)
    result = get_package_name(ctypes.byref(package_name_length), None)
    if result == _APPMODEL_ERROR_NO_PACKAGE:
        return False
    if result in (0, _ERROR_INSUFFICIENT_BUFFER):
        return True
    raise DataDirectoryUnavailableError(
        f"无法判断当前 Windows 进程的软件包身份（错误代码 {result}）。"
    )


def _windows_local_app_data_known_folder() -> Path:
    """Resolve the physical per-user LocalAppData folder through Windows."""

    path_pointer = ctypes.c_wchar_p()
    try:
        get_known_folder_path = ctypes.windll.shell32.SHGetKnownFolderPath
        get_known_folder_path.argtypes = (
            ctypes.POINTER(_Guid),
            wintypes.DWORD,
            wintypes.HANDLE,
            ctypes.POINTER(ctypes.c_wchar_p),
        )
        get_known_folder_path.restype = ctypes.c_long
        result = get_known_folder_path(
            ctypes.byref(_FOLDERID_LOCAL_APP_DATA),
            _KF_FLAG_NO_PACKAGE_REDIRECTION,
            None,
            ctypes.byref(path_pointer),
        )
    except (AttributeError, OSError) as error:
        raise DataDirectoryUnavailableError(
            "无法读取 Windows 当前用户的本地应用数据目录。"
        ) from error

    try:
        if result != 0:
            raise DataDirectoryUnavailableError(
                f"无法读取 Windows 当前用户的本地应用数据目录（错误代码 {result}）。"
            )
        if not path_pointer.value:
            raise DataDirectoryUnavailableError(
                "Windows 返回的本地应用数据目录为空。"
            )
        return Path(path_pointer.value)
    finally:
        if path_pointer:
            ctypes.windll.ole32.CoTaskMemFree(
                ctypes.cast(path_pointer, ctypes.c_void_p)
            )


def resolve_app_paths(local_app_data: Path | None = None) -> AppPaths:
    """Resolve application paths below the Windows local application directory."""

    if local_app_data is None:
        if sys.platform == "win32":
            if _windows_process_has_package_identity():
                raise DataDirectoryUnavailableError(
                    "当前启动方式具有 Windows 软件包身份，可能重定向应用数据。"
                )
            local_app_data = _windows_local_app_data_known_folder()
        else:
            configured_path = os.environ.get("LOCALAPPDATA", "").strip()
            if not configured_path:
                raise DataDirectoryUnavailableError(
                    "LOCALAPPDATA is not configured"
                )
            local_app_data = Path(configured_path)

    root = local_app_data / "MindSpark"
    corpus = root / "corpus"
    return AppPaths(
        root=root,
        user_db=root / "user.db",
        backups=root / "backups",
        corpus=corpus,
        originals=corpus / "originals",
        works=corpus / "works",
        index_db=corpus / "index.db",
        logs=root / "logs",
    )


def _check_windows_data_location(paths: AppPaths) -> None:
    """Reject redirected reads and new writes before touching application data."""

    def check_location(path: Path) -> None:
        expected = path.absolute()
        actual = path.resolve(strict=True)
        if actual != expected:
            raise DataDirectoryUnavailableError(
                "当前启动方式把数据路径重定向到了其他位置：\n"
                f"请求位置：{expected}\n实际位置：{actual}\n"
                "程序没有迁移或创建应用数据。请从文件资源管理器启动应用。"
            )

    try:
        for root in (paths.root.with_name("PersonaAtlas"), paths.root):
            if root.exists():
                check_location(root)
        parent = paths.root.parent.absolute()
        while not parent.exists():
            if parent == parent.parent:
                raise OSError("应用数据目录没有可访问的父目录")
            parent = parent.parent
        # An existing parent can be physical while new child files are redirected.
        # The empty probe is deleted on close, including when location checks fail.
        with tempfile.NamedTemporaryFile(
            dir=parent, prefix=".mind-spark-path-check-",
        ) as probe:
            check_location(Path(probe.name))
    except DataDirectoryUnavailableError:
        raise
    except OSError as error:
        raise DataDirectoryUnavailableError(
            "无法确认统一数据目录的实际位置或写入权限：\n"
            f"{paths.root}\n程序没有迁移或创建应用数据。"
            "请从文件资源管理器启动应用，并确认目录权限。"
        ) from error


def ensure_app_directories(paths: AppPaths) -> None:
    """Move the previous brand's data before creating any new application files."""

    if sys.platform == "win32":
        _check_windows_data_location(paths)
    legacy_root = paths.root.with_name("PersonaAtlas")
    if legacy_root.exists():
        if paths.root.exists():
            raise DataDirectoryUnavailableError(
                "发现两份应用数据目录，程序没有覆盖或合并：\n"
                f"{legacy_root}\n{paths.root}\n"
                "请先确认要保留的数据目录，再重新启动。"
            )
        try:
            # On Windows rename never overwrites an existing destination.
            legacy_root.rename(paths.root)
        except OSError as error:
            raise DataDirectoryUnavailableError(
                "无法迁移原有应用数据，程序没有创建空白替代目录：\n"
                f"{legacy_root} → {paths.root}\n"
                "请关闭旧应用及语料维护命令，确认目录权限后重试。"
            ) from error

    for directory in (
        paths.root,
        paths.backups,
        paths.originals,
        paths.works,
        paths.logs,
    ):
        directory.mkdir(parents=True, exist_ok=True)
