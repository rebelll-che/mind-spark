"""Exercise TurnExecution with the real retrieval pipeline, storage, and workspace UI."""

from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path

from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import QLabel

from mind_spark.corpus.indexing import build_index
from mind_spark.llm.client import ModelDelta, ToolCallDelta
from mind_spark.llm.settings import ModelSettings
from mind_spark.paths import resolve_app_paths
from mind_spark.server import runs
from mind_spark.server.runs import TurnExecution
from mind_spark.storage.conversations import ConversationStore
from mind_spark.storage.database import initialize_user_database
from mind_spark.ui.main_window import MainWindow
from mind_spark.ui.messages import AssistantMessage


def displayed_widgets(window, widget_type):
    return [
        widget
        for index in range(window.message_layout.count())
        if isinstance(widget := window.message_layout.itemAt(index).widget(), widget_type)
    ]


def test_search_tool_citation_and_reopen(tmp_path, qtbot, monkeypatch):
    paths = resolve_app_paths(tmp_path)
    (paths.corpus / "guides/marxism").mkdir(parents=True, exist_ok=True)
    (paths.corpus / "guides/expression-guide.md").write_text("共同表达指引", encoding="utf-8")
    (paths.corpus / "guides/marxism/overview.md").write_text("马克思主义简介", encoding="utf-8")
    initialize_user_database(paths)
    external_index = os.environ.get("MINDSPARK_TEST_CORPUS_INDEX")
    if external_index:
        paths = replace(paths, index_db=Path(external_index))
    else:
        source = b"reviewed source"
        digest = sha256(source).hexdigest()
        relative = f"originals/{digest}.txt"
        (paths.corpus / relative).parent.mkdir(parents=True, exist_ok=True)
        (paths.corpus / relative).write_bytes(source)
        paths.works.mkdir(parents=True, exist_ok=True)
        (paths.works / "sample.md").write_text(
            f"""---
title: 异化劳动测试
authors: [卡尔·马克思]
edition: 测试版
dates: {{written: 1844}}
text_status: 正文
source: 测试来源
source_file: {relative}
source_sha256: "{digest}"
checked_on: 2026-11-03
---
# 异化劳动

异化劳动涉及劳动者同劳动产品的关系。
""",
            encoding="utf-8",
        )
        build_index(paths.works, paths.index_db, paths.corpus)

    calls = []
    seen = {}
    answer = "这段原文讨论异化劳动。"

    class Client:
        def __init__(self, *_):
            pass

        def count_stream_input(self, messages, tools):
            return 100

        def stream(self, messages, tools):
            calls.append(messages)
            tool_messages = [m for m in messages if m["role"] == "tool"]
            if not tool_messages:
                yield ModelDelta(
                    None,
                    None,
                    tool_calls=(
                        ToolCallDelta(
                            0,
                            "real-search",
                            "function",
                            "search_corpus",
                            '{"query":"异化劳动"}',
                        ),
                    ),
                    finish_reason="tool_calls",
                )
                return
            tool_message = tool_messages[-1]
            assert tool_message["tool_call_id"] == "real-search"
            result = json.loads(tool_message["content"])
            fragment = result["fragments"][0]
            assert "异化" in fragment["text"]
            assert "index_piece_id" not in tool_message["content"]
            if seen:
                assert fragment == seen
            seen.update(fragment)
            yield ModelDelta(
                None,
                None,
                content=f"{answer}[^{fragment['fragment_id']}]",
                finish_reason="stop",
            )

    monkeypatch.setattr(runs, "DeepSeekClient", Client)
    store = ConversationStore(paths.user_db)
    conversation, started = store.start_new_conversation("marxism", "请查一下异化劳动")
    execution = TurnExecution(
        paths,
        ModelSettings(enabled=True),
        "test-key",
        (),
        {"role": "user", "content": "请查一下异化劳动"},
        None,
        subject_id="marxism",
    )
    outcome = execution.run()
    assert outcome.status == "completed" and outcome.result is not None
    store.complete_run(
        started.run_id,
        outcome.result.api_messages,
        outcome.result.response,
        outcome.result.trace,
        message_metadata=outcome.result.message_metadata,
        summary_update=outcome.result.summary_update,
    )

    run = store.list_runs(conversation.id)[-1]
    assert run.final_message_id
    [tool_event] = [e for e in store.load_trace(run.id) if e.kind == "tool_result"]
    assert tool_event.payload["result"]["fragments"][0] == seen
    [claim] = store.load_evidence(run.final_message_id)
    assert claim.fragments[0].snapshot["fragment_id"] == seen["fragment_id"]
    assert claim.fragments[0].snapshot["text"] == seen["text"]
    final_message = next(
        message
        for message in store.load_messages(conversation.id)
        if message.id == run.final_message_id
    )
    assert final_message.display_text == answer
    assert final_message.api_message["content"] == f"{answer}[^{seen['fragment_id']}]"
    store.close()

    reopened_store = ConversationStore(paths.user_db)
    reopened = MainWindow(paths, reopened_store)
    reopened.resize(1280, 800)
    qtbot.addWidget(reopened)
    reopened.show()
    reopened.reload_conversations(select_id=conversation.id)
    [widget] = displayed_widgets(reopened, AssistantMessage)
    assert widget.visible_text() == answer + "1"

    widget.evidence_panel.toggle_button.click()
    assert reopened._evidence_workspace.isVisible()
    excerpt_label = reopened._evidence_workspace.findChild(QLabel, "sourceExcerpt")
    assert excerpt_label is not None
    excerpt = QTextDocument()
    excerpt.setHtml(excerpt_label.text())
    assert "异化劳动涉及劳动者同劳动产品的关系。" in excerpt.toPlainText()

    history = reopened_store.load_messages(conversation.id)
    next_started = reopened_store.start_run(conversation.id, "继续解释刚才那一段")
    follow_execution = TurnExecution(
        paths,
        ModelSettings(enabled=True),
        "test-key",
        history,
        {"role": "user", "content": "继续解释刚才那一段"},
        None,
        subject_id="marxism",
    )
    follow_outcome = follow_execution.run()
    assert follow_outcome.status == "completed" and follow_outcome.result is not None
    reopened_store.complete_run(
        next_started.run_id,
        follow_outcome.result.api_messages,
        follow_outcome.result.response,
        follow_outcome.result.trace,
        message_metadata=follow_outcome.result.message_metadata,
        summary_update=follow_outcome.result.summary_update,
    )
    assert len(calls) == 3
    assert all(e.kind != "tool_result" for e in reopened_store.load_trace(next_started.run_id))
    reopened.close()
