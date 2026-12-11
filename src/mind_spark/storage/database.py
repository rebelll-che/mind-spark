"""Creation and structural upgrades for the local user database."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
import os
from pathlib import Path
import shutil
import sqlite3

from mind_spark.paths import AppPaths, ensure_app_directories

Migration = Callable[[sqlite3.Connection], None]


class DatabaseMigrationError(RuntimeError):
    """Raised when the user database cannot be opened at the current version."""


def _create_schema_v1(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )


def _create_schema_v2(connection: sqlite3.Connection) -> None:
    statements = (
        """
        CREATE TABLE conversations (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE runs (
            id TEXT PRIMARY KEY,
            conversation_id TEXT NOT NULL
                REFERENCES conversations(id) ON DELETE CASCADE,
            user_message_id TEXT NOT NULL,
            final_message_id TEXT,
            status TEXT NOT NULL,
            error TEXT,
            started_at TEXT NOT NULL,
            completed_at TEXT
        )
        """,
        """
        CREATE TABLE messages (
            id TEXT PRIMARY KEY,
            conversation_id TEXT NOT NULL
                REFERENCES conversations(id) ON DELETE CASCADE,
            run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
            sequence INTEGER NOT NULL,
            kind TEXT NOT NULL,
            api_message_json TEXT NOT NULL,
            display_text TEXT,
            created_at TEXT NOT NULL,
            UNIQUE (conversation_id, sequence)
        )
        """,
        """
        CREATE TABLE evidence_claims (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            answer_message_id TEXT NOT NULL
                REFERENCES messages(id) ON DELETE CASCADE,
            position INTEGER NOT NULL,
            claim_text TEXT NOT NULL,
            kind TEXT NOT NULL,
            UNIQUE (answer_message_id, position)
        )
        """,
        """
        CREATE TABLE evidence_fragments (
            claim_id INTEGER NOT NULL
                REFERENCES evidence_claims(id) ON DELETE CASCADE,
            position INTEGER NOT NULL,
            fragment_id TEXT NOT NULL,
            snapshot_json TEXT NOT NULL,
            PRIMARY KEY (claim_id, position)
        )
        """,
        """
        CREATE TABLE trace_events (
            run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
            sequence INTEGER NOT NULL,
            kind TEXT NOT NULL,
            elapsed_ms INTEGER NOT NULL,
            payload_json TEXT NOT NULL,
            PRIMARY KEY (run_id, sequence)
        )
        """,
        """
        CREATE TABLE conversation_summaries (
            conversation_id TEXT PRIMARY KEY
                REFERENCES conversations(id) ON DELETE CASCADE,
            content TEXT NOT NULL,
            through_sequence INTEGER NOT NULL,
            created_at TEXT NOT NULL
        )
        """,
        """
        CREATE INDEX messages_conversation_sequence
            ON messages(conversation_id, sequence)
        """,
        """
        CREATE INDEX runs_conversation_started
            ON runs(conversation_id, started_at)
        """,
    )
    for statement in statements:
        connection.execute(statement)


def _create_schema_v3(connection: sqlite3.Connection) -> None:
    connection.execute(
        "ALTER TABLE messages ADD COLUMN metadata_json TEXT NOT NULL DEFAULT '{}'"
    )


def _create_schema_v4(connection: sqlite3.Connection) -> None:
    connection.execute(
        "ALTER TABLE trace_events ADD COLUMN duration_seconds REAL"
    )


def _create_schema_v5(connection: sqlite3.Connection) -> None:
    connection.execute(
        "ALTER TABLE conversations ADD COLUMN subject_id TEXT NOT NULL DEFAULT 'marxism'"
    )
    connection.execute(
        "ALTER TABLE conversations ADD COLUMN legacy_identity INTEGER NOT NULL DEFAULT 1"
    )


_MIGRATIONS: tuple[Migration, ...] = (
    _create_schema_v1,
    _create_schema_v2,
    _create_schema_v3,
    _create_schema_v4,
    _create_schema_v5,
)
CURRENT_SCHEMA_VERSION = len(_MIGRATIONS)


def _read_schema_version(database_path: Path) -> int:
    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(database_path)
        return connection.execute("PRAGMA user_version").fetchone()[0]
    except sqlite3.DatabaseError as error:
        raise DatabaseMigrationError(
            "the user database version could not be read"
        ) from error
    finally:
        if connection is not None:
            connection.close()


def _create_backup(database_path: Path, backups_directory: Path) -> Path:
    with closing(sqlite3.connect(database_path)) as source:
        return backup_open_database(source, backups_directory)


def backup_open_database(source: sqlite3.Connection, backups_directory: Path) -> Path:
    """Back up a source connection outside a write transaction."""

    timestamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")
    backup_path = backups_directory / f"user-{timestamp}.db"
    with closing(sqlite3.connect(backup_path)) as destination:
        source.backup(destination)
        destination.commit()
    return backup_path


def apply_user_migrations(
    connection: sqlite3.Connection,
    current_version: int,
    additional_migrations: tuple[Migration, ...] = (),
) -> None:
    """Apply existing migrations and any backend-specific increment in the caller's transaction."""

    migrations = _MIGRATIONS + additional_migrations
    for target_version, migration in enumerate(migrations[current_version:], start=current_version + 1):
        migration(connection)
        connection.execute(f"PRAGMA user_version = {target_version}")


def _restore_backup(backup_path: Path, database_path: Path) -> None:
    restore_path = database_path.with_name(f"{database_path.name}.restore")
    try:
        shutil.copy2(backup_path, restore_path)
        for suffix in ("-wal", "-shm"):
            Path(f"{database_path}{suffix}").unlink(missing_ok=True)
        os.replace(restore_path, database_path)
    except OSError as error:
        try:
            restore_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise DatabaseMigrationError("user database restore failed") from error


def initialize_user_database(paths: AppPaths) -> None:
    """Create or upgrade ``user.db``, restoring the old file on failure."""

    ensure_app_directories(paths)
    database_existed = paths.user_db.exists()
    current_version = _read_schema_version(paths.user_db) if database_existed else 0

    if current_version < 0:
        raise DatabaseMigrationError("the user database has an invalid version")
    if current_version > CURRENT_SCHEMA_VERSION:
        raise DatabaseMigrationError(
            "the user database was created by a newer Mind Spark version"
        )
    if current_version == CURRENT_SCHEMA_VERSION:
        return

    backup_path = (
        _create_backup(paths.user_db, paths.backups) if database_existed else None
    )
    connection = sqlite3.connect(paths.user_db, isolation_level=None)
    try:
        connection.execute("BEGIN IMMEDIATE")
        apply_user_migrations(connection, current_version)
        connection.commit()
    except Exception as error:
        connection.rollback()
        connection.close()
        if backup_path is not None:
            _restore_backup(backup_path, paths.user_db)
        else:
            paths.user_db.unlink(missing_ok=True)
        raise DatabaseMigrationError("user database upgrade failed") from error
    else:
        connection.close()
