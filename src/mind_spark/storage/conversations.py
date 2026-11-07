"""Read and write local conversations as short main-thread transactions."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
import json
from pathlib import Path
import sqlite3
from typing import TYPE_CHECKING, Any, Sequence
from uuid import uuid4

from mind_spark.agent.final_response import CITATION_MARKER, FinalResponse
from mind_spark.agent.runner import (
    LegacyTraceEvent,
    TraceEvent,
    TraceKind,
    TraceRecord,
    execution_limit_notice,
)
from mind_spark.llm.settings import ModelSettings, SettingsError, read_settings, write_settings
from mind_spark.thought_systems import DEFAULT_SUBJECT_ID, get_thought_system

if TYPE_CHECKING:
    from mind_spark.agent.context import ConversationSummary


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


_SECRET_FIELD_NAMES = {
    "authorization",
    "api_key",
    "apikey",
    "api-key",
    "access_token",
    "access-token",
    "credentials",
}


def redact_authentication(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: (
                "[REDACTED]"
                if str(key).casefold() in _SECRET_FIELD_NAMES
                else redact_authentication(item)
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact_authentication(item) for item in value]
    if isinstance(value, tuple):
        return [redact_authentication(item) for item in value]
    return value


@dataclass(frozen=True, slots=True)
class Conversation:
    id: str
    title: str
    created_at: str
    updated_at: str
    subject_id: str = DEFAULT_SUBJECT_ID
    legacy_identity: bool = False


@dataclass(frozen=True, slots=True)
class RunStart:
    run_id: str
    user_message_id: str


@dataclass(frozen=True, slots=True)
class StoredMessage:
    id: str
    run_id: str
    sequence: int
    kind: str
    api_message: dict[str, Any]
    display_text: str | None
    created_at: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class StoredRun:
    id: str
    conversation_id: str
    user_message_id: str
    final_message_id: str | None
    status: str
    error: str | None
    started_at: str
    completed_at: str | None
    failure_code: str | None = None
    failure_details: dict[str, Any] = field(default_factory=dict)

    @property
    def duration_seconds(self) -> float | None:
        if self.status != "completed" or self.completed_at is None:
            return None
        started = datetime.fromisoformat(self.started_at)
        completed = datetime.fromisoformat(self.completed_at)
        return max(0.0, (completed - started).total_seconds())


@dataclass(frozen=True, slots=True)
class StoredEvidenceFragment:
    fragment_id: str
    snapshot: dict[str, Any]


@dataclass(frozen=True, slots=True)
class StoredEvidenceClaim:
    claim_text: str
    kind: str
    fragments: tuple[StoredEvidenceFragment, ...]


@dataclass(frozen=True, slots=True)
class StoredSummary:
    content: str
    through_sequence: int
    created_at: str


@dataclass(frozen=True, slots=True)
class StoredModelConfiguration:
    settings: ModelSettings
    key_revision: int
    tested_signature: str | None

    @property
    def connection_tested(self) -> bool:
        return self.tested_signature == self.settings.connection_signature(
            self.key_revision
        )


class ConversationStore:
    """Own one SQLite connection; callers must keep it on the UI thread."""

    def __init__(self, database_path: Path) -> None:
        self._database_path = database_path
        self.settings_path = database_path.parent / "settings.json"
        self._connection = sqlite3.connect(database_path)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")

    def close(self) -> None:
        self._connection.close()

    def load_execution_limit_notice(self, run_id: str, *, completed: bool) -> str:
        row = self._connection.execute(
            """SELECT payload_json FROM trace_events WHERE run_id=? AND kind='error'
               AND json_extract(payload_json, '$.code')='react_iteration_limit' LIMIT 1""",
            (run_id,),
        ).fetchone()
        if row is None:
            return ""
        return execution_limit_notice(
            (TraceEvent(0, TraceKind.ERROR, 0, json.loads(row[0])),), completed=completed,
        )

    def _insert_conversation(self, title: str, subject_id: str) -> Conversation:
        get_thought_system(subject_id)
        timestamp = _now()
        conversation = Conversation(
            _id("conv"), title.strip() or "新对话", timestamp, timestamp, subject_id,
        )
        self._connection.execute(
            """INSERT INTO conversations
               (id, title, created_at, updated_at, subject_id, legacy_identity)
               VALUES (?, ?, ?, ?, ?, 0)""",
            (conversation.id, conversation.title, timestamp, timestamp, subject_id),
        )
        return conversation

    def create_conversation(
        self, title: str = "新对话", *, subject_id: str = DEFAULT_SUBJECT_ID,
    ) -> Conversation:
        with self._connection:
            return self._insert_conversation(title, subject_id)

    def start_new_conversation(
        self, subject_id: str, user_content: str,
    ) -> tuple[Conversation, RunStart]:
        with self._connection:
            conversation = self._insert_conversation("新对话", subject_id)
            started = self._insert_run(conversation.id, user_content)
            saved = self.get_conversation(conversation.id)
            assert saved is not None
            return saved, started

    @staticmethod
    def _conversation_from_row(row: sqlite3.Row) -> Conversation:
        return Conversation(
            row["id"], row["title"], row["created_at"], row["updated_at"],
            row["subject_id"], bool(row["legacy_identity"]),
        )

    def get_conversation(self, conversation_id: str) -> Conversation | None:
        row = self._connection.execute(
            "SELECT * FROM conversations WHERE id = ?", (conversation_id,)
        ).fetchone()
        if row is None:
            return None
        return self._conversation_from_row(row)

    def list_conversations(self) -> tuple[Conversation, ...]:
        rows = self._connection.execute(
            """
            SELECT conversations.*
            FROM conversations
            LEFT JOIN runs ON runs.conversation_id = conversations.id
            GROUP BY conversations.id
            ORDER BY conversations.updated_at DESC,
                     COALESCE(MAX(runs.rowid), 0) DESC,
                     conversations.rowid DESC
            """
        ).fetchall()
        return tuple(
            self._conversation_from_row(row)
            for row in rows
        )

    @staticmethod
    def _title_from_message(content: str) -> str:
        clean = " ".join(content.split())
        return clean if len(clean) <= 30 else f"{clean[:30]}…"

    def start_run(self, conversation_id: str, user_content: str) -> RunStart:
        with self._connection:
            return self._insert_run(conversation_id, user_content)

    def _insert_run(self, conversation_id: str, user_content: str) -> RunStart:
        if not user_content.strip():
            raise ValueError("user message must not be empty")
        run_id = _id("run")
        message_id = _id("msg")
        timestamp = _now()
        conversation = self._connection.execute(
            "SELECT title FROM conversations WHERE id = ?", (conversation_id,)
        ).fetchone()
        if conversation is None:
            raise KeyError("conversation does not exist")
        sequence = self._next_sequence(conversation_id)
        self._connection.execute(
            """INSERT INTO runs
               (id, conversation_id, user_message_id, status, started_at)
               VALUES (?, ?, ?, 'running', ?)""",
            (run_id, conversation_id, message_id, timestamp),
        )
        self._connection.execute(
            """INSERT INTO messages
               (id, conversation_id, run_id, sequence, kind,
                api_message_json, display_text, created_at)
               VALUES (?, ?, ?, ?, 'user', ?, ?, ?)""",
            (message_id, conversation_id, run_id, sequence,
             _json({"role": "user", "content": user_content}), user_content, timestamp),
        )
        title = conversation["title"]
        if title == "新对话" and sequence == 0:
            title = self._title_from_message(user_content)
        self._connection.execute(
            "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
            (title, timestamp, conversation_id),
        )
        return RunStart(run_id, message_id)

    def retry_run(self, run_id: str) -> RunStart:
        """Start another attempt for a failed question without duplicating it."""

        timestamp = _now()
        new_run_id = _id("run")
        with self._connection:
            original = self._connection.execute(
                """
                SELECT conversation_id, user_message_id, status
                FROM runs WHERE id = ?
                """,
                (run_id,),
            ).fetchone()
            if original is None:
                raise KeyError("run does not exist")
            if original["status"] not in {"failed", "cancelled"}:
                raise ValueError("only failed or cancelled runs can be retried")
            self._connection.execute(
                """
                INSERT INTO runs (
                    id, conversation_id, user_message_id, status, started_at
                ) VALUES (?, ?, ?, 'running', ?)
                """,
                (
                    new_run_id,
                    original["conversation_id"],
                    original["user_message_id"],
                    timestamp,
                ),
            )
            self._connection.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (timestamp, original["conversation_id"]),
            )
        return RunStart(new_run_id, original["user_message_id"])

    def _next_sequence(self, conversation_id: str) -> int:
        row = self._connection.execute(
            "SELECT COALESCE(MAX(sequence), -1) + 1 FROM messages WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchone()
        return int(row[0])

    @staticmethod
    def _message_kind(message: dict[str, Any], is_last: bool) -> str:
        role = message.get("role")
        if role == "tool":
            return "tool"
        if role == "assistant" and message.get("tool_calls"):
            return "assistant_tool"
        if role == "assistant" and is_last:
            return "assistant_final"
        raise ValueError("run contains an unsupported API message")

    def _save_trace(self, run_id: str, trace: Sequence[TraceEvent]) -> None:
        for event in trace:
            self._connection.execute(
                """
                INSERT INTO trace_events (
                    run_id, sequence, kind, elapsed_ms, payload_json,
                    duration_seconds
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    event.sequence,
                    event.kind,
                    event.elapsed_ms,
                    _json(redact_authentication(event.payload)),
                    event.duration_seconds,
                ),
            )

    def _save_summary(
        self,
        conversation_id: str,
        content: str,
        through_sequence: int,
        timestamp: str,
    ) -> None:
        if not content.strip():
            raise ValueError("conversation summary must not be empty")
        self._connection.execute(
            """
            INSERT INTO conversation_summaries VALUES (?, ?, ?, ?)
            ON CONFLICT(conversation_id) DO UPDATE SET
                content = excluded.content,
                through_sequence = excluded.through_sequence,
                created_at = excluded.created_at
            """,
            (
                conversation_id,
                content,
                through_sequence,
                timestamp,
            ),
        )

    @staticmethod
    def _validate_summary_trace(
        summary_update: ConversationSummary | None,
        trace: Sequence[TraceEvent],
    ) -> None:
        compressed = [
            event
            for event in trace
            if event.kind == TraceKind.CONTEXT_COMPRESSED
        ]
        if summary_update is None:
            if compressed:
                raise ValueError(
                    "context_compressed requires the matching summary update"
                )
            return
        if not compressed:
            raise ValueError(
                "summary update requires at least one context_compressed event"
            )
        if compressed[-1].payload.get("through_sequence") != (
            summary_update.through_sequence
        ):
            raise ValueError(
                "context_compressed position must match the summary update"
            )

    def complete_run(
        self,
        run_id: str,
        api_messages: Sequence[dict[str, Any]],
        response: FinalResponse,
        trace: Sequence[TraceEvent],
        *,
        message_metadata: Sequence[dict[str, Any]] | None = None,
        summary_update: ConversationSummary | None = None,
    ) -> str:
        if not api_messages:
            raise ValueError("completed run must include a final assistant message")
        self._validate_summary_trace(summary_update, trace)
        metadata_values = list(message_metadata or ({} for _ in api_messages))
        if len(metadata_values) != len(api_messages):
            raise ValueError("message metadata must align with API messages")
        timestamp = _now()
        with self._connection:
            run = self._connection.execute(
                "SELECT conversation_id, status FROM runs WHERE id = ?", (run_id,)
            ).fetchone()
            if run is None:
                raise KeyError("run does not exist")
            if run["status"] != "running":
                raise ValueError("run is not active")
            conversation_id = run["conversation_id"]
            sequence = self._next_sequence(conversation_id)
            final_message_id = ""
            for index, api_message in enumerate(api_messages):
                is_last = index == len(api_messages) - 1
                kind = self._message_kind(api_message, is_last)
                message_id = _id("msg")
                self._connection.execute(
                    """
                    INSERT INTO messages (
                        id, conversation_id, run_id, sequence, kind,
                        api_message_json, display_text, created_at, metadata_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        message_id,
                        conversation_id,
                        run_id,
                        sequence,
                        kind,
                        _json(api_message),
                        CITATION_MARKER.sub("", response.answer) if is_last else None,
                        timestamp,
                        _json(metadata_values[index]),
                    ),
                )
                sequence += 1
                if is_last:
                    final_message_id = message_id

            for claim_position, claim in enumerate(response.evidence):
                cursor = self._connection.execute(
                    """
                    INSERT INTO evidence_claims (
                        answer_message_id, position, claim_text, kind
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (final_message_id, claim_position, claim.claim_text, claim.kind),
                )
                claim_id = int(cursor.lastrowid)
                for fragment_position, fragment in enumerate(claim.fragments):
                    snapshot = fragment.to_snapshot_dict()
                    self._connection.execute(
                        "INSERT INTO evidence_fragments VALUES (?, ?, ?, ?)",
                        (
                            claim_id,
                            fragment_position,
                            fragment.fragment_id,
                            _json(snapshot),
                        ),
                    )
            if summary_update is not None:
                self._save_summary(
                    conversation_id,
                    summary_update.content,
                    summary_update.through_sequence,
                    timestamp,
                )
            self._save_trace(run_id, trace)
            self._connection.execute(
                """
                UPDATE runs
                SET final_message_id = ?, status = 'completed', completed_at = ?
                WHERE id = ?
                """,
                (final_message_id, timestamp, run_id),
            )
            self._connection.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (timestamp, conversation_id),
            )
        return final_message_id

    def fail_run(
        self,
        run_id: str,
        status: str,
        error: str | None,
        trace: Sequence[TraceEvent],
        *,
        summary_update: ConversationSummary | None = None,
    ) -> None:
        if status not in {"failed", "cancelled"}:
            raise ValueError("failed run status must be failed or cancelled")
        self._validate_summary_trace(summary_update, trace)
        timestamp = _now()
        with self._connection:
            row = self._connection.execute(
                "SELECT conversation_id, status FROM runs WHERE id = ?", (run_id,)
            ).fetchone()
            if row is None:
                raise KeyError("run does not exist")
            if row["status"] != "running":
                raise ValueError("run is not active")
            if summary_update is not None:
                self._save_summary(
                    row["conversation_id"],
                    summary_update.content,
                    summary_update.through_sequence,
                    timestamp,
                )
            self._save_trace(run_id, trace)
            stored_error = error
            if error is not None:
                for event in reversed(trace):
                    if event.kind != TraceKind.ERROR:
                        continue
                    code = event.payload.get("code")
                    details = event.payload.get("details")
                    if isinstance(code, str) and isinstance(details, dict):
                        stored_error = _json(
                            {
                                "format": "agent_error_v1",
                                "message": error,
                                "code": code,
                                "details": redact_authentication(details),
                            }
                        )
                    break
            self._connection.execute(
                """
                UPDATE runs SET status = ?, error = ?, completed_at = ? WHERE id = ?
                """,
                (status, stored_error, timestamp, run_id),
            )

    @staticmethod
    def _stored_run(row: sqlite3.Row) -> StoredRun:
        message = row["error"]
        code: str | None = None
        details: dict[str, Any] = {}
        if isinstance(message, str):
            try:
                value = json.loads(message)
            except json.JSONDecodeError:
                value = None
            if (
                isinstance(value, dict)
                and value.get("format") == "agent_error_v1"
                and isinstance(value.get("message"), str)
                and isinstance(value.get("code"), str)
                and isinstance(value.get("details"), dict)
            ):
                message = value["message"]
                code = value["code"]
                details = value["details"]
        return StoredRun(
            id=row["id"],
            conversation_id=row["conversation_id"],
            user_message_id=row["user_message_id"],
            final_message_id=row["final_message_id"],
            status=row["status"],
            error=message,
            started_at=row["started_at"],
            completed_at=row["completed_at"],
            failure_code=code,
            failure_details=details,
        )

    def load_messages(self, conversation_id: str) -> tuple[StoredMessage, ...]:
        rows = self._connection.execute(
            "SELECT * FROM messages WHERE conversation_id = ? ORDER BY sequence",
            (conversation_id,),
        ).fetchall()
        return tuple(
            StoredMessage(
                id=row["id"],
                run_id=row["run_id"],
                sequence=row["sequence"],
                kind=row["kind"],
                api_message=json.loads(row["api_message_json"]),
                display_text=row["display_text"],
                created_at=row["created_at"],
                metadata=json.loads(row["metadata_json"]),
            )
            for row in rows
        )

    def get_run(self, run_id: str) -> StoredRun:
        row = self._connection.execute(
            "SELECT * FROM runs WHERE id = ?", (run_id,)
        ).fetchone()
        if row is None:
            raise KeyError("run does not exist")
        return self._stored_run(row)

    def list_runs(self, conversation_id: str) -> tuple[StoredRun, ...]:
        rows = self._connection.execute(
            "SELECT * FROM runs WHERE conversation_id = ? ORDER BY started_at, rowid",
            (conversation_id,),
        ).fetchall()
        return tuple(
            self._stored_run(row)
            for row in rows
        )

    def compressed_user_message_ids(self, conversation_id: str) -> set[str]:
        rows = self._connection.execute(
            """
            SELECT DISTINCT runs.user_message_id
            FROM runs
            JOIN trace_events ON trace_events.run_id = runs.id
            WHERE runs.conversation_id = ? AND trace_events.kind = ?
            """,
            (conversation_id, TraceKind.CONTEXT_COMPRESSED.value),
        ).fetchall()
        return {row["user_message_id"] for row in rows}

    def recover_interrupted_runs(self) -> int:
        """Turn rows left running by an earlier process into retryable failures."""

        timestamp = _now()
        user_message = "应用上次运行时中断，可以重试。"
        details = {
            "error_type": "ProcessInterrupted",
            "message": "previous process ended before completion",
        }
        trace_payload = {
            "stage": "process_interrupted",
            "code": "unexpected_error",
            "message": details["message"],
            "details": details,
        }
        stored_error = _json(
            {
                "format": "agent_error_v1",
                "message": user_message,
                "code": "unexpected_error",
                "details": details,
            }
        )
        with self._connection:
            running = self._connection.execute(
                """
                SELECT runs.id,
                       COALESCE(MAX(trace_events.sequence), -1) + 1 AS next_sequence
                FROM runs
                LEFT JOIN trace_events ON trace_events.run_id = runs.id
                WHERE runs.status = 'running'
                GROUP BY runs.id
                """
            ).fetchall()
            for row in running:
                self._connection.execute(
                    """
                    INSERT INTO trace_events (
                        run_id, sequence, kind, elapsed_ms, payload_json,
                        duration_seconds
                    ) VALUES (?, ?, ?, ?, ?, NULL)
                    """,
                    (
                        row["id"],
                        row["next_sequence"],
                        TraceKind.ERROR.value,
                        0,
                        _json(trace_payload),
                    ),
                )
                self._connection.execute(
                    """
                    UPDATE runs
                    SET status = 'failed', error = ?, completed_at = ?
                    WHERE id = ?
                    """,
                    (stored_error, timestamp, row["id"]),
                )
        return len(running)

    def load_reasoning(self, run_id: str) -> str:
        """Read ordinary thinking text without loading full requests or tool results."""

        rows = self._connection.execute(
            """
            SELECT json_extract(payload_json, '$.reasoning_content') AS reasoning
            FROM trace_events
            WHERE run_id = ? AND kind = 'model_response'
              AND json_extract(payload_json, '$.purpose') = 'agent'
              AND json_type(payload_json, '$.completed') = 'true'
              AND json_type(payload_json, '$.reasoning_content') = 'text'
            ORDER BY sequence
            """,
            (run_id,),
        ).fetchall()
        return "\n\n".join(row["reasoning"] for row in rows if row["reasoning"])

    def load_trace(self, run_id: str) -> tuple[TraceRecord, ...]:
        rows = self._connection.execute(
            "SELECT * FROM trace_events WHERE run_id = ? ORDER BY sequence",
            (run_id,),
        ).fetchall()
        result: list[TraceRecord] = []
        for row in rows:
            try:
                kind = TraceKind(row["kind"])
            except ValueError:
                result.append(
                    LegacyTraceEvent(
                        sequence=row["sequence"],
                        kind=row["kind"],
                        elapsed_ms=row["elapsed_ms"],
                        payload=json.loads(row["payload_json"]),
                        duration_seconds=row["duration_seconds"],
                    )
                )
            else:
                result.append(
                    TraceEvent(
                        sequence=row["sequence"],
                        kind=kind,
                        elapsed_ms=row["elapsed_ms"],
                        payload=json.loads(row["payload_json"]),
                        duration_seconds=row["duration_seconds"],
                    )
                )
        return tuple(result)

    def load_evidence(
        self, answer_message_id: str
    ) -> tuple[StoredEvidenceClaim, ...]:
        claims = self._connection.execute(
            """
            SELECT * FROM evidence_claims
            WHERE answer_message_id = ? ORDER BY position
            """,
            (answer_message_id,),
        ).fetchall()
        result: list[StoredEvidenceClaim] = []
        for claim in claims:
            fragments = self._connection.execute(
                """
                SELECT * FROM evidence_fragments
                WHERE claim_id = ? ORDER BY position
                """,
                (claim["id"],),
            ).fetchall()
            result.append(
                StoredEvidenceClaim(
                    claim_text=claim["claim_text"],
                    kind=claim["kind"],
                    fragments=tuple(
                        StoredEvidenceFragment(
                            fragment_id=fragment["fragment_id"],
                            snapshot=json.loads(fragment["snapshot_json"]),
                        )
                        for fragment in fragments
                    ),
                )
            )
        return tuple(result)

    def load_summary(self, conversation_id: str) -> StoredSummary | None:
        row = self._connection.execute(
            "SELECT * FROM conversation_summaries WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchone()
        if row is None:
            return None
        return StoredSummary(
            content=row["content"],
            through_sequence=row["through_sequence"],
            created_at=row["created_at"],
        )

    def load_model_settings(self) -> StoredModelConfiguration:
        row = self._connection.execute(
            "SELECT value FROM settings WHERE key = 'model_connection'"
        ).fetchone()
        value = json.loads(row["value"]) if row is not None else {}
        if not isinstance(value, dict):
            raise ValueError("saved model settings are invalid")
        key_revision = value.get("key_revision", 0)
        tested_signature = value.get("tested_signature")
        if not isinstance(key_revision, int) or not isinstance(
            tested_signature, (str, type(None))
        ):
            raise ValueError("saved model settings are invalid")
        legacy = "provider" in value
        if self.settings_path.exists():
            settings = read_settings(self.settings_path)
        elif legacy or row is None:
            if legacy and value["provider"] != "deepseek":
                raise SettingsError("旧配置中的供应商不受支持")
            settings = ModelSettings(**{
                key: value[key] for key in asdict(ModelSettings()) if key in value
            })
            if legacy:
                backup_dir = self._database_path.parent / "backups"
                backup_dir.mkdir(exist_ok=True)
                backup_path = backup_dir / f"user-settings-{datetime.now(UTC):%Y%m%d-%H%M%S-%f}.db"
                with sqlite3.connect(backup_path) as backup:
                    self._connection.backup(backup)
            write_settings(self.settings_path, settings)
            settings = read_settings(self.settings_path)
        else:
            raise SettingsError(f"配置文件 {self.settings_path} 不存在，请恢复该文件。")
        if legacy:
            self._write_connection_state(key_revision, tested_signature)
        return StoredModelConfiguration(
            settings,
            key_revision,
            tested_signature,
        )

    def _write_model_settings(
        self,
        settings: ModelSettings,
        key_revision: int,
        tested_signature: str | None,
    ) -> None:
        previous = read_settings(self.settings_path)
        changed = previous != settings
        if changed:
            write_settings(self.settings_path, settings)
        try:
            self._write_connection_state(key_revision, tested_signature)
        except Exception:
            if changed:
                write_settings(self.settings_path, previous)
            raise

    def _write_connection_state(self, key_revision: int, tested_signature: str | None) -> None:
        value = {"key_revision": key_revision, "tested_signature": tested_signature}
        with self._connection:
            self._connection.execute(
                """
                INSERT INTO settings (key, value) VALUES ('model_connection', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (_json(value),),
            )

    def save_model_settings(
        self,
        settings: ModelSettings,
        *,
        key_revision: int,
    ) -> None:
        current = self.load_model_settings()
        signature = settings.connection_signature(key_revision)
        tested_signature = (
            current.tested_signature
            if current.tested_signature == signature
            else None
        )
        self._write_model_settings(
            settings,
            key_revision,
            tested_signature,
        )

    def mark_model_connection_tested(
        self,
        settings: ModelSettings,
        *,
        key_revision: int,
    ) -> None:
        self._write_model_settings(
            settings,
            key_revision,
            settings.connection_signature(key_revision),
        )

    def rename_conversation(self, conversation_id: str, title: str) -> None:
        title = title.strip()
        if not title:
            raise ValueError("conversation title must not be empty")
        with self._connection:
            changed = self._connection.execute(
                "UPDATE conversations SET title = ? WHERE id = ?",
                (title, conversation_id),
            )
            if changed.rowcount == 0:
                raise KeyError("conversation does not exist")

    def delete_conversation(self, conversation_id: str) -> None:
        with self._connection:
            self._connection.execute(
                "DELETE FROM conversations WHERE id = ?", (conversation_id,)
            )
