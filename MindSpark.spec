# PyInstaller build description for the Windows folder package.

from PyInstaller.utils.hooks import collect_data_files
from pathlib import Path
import os
import shiboken6


application_assets = [
    (str(path), "mind_spark/assets")
    for path in (Path("src") / "mind_spark" / "assets").iterdir()
    if path.is_file()
]
deepseek_resources = [
    (str(path), "mind_spark/llm/deepseek_v41")
    for path in (Path("src") / "mind_spark" / "llm" / "deepseek_v41").iterdir()
    if path.is_file() and path.name in {"tokenizer.json", "LICENSE"}
]
corpus_package = Path(os.environ.get("MINDSPARK_CORPUS_PACKAGE", "corpus-package")).resolve()
if not (corpus_package / "index.db").is_file():
    raise FileNotFoundError("A prebuilt corpus-package/index.db is required for a Mind Spark build")
corpus_assets = [
    (str(path), str(Path("corpus-package") / path.relative_to(corpus_package).parent))
    for path in corpus_package.rglob("*")
    if path.is_file()
]
backend_datas = (
    collect_data_files("jieba")
    + deepseek_resources
    + corpus_assets
)
backend_hiddenimports = [
    "keyring.backends.Windows",
    "keyring.backends.chainer",
    "keyring.backends.fail",
    "uvicorn.lifespan.off",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols.http.h11_impl",
]
binaries = [
    (
        str(Path(shiboken6.__file__).with_name("shiboken6.abi3.dll")),
        "PySide6",
    )
]

analysis = Analysis(
    ["src/mind_spark/main.py"],
    pathex=["src"],
    binaries=binaries,
    datas=application_assets,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["fastapi", "uvicorn", "jieba", "langgraph", "openai", "tokenizers", "keyring", "sqlite3"],
    noarchive=False,
    optimize=0,
)
# Prevent accidental collection of private ICU DLLs from external tool PATHs;
# Qt 6 expects the Windows system ICU shim instead.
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
    name="MindSpark",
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
    icon="src/mind_spark/assets/app-icon.ico",
)
backend_analysis = Analysis(
    ["src/mind_spark/server/main.py"],
    pathex=["src"],
    datas=backend_datas,
    hiddenimports=backend_hiddenimports,
    excludes=["PySide6", "shiboken6"],
    noarchive=False,
)
backend_executable = EXE(
    PYZ(backend_analysis.pure),
    backend_analysis.scripts,
    [],
    exclude_binaries=True,
    name="MindSparkBackend",
    console=True,
)
bundle = COLLECT(
    executable,
    backend_executable,
    analysis.binaries,
    analysis.datas,
    backend_analysis.binaries,
    backend_analysis.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="MindSpark",
)
