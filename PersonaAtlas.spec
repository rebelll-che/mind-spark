# PyInstaller build description for the Windows folder package.

from PyInstaller.utils.hooks import collect_data_files
from pathlib import Path
import shiboken6


datas = collect_data_files("jieba")
hiddenimports = [
    "keyring.backends.Windows",
    "keyring.backends.chainer",
    "keyring.backends.fail",
]
binaries = [
    (
        str(Path(shiboken6.__file__).with_name("shiboken6.abi3.dll")),
        "PySide6",
    )
]

analysis = Analysis(
    ["src/persona_atlas/main.py"],
    pathex=["src"],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
# PyInstaller can accidentally collect Poppler's private ICU DLL from the
# Codex runtime PATH. Qt 6 expects the Windows system ICU shim instead.
analysis.binaries = [
    item
    for item in analysis.binaries
    if item[0].lower() not in {"icuuc.dll", "icudt78.dll"}
]
python_archive = PYZ(analysis.pure)
executable = EXE(
    python_archive,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="PersonaAtlas",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
bundle = COLLECT(
    executable,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="PersonaAtlas",
)
