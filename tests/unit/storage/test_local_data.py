from contextlib import closing
import sqlite3
import subprocess
import sys

import pytest

from mind_spark.paths import resolve_app_paths
from mind_spark.server import local_data
from mind_spark.storage.conversations import ConversationStore
from mind_spark.storage.database import DatabaseMigrationError, initialize_user_database


def _create_legacy_conversation(paths):
    initialize_user_database(paths)
    with closing(ConversationStore(paths.user_db)) as store:
        return store.create_conversation("旧会话").id


def test_local_data_adopts_history_once_and_backs_up_old_schema(tmp_path):
    paths = resolve_app_paths(tmp_path)
    conversation_id = _create_legacy_conversation(paths)
    with local_data.open_local_data(paths) as data:
        identity = data.user_id
        assert data.connection.execute("SELECT id, owner_id FROM conversations").fetchone() == (
            conversation_id, identity,
        )
        assert data.connection.execute("PRAGMA user_version").fetchone() == (6,)
    with local_data.open_local_data(paths) as reopened:
        assert reopened.user_id == identity

    backup, = paths.backups.glob("user-*.db")
    with closing(sqlite3.connect(backup)) as old:
        assert old.execute("PRAGMA user_version").fetchone() == (5,)
        assert old.execute("SELECT title FROM conversations").fetchone() == ("旧会话",)


def test_failed_migration_rolls_back_without_overwriting_old_database(tmp_path, monkeypatch):
    paths = resolve_app_paths(tmp_path)
    conversation_id = _create_legacy_conversation(paths)
    old_migration = local_data._migrate_to_v6

    def fail_after_writing(connection):
        old_migration(connection)
        raise RuntimeError("simulated migration failure")

    monkeypatch.setattr(local_data, "_migrate_to_v6", fail_after_writing)
    with pytest.raises(DatabaseMigrationError, match="migration"):
        with local_data.open_local_data(paths):
            pytest.fail("migration did not report failure")

    with closing(sqlite3.connect(paths.user_db)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (5,)
        assert connection.execute("SELECT id FROM conversations").fetchone() == (conversation_id,)
        fields = {column[1] for column in connection.execute("PRAGMA table_info(conversations)")}
        assert "owner_id" not in fields
    assert len(tuple(paths.backups.glob("user-*.db"))) == 1


def test_user_data_directory_rejects_second_backend(tmp_path):
    paths = resolve_app_paths(tmp_path)
    with local_data.open_local_data(paths):
        with pytest.raises(local_data.LocalDataBusyError):
            with local_data.open_local_data(paths):
                pytest.fail("another backend opened the same directory")


def test_legacy_startup_between_schema_check_and_store_open_cannot_write_v6(tmp_path):
    paths = resolve_app_paths(tmp_path)
    conversation_id = _create_legacy_conversation(paths)
    # The old window checks the version on a short connection, then opens the store.
    initialize_user_database(paths)
    with local_data.open_local_data(paths) as data:
        data.connection.execute("UPDATE conversations SET title = '新版改名' WHERE id = ?", (conversation_id,))
        data.connection.commit()

    with closing(ConversationStore(paths.user_db)) as legacy:
        with pytest.raises(sqlite3.OperationalError, match="mindspark_writer_version"):
            legacy.create_conversation("未归属会话")
        with pytest.raises(sqlite3.OperationalError, match="mindspark_writer_version"):
            legacy.start_run(conversation_id, "旧窗口误写")

    with local_data.open_local_data(paths) as data:
        assert data.connection.execute("SELECT title FROM conversations").fetchall() == [("新版改名",)]
        assert data.connection.execute("SELECT count(*) FROM runs").fetchone() == (0,)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Restart Manager integration")
def test_windows_detects_an_idle_legacy_connection_in_another_process(tmp_path):
    paths = resolve_app_paths(tmp_path)
    _create_legacy_conversation(paths)
    command = [sys.executable, "-c", (
        "import sqlite3,sys; conn=sqlite3.connect(sys.argv[1]); "
        "conn.execute('select count(*) from conversations').fetchone(); "
        "print('ready', flush=True); sys.stdin.read(); conn.close()"
    ), str(paths.user_db)]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as legacy:
        try:
            assert legacy.stdout.readline().strip() == b"ready"
            with pytest.raises(local_data.LocalDataBusyError):
                with local_data.open_local_data(paths):
                    pytest.fail("migration crossed a legacy connection")
            assert not tuple(paths.backups.glob("user-*.db"))
        finally:
            legacy.stdin.close()
            legacy.wait(timeout=10)
    with local_data.open_local_data(paths):
        pass


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Restart Manager integration")
def test_windows_rejects_legacy_startup_before_first_database_creation(tmp_path):
    from mind_spark.paths import ensure_app_directories

    paths = resolve_app_paths(tmp_path)
    ensure_app_directories(paths)
    command = [sys.executable, "-c", (
        "import sys; log=open(sys.argv[1], 'a', encoding='utf-8'); "
        "print('ready', flush=True); sys.stdin.read(); log.close()"
    ), str(paths.logs / "app.log")]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as legacy:
        try:
            assert legacy.stdout.readline().strip() == b"ready"
            with pytest.raises(local_data.LocalDataBusyError):
                with local_data.open_local_data(paths):
                    pytest.fail("a v0.3.0 process could still be preparing the first database")
            assert not paths.user_db.exists()
        finally:
            legacy.stdin.close()
            legacy.wait(timeout=10)

    with local_data.open_local_data(paths) as data:
        assert data.connection.execute("PRAGMA user_version").fetchone() == (6,)
