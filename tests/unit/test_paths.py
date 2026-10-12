from pathlib import Path

import pytest

from persona_atlas.paths import ensure_app_directories, resolve_app_paths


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


def test_resolve_app_paths_requires_local_app_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("LOCALAPPDATA", raising=False)

    with pytest.raises(RuntimeError, match="LOCALAPPDATA"):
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
