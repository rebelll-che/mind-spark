from contextlib import closing
from pathlib import Path
import sqlite3

import pytest

from mind_spark.paths import resolve_app_paths
from mind_spark.storage import database


def read_schema_version(database_path: Path) -> int:
    with closing(sqlite3.connect(database_path)) as connection:
        return connection.execute("PRAGMA user_version").fetchone()[0]


def test_v4_upgrade_assigns_system_without_rewriting_history(tmp_path: Path):
    paths = resolve_app_paths(tmp_path)
    paths.root.mkdir(parents=True)
    tables = ("settings", "runs", "messages", "evidence_claims",
              "evidence_fragments", "trace_events", "conversation_summaries")
    with closing(sqlite3.connect(paths.user_db)) as connection:
        for migration in (database._create_schema_v1, database._create_schema_v2,
                          database._create_schema_v3, database._create_schema_v4):
            migration(connection)
        connection.execute("PRAGMA user_version = 4")
        connection.execute("INSERT INTO conversations VALUES ('old', '旧标题', 'created', 'updated')")
        connection.execute("INSERT INTO runs (id, conversation_id, user_message_id, final_message_id, status, started_at) VALUES ('run', 'old', 'user', 'answer', 'completed', 'started')")
        for sequence, message_id, kind, raw in (
            (0, "user", "user", '{"role":"user","content":"旧问题"}'),
            (1, "answer", "assistant_final", '{"role":"assistant","content":"我是马克思。"}'),
        ):
            connection.execute("INSERT INTO messages (id, conversation_id, run_id, sequence, kind, api_message_json, display_text, created_at) VALUES (?, 'old', 'run', ?, ?, ?, ?, 'created')", (message_id, sequence, kind, raw, raw))
        connection.execute("INSERT INTO evidence_claims VALUES (1, 'answer', 0, '旧判断', 'citation')")
        connection.execute("INSERT INTO evidence_fragments VALUES (1, 0, 'frag_kept', '{\"text\":\"原文\"}')")
        connection.execute("INSERT INTO trace_events VALUES ('run', 0, 'model_response', 15, '{\"content\":\"原始输出\"}', 0.015)")
        connection.execute("INSERT INTO conversation_summaries VALUES ('old', '旧人物口吻摘要', 0, 'created')")
        before = {table: connection.execute(f"SELECT * FROM {table}").fetchall() for table in tables}
        connection.commit()
    database.initialize_user_database(paths)
    database.initialize_user_database(paths)
    with closing(sqlite3.connect(paths.user_db)) as connection:
        assert connection.execute("SELECT id,title,created_at,updated_at,subject_id,legacy_identity FROM conversations").fetchall() == [
            ("old", "旧标题", "created", "updated", "marxism", 1)
        ]
        assert {table: connection.execute(f"SELECT * FROM {table}").fetchall() for table in tables} == before
    backups = list(paths.backups.glob("user-*.db"))
    assert len(backups) == 1
    assert read_schema_version(backups[0]) == 4


def test_initialize_user_database_creates_current_schema(tmp_path: Path) -> None:
    paths = resolve_app_paths(tmp_path)

    database.initialize_user_database(paths)

    assert paths.user_db.is_file()
    assert read_schema_version(paths.user_db) == database.CURRENT_SCHEMA_VERSION
    with closing(sqlite3.connect(paths.user_db)) as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
    assert {
        "settings",
        "conversations",
        "runs",
        "messages",
        "evidence_claims",
        "evidence_fragments",
        "trace_events",
        "conversation_summaries",
    } <= tables
    with closing(sqlite3.connect(paths.user_db)) as connection:
        trace_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(trace_events)")
        }
    assert "duration_seconds" in trace_columns


def test_v3_upgrade_adds_optional_trace_duration_and_preserves_old_trace(
    tmp_path: Path,
) -> None:
    paths = resolve_app_paths(tmp_path)
    paths.root.mkdir(parents=True)
    with closing(sqlite3.connect(paths.user_db)) as connection:
        database._create_schema_v1(connection)
        database._create_schema_v2(connection)
        database._create_schema_v3(connection)
        connection.execute("PRAGMA user_version = 3")
        connection.execute(
            "INSERT INTO conversations VALUES (?, ?, ?, ?)",
            ("conv-old", "旧对话", "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00"),
        )
        connection.execute(
            "INSERT INTO runs (id, conversation_id, user_message_id, status, started_at) "
            "VALUES (?, ?, ?, ?, ?)",
            ("run-old", "conv-old", "msg-old", "failed", "2026-01-01T00:00:00+00:00"),
        )
        connection.execute(
            "INSERT INTO trace_events VALUES (?, ?, ?, ?, ?)",
            ("run-old", 0, "error", 25, '{"message":"旧记录"}'),
        )
        connection.commit()

    database.initialize_user_database(paths)

    assert read_schema_version(paths.user_db) == database.CURRENT_SCHEMA_VERSION
    assert len(list(paths.backups.glob("user-*.db"))) == 1
    with closing(sqlite3.connect(paths.user_db)) as connection:
        row = connection.execute(
            "SELECT payload_json, duration_seconds FROM trace_events WHERE run_id = ?",
            ("run-old",),
        ).fetchone()
    assert row == ('{"message":"旧记录"}', None)


def test_upgrade_backs_up_existing_database_and_preserves_data(
    tmp_path: Path,
) -> None:
    paths = resolve_app_paths(tmp_path)
    paths.root.mkdir(parents=True)
    with closing(sqlite3.connect(paths.user_db)) as connection:
        connection.execute("CREATE TABLE existing_data (value TEXT NOT NULL)")
        connection.execute("INSERT INTO existing_data VALUES ('keep me')")
        connection.commit()

    database.initialize_user_database(paths)

    backups = list(paths.backups.glob("user-*.db"))
    assert len(backups) == 1
    assert read_schema_version(backups[0]) == 0
    assert read_schema_version(paths.user_db) == database.CURRENT_SCHEMA_VERSION
    with closing(sqlite3.connect(paths.user_db)) as connection:
        value = connection.execute("SELECT value FROM existing_data").fetchone()
    assert value == ("keep me",)


def test_failed_upgrade_restores_original_database_and_stops_startup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths = resolve_app_paths(tmp_path)
    paths.root.mkdir(parents=True)
    with closing(sqlite3.connect(paths.user_db)) as connection:
        connection.execute("CREATE TABLE existing_data (value TEXT NOT NULL)")
        connection.execute("INSERT INTO existing_data VALUES ('original')")
        connection.commit()

    def failing_migration(connection: sqlite3.Connection) -> None:
        connection.execute("CREATE TABLE incomplete_change (value TEXT)")
        connection.commit()
        raise RuntimeError("deliberate migration failure")

    monkeypatch.setattr(database, "_MIGRATIONS", (failing_migration,))

    with pytest.raises(database.DatabaseMigrationError, match="upgrade failed"):
        database.initialize_user_database(paths)

    assert read_schema_version(paths.user_db) == 0
    with closing(sqlite3.connect(paths.user_db)) as connection:
        value = connection.execute("SELECT value FROM existing_data").fetchone()
        incomplete_table = connection.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'table' AND name = 'incomplete_change'"
        ).fetchone()
    assert value == ("original",)
    assert incomplete_table is None
    assert len(list(paths.backups.glob("user-*.db"))) == 1


def test_restore_failure_does_not_overwrite_the_current_database(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_path = tmp_path / "user.db"
    backup_path = tmp_path / "backup.db"
    database_path.write_bytes(b"current database contents")
    backup_path.write_bytes(b"known good backup")

    def failing_copy(source: Path, destination: Path) -> None:
        Path(destination).write_bytes(b"partial copy")
        raise OSError("deliberate copy failure")

    monkeypatch.setattr(database.shutil, "copy2", failing_copy)

    with pytest.raises(database.DatabaseMigrationError, match="restore failed"):
        database._restore_backup(backup_path, database_path)

    assert database_path.read_bytes() == b"current database contents"
    assert not (tmp_path / "user.db.restore").exists()


def test_negative_schema_version_stops_startup(tmp_path: Path) -> None:
    paths = resolve_app_paths(tmp_path)
    paths.root.mkdir(parents=True)
    with closing(sqlite3.connect(paths.user_db)) as connection:
        connection.execute("PRAGMA user_version = -1")
        connection.commit()

    with pytest.raises(database.DatabaseMigrationError, match="invalid"):
        database.initialize_user_database(paths)

    assert read_schema_version(paths.user_db) == -1
    assert not list(paths.backups.glob("user-*.db"))
