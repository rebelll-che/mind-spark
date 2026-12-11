"""Exercise real Runner, TurnExecution, persistence, and reopened chat with a scripted model."""

import json
from pathlib import Path

from mind_spark.agent.final_response import FinalResponse
from mind_spark.agent.runner import AgentRunner, TraceEvent
from mind_spark.agent.turn import AgentTurnResult
from mind_spark.llm.client import CheckerResult, ModelDelta, ToolCallDelta
from mind_spark.llm.settings import ModelSettings
from mind_spark.paths import resolve_app_paths
from mind_spark.retrieval.search import SearchResponse
from mind_spark.server.runs import TurnExecution
from mind_spark.storage.conversations import ConversationStore
from mind_spark.storage.database import initialize_user_database
from mind_spark.ui.main_window import MainWindow
from mind_spark.ui.messages import AssistantMessage, UserMessage


class TransientFailure(RuntimeError):
    status_code = 503


class ScriptedClient:
    def __init__(self):
        self.requests = 0
        self.checks = 0

    def build_checker_request(self, original_user_content, candidate_answer):
        return {
            "messages": [
                {"role": "user", "content": original_user_content},
                {"role": "assistant", "content": candidate_answer},
            ]
        }

    def stream(self, messages, tools):
        self.requests += 1
        if self.requests == 1:
            yield ModelDelta(None, None, reasoning_content="先想一想。")
            yield ModelDelta(None, None, content="这是工具轮中间文本。")
            yield ModelDelta(
                None,
                None,
                tool_calls=(
                    ToolCallDelta(0, "call-one", "function", "search_corpus", '{"query":"材料"}'),
                ),
                finish_reason="tool_calls",
            )
        elif self.requests == 2:
            yield ModelDelta(None, None, reasoning_content="断流的思考不应恢复。")
            raise TransientFailure("retry this request")
        elif self.requests == 3:
            yield ModelDelta(None, None, reasoning_content="整理已有材料。")
            yield ModelDelta(
                None,
                None,
                content=json.dumps({"answer": "被拒绝的候选回答", "evidence": []}),
                finish_reason="stop",
            )
        else:
            yield ModelDelta(None, None, reasoning_content="换个说法。")
            yield ModelDelta(None, None, content='{"answer":"正式')
            yield ModelDelta(None, None, content='回答","evidence":[]}', finish_reason="stop")

    def check_empty_evidence(self, original_user_content, candidate_answer):
        self.checks += 1
        decision = (
            {"decision": "retry", "feedback": "请勿虚构人物经历。"}
            if self.checks == 1
            else {"decision": "pass"}
        )
        return CheckerResult(
            json.dumps(decision),
            "checker",
            "fake",
            None,
            0,
            finish_reason="stop",
            reasoning_content="Checker 私有思考",
        )


class LocalSearch:
    def search(self, query):
        return SearchResponse(query, ())


def displayed_widgets(window, widget_type):
    return [
        widget
        for index in range(window.message_layout.count())
        if isinstance(widget := window.message_layout.itemAt(index).widget(), widget_type)
    ]


def test_stream_check_retry_and_reopen_use_same_reasoning(tmp_path: Path, qtbot):
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    client = ScriptedClient()

    def turn_factory(_paths, _settings, _key, *, subject_id, **callbacks):
        del subject_id
        runner = AgentRunner(client, LocalSearch(), retry_waiter=lambda _delay: False, **callbacks)

        class Turn:
            def execute(self, history, current_user_message, summary):
                del history, summary
                result = runner.run([current_user_message])
                return AgentTurnResult(
                    response=result.response,
                    api_messages=result.messages[1:],
                    message_metadata=result.message_metadata[1:],
                    summary_update=None,
                    trace=result.trace,
                )

        return Turn(), runner

    conversation, started = store.start_new_conversation("marxism", "请聊聊这个问题")
    window = MainWindow(paths, store)
    qtbot.addWidget(window)
    window.show()
    window.active_run_id = started.run_id
    window.active_conversation_id = conversation.id
    window.reload_conversations(select_id=conversation.id)

    execution = TurnExecution(
        paths,
        ModelSettings(enabled=True),
        "fake-key",
        (),
        {"role": "user", "content": "请聊聊这个问题"},
        None,
        subject_id="marxism",
        turn_factory=turn_factory,
    )
    outcome = execution.run(
        on_status=window.set_live_phase,
        on_reasoning_delta=window._on_reasoning_delta,
        on_reasoning_reset=window._on_reasoning_reset,
    )
    assert outcome.status == "completed" and outcome.result is not None

    expected = "先想一想。\n\n整理已有材料。\n\n换个说法。"
    assert window._live_reasoning is not None
    assert window._live_reasoning.text_label.text() == expected
    assert displayed_widgets(window, AssistantMessage) == []

    store.complete_run(
        started.run_id,
        outcome.result.api_messages,
        outcome.result.response,
        outcome.result.trace,
        message_metadata=outcome.result.message_metadata,
        summary_update=outcome.result.summary_update,
    )
    window.active_run_id = window.active_conversation_id = None
    window.reload_conversations(select_id=conversation.id)

    answers = displayed_widgets(window, AssistantMessage)
    assert len(answers) == 1
    assert answers[0].visible_text() == "正式回答"
    assert answers[0].reasoning_panel.text_label.isHidden()
    assert answers[0].reasoning_panel.text_label.text() == expected
    duration_heading = answers[0].reasoning_panel.toggle.text()
    assert duration_heading.startswith("思考过程 · ")
    trace = store.load_trace(started.run_id)
    assert any(e.payload.get("reasoning_content") == "断流的思考不应恢复。" for e in trace)
    assert any(e.payload.get("reasoning_content") == "Checker 私有思考" for e in trace)
    window.close()

    reopened_store = ConversationStore(paths.user_db)
    reopened = MainWindow(paths, reopened_store)
    qtbot.addWidget(reopened)
    reopened.reload_conversations(select_id=conversation.id)
    restored = displayed_widgets(reopened, AssistantMessage)[0]
    assert restored.reasoning_panel.text_label.text() == expected
    assert restored.reasoning_panel.text_label.isHidden()
    assert restored.reasoning_panel.toggle.text() == duration_heading
    restored.reasoning_panel.toggle.click()
    assert not restored.reasoning_panel.text_label.isHidden()
    assert restored.visible_text() == "正式回答"
    saved = reopened_store.load_messages(conversation.id)
    assert all(m.display_text != "被拒绝的候选回答" for m in saved)
    reopened.close()


def test_manual_retry_replaces_failed_trace_and_reasoning_in_chat(tmp_path: Path, qtbot):
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    conversation = store.create_conversation()
    first = store.start_run(conversation.id, "原问题")
    store.fail_run(
        first.run_id,
        "failed",
        "服务中断",
        (
            TraceEvent(
                0,
                "model_response",
                0,
                {"purpose": "agent", "completed": True, "reasoning_content": "旧的思考"},
            ),
        ),
    )
    retried = store.retry_run(first.run_id)
    store.complete_run(
        retried.run_id,
        ({"role": "assistant", "content": '{"answer":"新回答","evidence":[]}'},),
        FinalResponse("新回答", ()),
        (
            TraceEvent(
                0,
                "model_response",
                0,
                {"purpose": "agent", "completed": True, "reasoning_content": "新的思考"},
            ),
            TraceEvent(
                1,
                "model_response",
                0,
                {"purpose": "context_compression", "reasoning_content": "摘要思考"},
            ),
        ),
    )
    window = MainWindow(paths, store)
    qtbot.addWidget(window)
    window.reload_conversations(select_id=conversation.id)
    assert len(displayed_widgets(window, UserMessage)) == 1
    answers = displayed_widgets(window, AssistantMessage)
    assert len(answers) == 1
    assert answers[0].reasoning_panel.text_label.text() == "新的思考"
    assert store.load_trace(first.run_id)[0].payload["reasoning_content"] == "旧的思考"
    window.close()
