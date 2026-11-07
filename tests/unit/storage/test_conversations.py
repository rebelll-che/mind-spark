from pathlib import Path
from dataclasses import asdict, replace
import json
import sqlite3

import pytest

from mind_spark.agent.context import ConversationSummary
from mind_spark.agent.final_response import EvidenceClaim, FinalResponse
from mind_spark.agent.runner import AgentRunner, LegacyTraceEvent, TraceEvent, TraceKind
from mind_spark.paths import resolve_app_paths
from mind_spark.llm.settings import ModelSettings
from mind_spark.llm.settings import SettingsError
from mind_spark.llm.client import ModelDelta
from mind_spark.retrieval.search import CorpusFragment
from mind_spark.storage.conversations import ConversationStore
from mind_spark.storage import conversations
from mind_spark.storage.database import initialize_user_database


def fragment() -> CorpusFragment:
    return CorpusFragment(
        fragment_id="frag_1234567890abcdef",
        text="劳动的对象是人的类生活的对象化。",
        title="1844年经济学哲学手稿",
        authors=("卡尔·马克思",),
        contributors=({"name": "测试译者", "role": "译者"},),
        edition="测试版",
        dates={"written": "1844"},
        text_status="complete",
        heading_path=("异化劳动",),
        paragraph_start=1,
        paragraph_end=1,
        character_start=0,
        character_end=17,
        page_start=2,
        page_end=2,
        work_path="works/manuscripts.md",
        source_file="originals/manuscripts/source.pdf",
        source_sha256="a" * 64,
    )


def create_store(tmp_path: Path) -> ConversationStore:
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    return ConversationStore(paths.user_db)


def test_rename_persists_without_changing_activity_order_or_messages(tmp_path):
    store = create_store(tmp_path)
    first, _ = store.start_new_conversation("marxism", "这是第一条问题")
    store.create_conversation("另一个会话")
    before = store.get_conversation(first.id)
    messages = store.load_messages(first.id)
    order = [chat.id for chat in store.list_conversations()]

    store.rename_conversation(first.id, "  我的讨论  ")

    saved = ConversationStore(resolve_app_paths(tmp_path).user_db).get_conversation(first.id)
    assert saved.title == "我的讨论"
    assert (saved.created_at, saved.updated_at, saved.subject_id, saved.legacy_identity) == (
        before.created_at, before.updated_at, before.subject_id, before.legacy_identity,
    )
    assert store.load_messages(first.id) == messages
    assert [chat.id for chat in store.list_conversations()] == order
    store.start_run(first.id, "这是后续问题")
    assert store.get_conversation(first.id).title == "我的讨论"
    store.rename_conversation(first.id, "新对话")
    store.start_run(first.id, "即使名称为新对话也不能覆盖手动名")
    assert store.get_conversation(first.id).title == "新对话"


@pytest.mark.parametrize("title", ["", "   "])
def test_rename_rejects_blank_name(tmp_path, title):
    store = create_store(tmp_path)
    chat = store.create_conversation("原名称")
    with pytest.raises(ValueError):
        store.rename_conversation(chat.id, title)
    assert store.get_conversation(chat.id).title == "原名称"


def test_rename_missing_conversation_does_not_change_others(tmp_path):
    store = create_store(tmp_path)
    chat = store.create_conversation("保留")
    with pytest.raises(KeyError):
        store.rename_conversation("missing", "新名称")
    assert store.get_conversation(chat.id).title == "保留"


def test_first_message_preserves_manual_title_on_preexisting_empty_chat(tmp_path):
    store = create_store(tmp_path)
    empty = store.create_conversation()
    store.rename_conversation(empty.id, "新对话")
    store.start_run(empty.id, "首问不能覆盖手动设置的名称")
    assert store.get_conversation(empty.id).title == "新对话"


def test_first_question_creates_one_system_conversation_and_persists_subject(tmp_path):
    store = create_store(tmp_path)
    conversation, started = store.start_new_conversation("marxism", "劳动为何异化？")
    assert conversation.subject_id == "marxism"
    assert conversation.legacy_identity is False
    assert len(store.list_conversations()) == 1
    messages = store.load_messages(conversation.id)
    assert [message.api_message for message in messages] == [
        {"role": "user", "content": "劳动为何异化？"}
    ]
    assert messages[0].run_id == started.run_id
    assert len(store.list_runs(conversation.id)) == 1
    store.close()
    reopened = ConversationStore(resolve_app_paths(tmp_path).user_db)
    assert reopened.get_conversation(conversation.id).subject_id == "marxism"
    assert reopened.list_conversations()[0].legacy_identity is False
    reopened.close()


def test_first_question_failure_rolls_back_conversation_and_run(tmp_path):
    store = create_store(tmp_path)
    store._connection.executescript("""
        CREATE TRIGGER reject_question BEFORE INSERT ON messages
        BEGIN SELECT RAISE(ABORT, 'cannot save question'); END;
    """)
    with pytest.raises(sqlite3.IntegrityError, match="cannot save question"):
        store.start_new_conversation("marxism", "不会留下空会话")
    assert store.list_conversations() == ()
    assert store._connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0
    assert store._connection.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 0
    store.close()


def test_model_settings_migrate_to_file_without_losing_history(tmp_path):
    store = create_store(tmp_path)
    conversation = store.create_conversation("保留历史")
    legacy = {"provider": "deepseek", "base_url": "https://api.deepseek.com/v1",
              "model": "deepseek-flash", "reasoning_effort": "low",
              "max_agent_iterations": 17, "enabled": True,
              "key_revision": 4, "tested_signature": None}
    store._connection.execute("INSERT INTO settings VALUES ('model_connection', ?)",
                              (json.dumps(legacy),))
    store._connection.commit()
    loaded = store.load_model_settings()
    paths = resolve_app_paths(tmp_path)
    saved = json.loads((paths.root / "settings.json").read_text(encoding="utf-8"))
    assert saved["max_agent_iterations"] == 17
    assert saved["max_auto_retries"] == 5
    assert saved["api_format"] == "openai"
    assert "provider" not in saved
    assert "key_revision" not in saved
    assert loaded.key_revision == 4
    remaining = json.loads(store._connection.execute(
        "SELECT value FROM settings WHERE key='model_connection'").fetchone()[0])
    assert set(remaining) == {"key_revision", "tested_signature"}
    assert list(paths.backups.glob("user-settings-*.db"))
    assert store.get_conversation(conversation.id).title == "保留历史"
    saved["max_auto_retries"] = 0
    (paths.root / "settings.json").write_text(json.dumps(saved), encoding="utf-8")
    assert store.load_model_settings().settings.max_auto_retries == 0
    store.close()


def test_invalid_settings_file_does_not_fallback_or_break_history(tmp_path):
    store = create_store(tmp_path)
    conversation = store.create_conversation("可阅读")
    path = resolve_app_paths(tmp_path).root / "settings.json"
    path.write_text("not json", encoding="utf-8")
    with pytest.raises(SettingsError, match="settings.json"):
        store.load_model_settings()
    assert store.get_conversation(conversation.id).title == "可阅读"
    assert path.read_text(encoding="utf-8") == "not json"
    store.close()


def test_migration_resumes_after_file_written_but_db_cleanup_failed(tmp_path, monkeypatch):
    store = create_store(tmp_path)
    legacy = {**asdict(ModelSettings(max_agent_iterations=16)), "key_revision": 2}
    legacy.pop("api_format", None)
    legacy["provider"] = "deepseek"
    store._connection.execute("INSERT INTO settings VALUES ('model_connection', ?)", (json.dumps(legacy),))
    store._connection.commit()
    original = store._write_connection_state
    def fail(*args):
        raise sqlite3.OperationalError("test failure")
    monkeypatch.setattr(store, "_write_connection_state", fail)
    with pytest.raises(sqlite3.OperationalError):
        store.load_model_settings()
    assert store.settings_path.exists()
    monkeypatch.setattr(store, "_write_connection_state", original)
    assert store.load_model_settings().settings.max_agent_iterations == 16
    remaining = json.loads(store._connection.execute("SELECT value FROM settings WHERE key='model_connection'").fetchone()[0])
    assert remaining == {"key_revision": 2, "tested_signature": None}
    store.close()


def test_failed_file_migration_keeps_legacy_configuration(tmp_path, monkeypatch):
    store = create_store(tmp_path)
    legacy = {**asdict(ModelSettings(max_agent_iterations=19)), "key_revision": 3}
    legacy.pop("api_format", None)
    legacy["provider"] = "deepseek"
    store._connection.execute("INSERT INTO settings VALUES ('model_connection', ?)",
                              (json.dumps(legacy),))
    store._connection.commit()
    from mind_spark.llm import settings as settings_module
    def deny_replace(*args):
        raise PermissionError("locked")
    monkeypatch.setattr(settings_module.os, "replace", deny_replace)
    with pytest.raises(OSError):
        store.load_model_settings()
    saved = json.loads(store._connection.execute(
        "SELECT value FROM settings WHERE key='model_connection'").fetchone()[0])
    assert saved == legacy
    store.close()


def test_successful_run_preserves_api_messages_evidence_and_trace(
    tmp_path: Path,
) -> None:
    store = create_store(tmp_path)
    conversation = store.create_conversation()
    started = store.start_run(conversation.id, "解释异化劳动")
    material = fragment()
    assistant_tool = {
        "role": "assistant",
        "content": "",
        "reasoning_content": "先查材料",
        "tool_calls": [
            {
                "id": "call-1",
                "type": "function",
                "function": {
                    "name": "search_corpus",
                    "arguments": '{"query":"异化劳动"}',
                },
            }
        ],
    }
    tool = {
        "role": "tool",
        "tool_call_id": "call-1",
        "content": '{"fragments":[]}',
    }
    final_api = {
        "role": "assistant",
        "content": '{"answer":"这是回答","evidence":[]}',
        "reasoning_content": "形成回答",
    }
    response = FinalResponse(
        answer="这是回答",
        evidence=(
            EvidenceClaim(
                claim_text="这是回答",
                kind="direct",
                fragments=(material,),
            ),
        ),
    )
    trace = (
        TraceEvent(0, "model_request", 0, {"messages": [{"role": "user"}]}),
        TraceEvent(
            1,
            "model_response",
            12,
            {"content": "完整响应"},
            duration_seconds=1.25,
        ),
    )

    final_message_id = store.complete_run(
        started.run_id,
        [assistant_tool, tool, final_api],
        response,
        trace,
        message_metadata=[{}, {"corpus_digest": "digest-1"}, {}],
    )

    messages = store.load_messages(conversation.id)
    assert [message.api_message for message in messages] == [
        {"role": "user", "content": "解释异化劳动"},
        assistant_tool,
        tool,
        final_api,
    ]
    assert messages[-1].id == final_message_id
    assert messages[-1].display_text == "这是回答"
    assert messages[2].metadata == {"corpus_digest": "digest-1"}
    evidence = store.load_evidence(final_message_id)
    assert evidence[0].claim_text == "这是回答"
    assert evidence[0].fragments[0].fragment_id == material.fragment_id
    assert evidence[0].fragments[0].snapshot["source_file"] == material.source_file
    assert evidence[0].fragments[0].snapshot["source_sha256"] == material.source_sha256
    saved_trace = store.load_trace(started.run_id)
    assert [event.kind for event in saved_trace] == [
        "model_request",
        "model_response",
    ]
    assert saved_trace[0].duration_seconds is None
    assert saved_trace[1].duration_seconds == 1.25
    assert store.get_run(started.run_id).status == "completed"
    assert store.get_run(started.run_id).final_message_id == final_message_id
    store.close()


def test_multiline_model_json_survives_runner_save_and_reopen(tmp_path: Path) -> None:
    raw = (
        '{"answer":"第一行\n第二行","evidence":[{"claim_text":"第一行\n第二行",'
        '"type":"direct","fragment_ids":["frag_1234567890abcdef"]}]}'
    )

    class RecordedClient:
        def stream(self, messages, tools):
            yield ModelDelta("response-multiline", "test", content=raw[:18])
            yield ModelDelta(
                "response-multiline", "test", content=raw[18:], finish_reason="stop",
            )

    store = create_store(tmp_path)
    database_path = resolve_app_paths(tmp_path).user_db
    conversation = store.create_conversation()
    started = store.start_run(conversation.id, "解释材料")
    material = fragment()
    result = AgentRunner(RecordedClient(), search=None).run(
        [{"role": "user", "content": "解释材料"}],
        visible_fragments={material.fragment_id: material},
    )
    final_id = store.complete_run(
        started.run_id, result.messages[1:], result.response, result.trace,
        message_metadata=result.message_metadata[1:],
    )
    store.close()

    reopened = ConversationStore(database_path)
    try:
        saved = reopened.load_messages(conversation.id)
        assert saved[-1].display_text == "第一行\n第二行"
        assert saved[-1].api_message["content"] == raw
        evidence = reopened.load_evidence(final_id)
        assert evidence[0].claim_text == "第一行\n第二行"
        assert evidence[0].fragments[0].fragment_id == material.fragment_id
        trace = reopened.load_trace(started.run_id)
        response_event = next(event for event in trace if event.kind == TraceKind.MODEL_RESPONSE)
        assert response_event.payload["content"] == raw
        assert reopened.get_run(started.run_id).status == "completed"
    finally:
        reopened.close()


def test_completed_run_exposes_total_duration_from_saved_timestamps(
    tmp_path: Path,
    monkeypatch,
) -> None:
    store = create_store(tmp_path)
    conversation = store.create_conversation()
    timestamps = iter(
        (
            "2026-01-01T00:00:00+00:00",
            "2026-01-01T00:00:12.500000+00:00",
        )
    )
    monkeypatch.setattr(conversations, "_now", lambda: next(timestamps))
    started = store.start_run(conversation.id, "计时问题")
    store.complete_run(
        started.run_id,
        [{"role": "assistant", "content": '{"answer":"回答","evidence":[]}'}],
        FinalResponse("回答", ()),
        (),
    )

    assert store.get_run(started.run_id).duration_seconds == 12.5
    store.close()


def test_failed_run_keeps_user_message_and_trace_but_no_temporary_answer(
    tmp_path: Path,
) -> None:
    store = create_store(tmp_path)
    conversation = store.create_conversation()
    started = store.start_run(conversation.id, "没有完成的问题")
    trace = (
        TraceEvent(
            0,
            "error",
            9,
            {
                "code": "provider_error",
                "message": "network failed",
                "details": {
                    "source": "provider_exception",
                    "status_code": 401,
                },
            },
        ),
    )

    store.fail_run(started.run_id, "failed", "network failed", trace)

    messages = store.load_messages(conversation.id)
    assert [message.api_message for message in messages] == [
        {"role": "user", "content": "没有完成的问题"}
    ]
    run = store.get_run(started.run_id)
    assert run.status == "failed"
    assert run.error == "network failed"
    assert run.failure_code == "provider_error"
    assert run.failure_details == {
        "source": "provider_exception",
        "status_code": 401,
    }
    assert store.load_trace(started.run_id)[0].payload == {
        "code": "provider_error",
        "message": "network failed",
        "details": {
            "source": "provider_exception",
            "status_code": 401,
        },
    }
    store.close()


def test_run_outcome_and_new_summary_are_saved_in_one_transaction(
    tmp_path: Path,
) -> None:
    store = create_store(tmp_path)
    conversation = store.create_conversation()
    completed = store.start_run(conversation.id, "成功问题")

    store.complete_run(
        completed.run_id,
        [{"role": "assistant", "content": '{"answer":"回答","evidence":[]}'}],
        FinalResponse("回答", ()),
        (TraceEvent(0, "context_compressed", 1, {"through_sequence": 4}),),
        summary_update=ConversationSummary("成功前形成的摘要", 4),
    )

    summary = store.load_summary(conversation.id)
    assert summary is not None
    assert (summary.content, summary.through_sequence) == (
        "成功前形成的摘要",
        4,
    )

    failed = store.start_run(conversation.id, "失败问题")
    store.fail_run(
        failed.run_id,
        "failed",
        "模型失败",
        (TraceEvent(0, "context_compressed", 1, {"through_sequence": 7}),),
        summary_update=ConversationSummary("失败前形成的新摘要", 7),
    )

    summary = store.load_summary(conversation.id)
    assert summary is not None
    assert (summary.content, summary.through_sequence) == (
        "失败前形成的新摘要",
        7,
    )
    store.close()


def test_complete_run_saves_multiple_compressions_and_the_latest_summary(
    tmp_path: Path,
) -> None:
    store = create_store(tmp_path)
    conversation = store.create_conversation()
    started = store.start_run(conversation.id, "同一轮发生两次压缩")
    trace = (
        TraceEvent(0, "context_compressed", 1, {"through_sequence": 1}),
        TraceEvent(1, "context_compressed", 2, {"through_sequence": 3}),
    )

    store.complete_run(
        started.run_id,
        [{"role": "assistant", "content": '{"answer":"回答","evidence":[]}'}],
        FinalResponse("回答", ()),
        trace,
        summary_update=ConversationSummary("包含两次压缩后的最新摘要", 3),
    )

    saved = store.load_summary(conversation.id)
    assert saved is not None
    assert (saved.content, saved.through_sequence) == (
        "包含两次压缩后的最新摘要",
        3,
    )
    assert store.load_trace(started.run_id) == trace
    assert store.get_run(started.run_id).status == "completed"
    store.close()


def test_complete_run_rolls_back_summary_answer_and_status_together(
    tmp_path: Path,
    monkeypatch,
) -> None:
    store = create_store(tmp_path)
    conversation = store.create_conversation()
    started = store.start_run(conversation.id, "需要原子保存")

    def fail_trace(*_args, **_kwargs):
        raise OSError("trace unavailable")

    monkeypatch.setattr(store, "_save_trace", fail_trace)

    with pytest.raises(OSError, match="trace unavailable"):
        store.complete_run(
            started.run_id,
            [{"role": "assistant", "content": '{"answer":"回答","evidence":[]}'}],
            FinalResponse("回答", ()),
            (TraceEvent(0, "context_compressed", 1, {"through_sequence": 3}),),
            summary_update=ConversationSummary("不能单独留下", 3),
        )

    assert store.get_run(started.run_id).status == "running"
    assert [message.kind for message in store.load_messages(conversation.id)] == [
        "user"
    ]
    assert store.load_summary(conversation.id) is None
    store.close()


def test_retry_reuses_the_original_user_message(tmp_path: Path) -> None:
    store = create_store(tmp_path)
    conversation = store.create_conversation()
    first = store.start_run(conversation.id, "没有完成的问题")
    store.fail_run(first.run_id, "failed", "network failed", ())

    retried = store.retry_run(first.run_id)

    assert retried.user_message_id == first.user_message_id
    assert [message.display_text for message in store.load_messages(conversation.id)] == [
        "没有完成的问题"
    ]
    assert [run.user_message_id for run in store.list_runs(conversation.id)] == [
        first.user_message_id,
        first.user_message_id,
    ]
    store.close()


def test_context_compressed_cannot_be_saved_without_its_summary(
    tmp_path: Path,
) -> None:
    store = create_store(tmp_path)
    conversation = store.create_conversation()
    started = store.start_run(conversation.id, "不一致的压缩")

    with pytest.raises(ValueError, match="summary update"):
        store.fail_run(
            started.run_id,
            "failed",
            "测试",
            (
                TraceEvent(
                    0,
                    "context_compressed",
                    1,
                    {"through_sequence": 3},
                ),
            ),
        )

    assert store.get_run(started.run_id).status == "running"
    assert store.load_trace(started.run_id) == ()
    store.close()


def test_compressed_user_message_ids_are_selected_without_loading_payloads(
    tmp_path: Path,
) -> None:
    store = create_store(tmp_path)
    conversation = store.create_conversation()
    first = store.start_run(conversation.id, "压缩问题")
    store.fail_run(
        first.run_id,
        "failed",
        "测试",
        (TraceEvent(0, "context_compressed", 1, {"through_sequence": 3}),),
        summary_update=ConversationSummary("摘要", 3),
    )
    second = store.retry_run(first.run_id)
    store.fail_run(second.run_id, "failed", "重试", ())
    ordinary = store.start_run(conversation.id, "普通问题")
    store.fail_run(ordinary.run_id, "failed", "测试", ())

    assert store.compressed_user_message_ids(conversation.id) == {
        first.user_message_id
    }
    store.close()


def test_deleting_one_conversation_cascades_its_local_records_only(
    tmp_path: Path,
) -> None:
    store = create_store(tmp_path)
    first = store.create_conversation("第一段对话")
    second = store.create_conversation("第二段对话")
    first_run = store.start_run(first.id, "第一条消息")
    second_run = store.start_run(second.id, "第二条消息")
    store.fail_run(first_run.run_id, "cancelled", None, ())
    store.fail_run(second_run.run_id, "failed", "测试失败", ())

    store.delete_conversation(first.id)

    assert store.get_conversation(first.id) is None
    assert store.get_conversation(second.id) is not None
    assert store.load_messages(second.id)[0].display_text == "第二条消息"
    assert store.get_run(second_run.run_id).status == "failed"
    store.close()


def test_conversation_summary_is_replaced_in_one_current_row(tmp_path: Path) -> None:
    store = create_store(tmp_path)
    conversation = store.create_conversation()
    first = store.start_run(conversation.id, "第一次压缩")
    store.fail_run(
        first.run_id,
        "failed",
        "测试",
        (TraceEvent(0, "context_compressed", 1, {"through_sequence": 3}),),
        summary_update=ConversationSummary("第一份摘要", 3),
    )
    second = store.start_run(conversation.id, "第二次压缩")
    store.fail_run(
        second.run_id,
        "failed",
        "测试",
        (TraceEvent(0, "context_compressed", 1, {"through_sequence": 7}),),
        summary_update=ConversationSummary("更新后的摘要", 7),
    )

    summary = store.load_summary(conversation.id)
    assert summary is not None
    assert summary.content == "更新后的摘要"
    assert summary.through_sequence == 7
    store.delete_conversation(conversation.id)
    assert store.load_summary(conversation.id) is None
    store.close()


def test_trace_redacts_authentication_fields_before_writing(tmp_path: Path) -> None:
    store = create_store(tmp_path)
    conversation = store.create_conversation()
    started = store.start_run(conversation.id, "测试")
    trace = (
        TraceEvent(
            0,
            "model_request",
            1,
            {
                "Authorization": "Bearer secret-token",
                "nested": {"api_key": "secret-key", "content": "保留"},
            },
        ),
    )

    store.fail_run(started.run_id, "failed", "测试", trace)

    payload = store.load_trace(started.run_id)[0].payload
    assert payload == {
        "Authorization": "[REDACTED]",
        "nested": {"api_key": "[REDACTED]", "content": "保留"},
    }
    database_bytes = resolve_app_paths(tmp_path).user_db.read_bytes()
    assert b"secret-token" not in database_bytes
    assert b"secret-key" not in database_bytes
    store.close()


def test_model_settings_keep_only_current_connection_and_test_signature(
    tmp_path: Path,
) -> None:
    store = create_store(tmp_path)
    original = ModelSettings(reasoning_effort="low")

    store.save_model_settings(original, key_revision=1)
    assert not store.load_model_settings().connection_tested
    store.mark_model_connection_tested(original, key_revision=1)
    tested = store.load_model_settings()
    assert tested.settings == original
    assert tested.connection_tested

    changed_iterations = ModelSettings(
        reasoning_effort="low",
        max_agent_iterations=20,
    )
    store.save_model_settings(changed_iterations, key_revision=1)
    iteration_changed = store.load_model_settings()
    assert iteration_changed.settings == changed_iterations
    assert iteration_changed.connection_tested

    changed = ModelSettings(
        base_url="https://api.deepseek.com/v1",
        reasoning_effort="low",
    )
    store.save_model_settings(changed, key_revision=1)
    loaded = store.load_model_settings()
    assert loaded.settings == changed
    assert not loaded.connection_tested
    store.close()


def test_conversations_are_listed_by_recent_activity(tmp_path: Path) -> None:
    store = create_store(tmp_path)
    first = store.create_conversation("第一段")
    second = store.create_conversation("第二段")
    store.start_run(first.id, "更新第一段")

    listed = store.list_conversations()

    assert {item.id for item in listed} == {first.id, second.id}
    assert listed[0].id == first.id
    store.close()


def test_runs_are_listed_in_conversation_order(tmp_path: Path) -> None:
    store = create_store(tmp_path)
    conversation = store.create_conversation()
    first = store.start_run(conversation.id, "第一问")
    store.fail_run(first.run_id, "failed", "网络失败", ())
    second = store.start_run(conversation.id, "第二问")
    store.fail_run(second.run_id, "cancelled", None, ())

    runs = store.list_runs(conversation.id)

    assert [run.id for run in runs] == [first.run_id, second.run_id]
    assert [run.status for run in runs] == ["failed", "cancelled"]
    store.close()


def test_interrupted_running_rows_are_recovered_as_retryable_failures(
    tmp_path: Path,
) -> None:
    store = create_store(tmp_path)
    conversation = store.create_conversation()
    started = store.start_run(conversation.id, "中断的问题")
    store.close()

    reopened = ConversationStore(resolve_app_paths(tmp_path).user_db)
    recovered = reopened.recover_interrupted_runs()

    assert recovered == 1
    run = reopened.get_run(started.run_id)
    assert run.status == "failed"
    assert "中断" in run.error
    assert run.failure_code == "unexpected_error"
    assert run.failure_details == {
        "error_type": "ProcessInterrupted",
        "message": "previous process ended before completion",
    }
    trace = reopened.load_trace(started.run_id)
    assert trace[-1].kind == TraceKind.ERROR
    assert trace[-1].payload == {
        "stage": "process_interrupted",
        "code": "unexpected_error",
        "message": "previous process ended before completion",
        "details": {
            "error_type": "ProcessInterrupted",
            "message": "previous process ended before completion",
        },
    }
    reopened.close()


def test_legacy_trace_kind_remains_readable(tmp_path: Path) -> None:
    store = create_store(tmp_path)
    conversation = store.create_conversation()
    started = store.start_run(conversation.id, "旧运行")
    store._connection.execute(
        """
        INSERT INTO trace_events (
            run_id, sequence, kind, elapsed_ms, payload_json
        ) VALUES (?, ?, ?, ?, ?)
        """,
        (started.run_id, 0, "final_validation", 4, '{"passed":true}'),
    )
    store._connection.commit()

    event = store.load_trace(started.run_id)[0]

    assert isinstance(event, LegacyTraceEvent)
    assert event.kind == "final_validation"
    assert event.payload == {"passed": True}
    assert event.duration_seconds is None
    store.close()
