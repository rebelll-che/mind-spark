"""Own the database connection and migrate its records before accepting requests."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing, contextmanager
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import os
from pathlib import Path
import sqlite3
from uuid import uuid4

from mind_spark.paths import AppPaths, ensure_app_directories
from mind_spark.storage.database import (
    CURRENT_SCHEMA_VERSION,
    DatabaseMigrationError,
    apply_user_migrations,
    backup_open_database,
)


BACKEND_SCHEMA_VERSION = CURRENT_SCHEMA_VERSION + 1


class LocalDataBusyError(DatabaseMigrationError):
    """The backend could not establish exclusive access to the user database."""


@dataclass(frozen=True, slots=True)
class LocalData:
    connection: sqlite3.Connection
    user_id: str


@contextmanager
def _directory_lock(path: Path) -> Iterator[None]:
    with path.open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt

                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise LocalDataBusyError("the user data directory is already open") from error
        yield


class _WindowsProcess(ctypes.Structure):
    _fields_ = [("process_id", wintypes.DWORD), ("started", wintypes.FILETIME)]


class _WindowsResourceOwner(ctypes.Structure):
    _fields_ = [
        ("process", _WindowsProcess),
        ("app_name", wintypes.WCHAR * 256),
        ("service_name", wintypes.WCHAR * 64),
        ("app_type", ctypes.c_int),
        ("app_status", wintypes.ULONG),
        ("session_id", wintypes.DWORD),
        ("restartable", wintypes.BOOL),
    ]


def _windows_file_owners(*paths: Path) -> set[int]:
    """List processes that have any of the given files open."""

    manager = ctypes.WinDLL("Rstrtmgr.dll")
    session = wintypes.DWORD()
    session_key = ctypes.create_unicode_buffer(33)
    register_paths = (wintypes.LPCWSTR * len(paths))(*map(str, paths))
    if manager.RmStartSession(ctypes.byref(session), 0, session_key) != 0:
        raise LocalDataBusyError("could not check which process owns the user database")
    try:
        if manager.RmRegisterResources(session, len(paths), register_paths, 0, None, 0, None) != 0:
            raise LocalDataBusyError("could not register the user database for an occupancy check")
        count = wintypes.UINT()
        required = wintypes.UINT()
        reason = wintypes.DWORD()
        owners = None
        # Another process can briefly open or close the file while the list is resized.
        for _ in range(3):
            result = manager.RmGetList(
                session, ctypes.byref(required), ctypes.byref(count), owners, ctypes.byref(reason),
            )
            if result == 0:
                return set() if owners is None else {
                    item.process.process_id for item in owners[:count.value]
                }
            if result != 234:  # ERROR_MORE_DATA
                break
            count.value = required.value
            owners = (_WindowsResourceOwner * count.value)()
        raise LocalDataBusyError("could not obtain a stable list of user database owners")
    finally:
        manager.RmEndSession(session)


def _check_legacy_owners(*files: Path) -> None:
    if os.name == "nt" and (existing := tuple(path for path in files if path.is_file())):
        if _windows_file_owners(*existing) - {os.getpid()}:
            raise LocalDataBusyError("close the old program before migrating the user database")


def _migrate_to_v6(connection: sqlite3.Connection) -> None:
    user_id = uuid4().hex
    connection.execute("INSERT INTO settings (key, value) VALUES ('local_user_id', ?)", (user_id,))
    connection.execute("ALTER TABLE conversations ADD COLUMN owner_id TEXT NOT NULL DEFAULT ''")
    connection.execute("UPDATE conversations SET owner_id = ?", (user_id,))
    connection.execute("CREATE INDEX conversations_owner ON conversations (owner_id)")
    connection.execute(
        """CREATE TABLE run_submissions (
            owner_id TEXT NOT NULL,
            submission_id TEXT NOT NULL,
            request_fingerprint TEXT NOT NULL,
            conversation_id TEXT NOT NULL,
            user_message_id TEXT NOT NULL,
            run_id TEXT NOT NULL,
            PRIMARY KEY (owner_id, submission_id)
        )"""
    )
    # v0.3.0 checks the version on a different connection from the one it writes
    # with. A stale startup cannot write if its connection lacks this function.
    tables = (
        "settings", "conversations", "runs", "messages", "evidence_claims",
        "evidence_fragments", "trace_events", "conversation_summaries",
    )
    for table in tables:
        for operation in ("INSERT", "UPDATE", "DELETE"):
            connection.execute(
                f"CREATE TRIGGER guard_{table}_{operation.lower()} BEFORE {operation} ON {table} "
                "BEGIN SELECT mindspark_writer_version(); END"
            )


@contextmanager
def open_local_data(paths: AppPaths, *, directories_ready: bool = False) -> Iterator[LocalData]:
    """Hold the SQLite connection on one thread until that backend closes."""

    if not directories_ready:
        ensure_app_directories(paths)
    with _directory_lock(paths.root / "backend.lock"):
        existed = paths.user_db.is_file()
        # v0.3.0 holds this log from before its initial database version check.
        legacy_log = paths.logs / "app.log"
        if not existed:
            _check_legacy_owners(legacy_log)
        with closing(sqlite3.connect(paths.user_db, timeout=0)) as connection:
            connection.create_function("mindspark_writer_version", 0, lambda: BACKEND_SCHEMA_VERSION)
            try:
                connection.execute("PRAGMA foreign_keys = ON")
                connection.execute("PRAGMA locking_mode = EXCLUSIVE")
                connection.execute("BEGIN EXCLUSIVE")
                connection.commit()
            except sqlite3.OperationalError as error:
                if error.sqlite_errorcode in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
                    raise LocalDataBusyError("the user database is already open") from error
                raise DatabaseMigrationError("the user database could not be opened") from error

            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if not 0 <= version <= BACKEND_SCHEMA_VERSION:
                raise DatabaseMigrationError("the user database schema is not supported")
            if version < BACKEND_SCHEMA_VERSION:
                _check_legacy_owners(paths.user_db, legacy_log)
                try:
                    if existed:
                        backup_open_database(connection, paths.backups)
                    connection.execute("BEGIN EXCLUSIVE")
                    with connection:
                        apply_user_migrations(connection, version, (_migrate_to_v6,))
                except Exception as error:
                    raise DatabaseMigrationError("the user database migration failed") from error

            identity = connection.execute("SELECT value FROM settings WHERE key = 'local_user_id'").fetchone()
            if not identity or not identity[0]:
                raise DatabaseMigrationError("the local user identity is missing")
            yield LocalData(connection, identity[0])
