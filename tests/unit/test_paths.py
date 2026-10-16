from pathlib import Path

import pytest

from persona_atlas import paths as app_paths
from persona_atlas.paths import (
    DataDirectoryUnavailableError,
    ensure_app_directories,
    resolve_app_paths,
)


def test_resolve_app_paths_uses_persona_atlas_under_local_app_data(
    tmp_path: Path,
) -> None:
    paths = resolve_app_paths(tmp_path)

    assert paths.root == tmp_path / "PersonaAtlas"
    assert paths.user_db == paths.root / "user.db"
    assert paths.backups == paths.root / "backups"
    assert paths.corpus == paths.root / "corpus"
    assert paths.originals == paths.corpus / "originals"
    assert paths.works == paths.corpus / "works"
    assert paths.index_db == paths.corpus / "index.db"
    assert paths.logs == paths.root / "logs"


def test_windows_default_ignores_rewritten_local_app_data(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    canonical_local = tmp_path / "canonical"
    sandbox_local = tmp_path / "sandbox"
    monkeypatch.setattr(app_paths.sys, "platform", "win32")
    monkeypatch.setattr(
        app_paths,
        "_windows_process_has_package_identity",
        lambda: False,
    )
    monkeypatch.setattr(
        app_paths,
        "_windows_local_app_data_known_folder",
        lambda: canonical_local,
    )
    monkeypatch.setenv("LOCALAPPDATA", str(sandbox_local))

    paths = resolve_app_paths()

    assert paths.root == canonical_local / "PersonaAtlas"
    assert not (sandbox_local / "PersonaAtlas").exists()


@pytest.mark.skipif(app_paths.sys.platform != "win32", reason="Windows only")
def test_windows_default_uses_the_physical_known_folder(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    if app_paths._windows_process_has_package_identity():
        pytest.skip("packaged processes are rejected by design")

    expected_local = app_paths._windows_local_app_data_known_folder()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "rewritten"))

    paths = resolve_app_paths()

    assert paths.root == expected_local / "PersonaAtlas"
    assert paths.root != tmp_path / "rewritten" / "PersonaAtlas"


def test_windows_packaged_process_is_rejected_before_path_lookup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path_was_resolved = False

    def record_path_lookup() -> Path:
        nonlocal path_was_resolved
        path_was_resolved = True
        return Path("unused")

    monkeypatch.setattr(app_paths.sys, "platform", "win32")
    monkeypatch.setattr(
        app_paths,
        "_windows_process_has_package_identity",
        lambda: True,
    )
    monkeypatch.setattr(
        app_paths,
        "_windows_local_app_data_known_folder",
        record_path_lookup,
    )

    with pytest.raises(DataDirectoryUnavailableError, match="软件包身份"):
        resolve_app_paths()

    assert not path_was_resolved


def test_non_windows_default_requires_local_app_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(app_paths.sys, "platform", "linux")
    monkeypatch.delenv("LOCALAPPDATA", raising=False)

    with pytest.raises(DataDirectoryUnavailableError, match="LOCALAPPDATA"):
        resolve_app_paths()


def test_ensure_app_directories_creates_directories_without_database_files(
    tmp_path: Path,
) -> None:
    paths = resolve_app_paths(tmp_path)

    ensure_app_directories(paths)

    assert paths.root.is_dir()
    assert paths.backups.is_dir()
    assert paths.originals.is_dir()
    assert paths.works.is_dir()
    assert paths.logs.is_dir()
    assert not paths.user_db.exists()
    assert not paths.index_db.exists()
