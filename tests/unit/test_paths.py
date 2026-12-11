from pathlib import Path

import pytest

from mind_spark import paths as app_paths
from mind_spark.paths import (
    DataDirectoryUnavailableError,
    ensure_app_directories,
    resolve_app_paths,
)


def test_resolve_app_paths_uses_mind_spark_under_local_app_data(
    tmp_path: Path,
) -> None:
    paths = resolve_app_paths(tmp_path)

    assert paths.root == tmp_path / "MindSpark"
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

    assert paths.root == canonical_local / "MindSpark"
    assert not (sandbox_local / "MindSpark").exists()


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

    assert paths.root == expected_local / "MindSpark"
    assert paths.root != tmp_path / "rewritten" / "MindSpark"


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

    with pytest.raises(DataDirectoryUnavailableError, match="启动环境受限"):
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


def test_old_data_moves_intact_before_new_directories_are_created(tmp_path):
    old = tmp_path / "PersonaAtlas"
    contents = {
        "user.db": b"existing database",
        "settings.json": b'{"model":"configured"}',
        "corpus/originals/work/source.txt": b"source unchanged",
        "corpus/works/work.md": b"markdown unchanged",
        "corpus/index.db": b"existing index",
        "logs/app.log": b"historical logs",
        "backups/user.db": b"backup unchanged",
    }
    for relative, content in contents.items():
        file = old / relative
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(content)
    paths = resolve_app_paths(tmp_path)
    assert old.is_dir()  # Resolving paths must not perform the migration.
    assert not (tmp_path / "MindSpark").exists()

    ensure_app_directories(paths)
    ensure_app_directories(resolve_app_paths(tmp_path))

    assert not old.exists()
    assert {str(p.relative_to(paths.root)).replace("\\", "/"): p.read_bytes()
            for p in paths.root.rglob("*") if p.is_file()} == contents


def test_old_and_new_data_conflict_leaves_both_untouched(tmp_path):
    old, new = tmp_path / "PersonaAtlas", tmp_path / "MindSpark"
    for directory, content in ((old, b"old"), (new, b"new")):
        directory.mkdir()
        (directory / "user.db").write_bytes(content)

    with pytest.raises(DataDirectoryUnavailableError) as caught:
        ensure_app_directories(resolve_app_paths(tmp_path))

    assert str(old) in str(caught.value) and str(new) in str(caught.value)
    assert (old / "user.db").read_bytes() == b"old"
    assert (new / "user.db").read_bytes() == b"new"
    assert not (new / "corpus").exists()


def test_failed_directory_move_keeps_old_data_without_empty_replacement(tmp_path, monkeypatch):
    old = tmp_path / "PersonaAtlas"
    old.mkdir()
    (old / "user.db").write_bytes(b"history")

    def locked(*args):
        raise PermissionError("directory is in use")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", locked)
        with pytest.raises(DataDirectoryUnavailableError, match="关闭"):
            ensure_app_directories(resolve_app_paths(tmp_path))
        assert (old / "user.db").read_bytes() == b"history"
        assert not (tmp_path / "MindSpark").exists()

    ensure_app_directories(resolve_app_paths(tmp_path))
    assert (tmp_path / "MindSpark" / "user.db").read_bytes() == b"history"


@pytest.mark.parametrize("folder_name", ["PersonaAtlas", "MindSpark"])
def test_redirected_existing_root_stops_before_migration_or_writes(
    tmp_path, monkeypatch, folder_name,
):
    root = tmp_path / folder_name
    root.mkdir()
    (root / "user.db").write_bytes(b"preserved history")
    original_resolve = Path.resolve

    def redirected(path, *args, **kwargs):
        if path == root:
            return tmp_path / "private-cache" / folder_name
        return original_resolve(path, *args, **kwargs)

    monkeypatch.setattr(app_paths.sys, "platform", "win32")
    monkeypatch.setattr(Path, "resolve", redirected)
    with pytest.raises(DataDirectoryUnavailableError, match="数据目录访问"):
        ensure_app_directories(resolve_app_paths(tmp_path))

    assert list(tmp_path.iterdir()) == [root]
    assert list(root.iterdir()) == [root / "user.db"]
    assert (root / "user.db").read_bytes() == b"preserved history"


def test_redirected_new_file_stops_first_start_without_leaving_probe(
    tmp_path, monkeypatch,
):
    original_resolve = Path.resolve

    def redirected(path, *args, **kwargs):
        if path.name.startswith(".mind-spark-path-check-"):
            return tmp_path / "private-cache" / path.name
        return original_resolve(path, *args, **kwargs)

    monkeypatch.setattr(app_paths.sys, "platform", "win32")
    monkeypatch.setattr(Path, "resolve", redirected)
    with pytest.raises(DataDirectoryUnavailableError, match="数据目录访问"):
        ensure_app_directories(resolve_app_paths(tmp_path))

    assert list(tmp_path.iterdir()) == []


def test_location_probe_permission_failure_does_not_create_application_data(
    tmp_path, monkeypatch,
):
    import tempfile

    def denied(*args, **kwargs):
        raise PermissionError("not writable")

    monkeypatch.setattr(app_paths.sys, "platform", "win32")
    monkeypatch.setattr(tempfile, "NamedTemporaryFile", denied)
    with pytest.raises(DataDirectoryUnavailableError):
        ensure_app_directories(resolve_app_paths(tmp_path))

    assert list(tmp_path.iterdir()) == []


def test_successful_location_check_leaves_only_application_directory(tmp_path):
    ensure_app_directories(resolve_app_paths(tmp_path))
    assert list(tmp_path.iterdir()) == [tmp_path / "MindSpark"]


@pytest.mark.parametrize("existing_root", [False, True])
def test_location_resolution_error_preserves_data_and_cleans_probe(
    tmp_path, monkeypatch, existing_root,
):
    paths = resolve_app_paths(tmp_path)
    if existing_root:
        paths.root.mkdir()
        (paths.root / "user.db").write_bytes(b"preserved history")
    original_resolve = Path.resolve

    def denied(path, *args, **kwargs):
        if path == paths.root or path.name.startswith(".mind-spark-path-check-"):
            raise PermissionError("cannot resolve actual location")
        return original_resolve(path, *args, **kwargs)

    monkeypatch.setattr(app_paths.sys, "platform", "win32")
    monkeypatch.setattr(Path, "resolve", denied)
    with pytest.raises(DataDirectoryUnavailableError):
        ensure_app_directories(paths)

    assert list(tmp_path.iterdir()) == ([paths.root] if existing_root else [])
    if existing_root:
        assert list(paths.root.iterdir()) == [paths.root / "user.db"]
        assert paths.user_db.read_bytes() == b"preserved history"


@pytest.mark.skipif(app_paths.sys.platform != "win32", reason="Windows path comparison")
def test_windows_case_only_path_difference_is_not_redirection(tmp_path, monkeypatch):
    paths = resolve_app_paths(tmp_path)
    original_resolve = Path.resolve

    def upper_case(path, *args, **kwargs):
        return Path(str(original_resolve(path, *args, **kwargs)).upper())

    monkeypatch.setattr(Path, "resolve", upper_case)
    ensure_app_directories(paths)

    assert paths.works.is_dir()
    assert list(tmp_path.iterdir()) == [paths.root]
