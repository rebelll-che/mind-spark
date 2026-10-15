"""Run one bounded tool-using conversation turn."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import asdict, dataclass
from enum import StrEnum
import json
from threading import Event
from time import monotonic
from typing import Any, Protocol

from persona_atlas.agent.answer_stream import AnswerStreamDecoder
from persona_atlas.agent.final_response import (
    FinalResponse,
    FinalResponseError,
    parse_final_response,
)
from persona_atlas.llm.client import ModelDelta, TokenUsage, ToolCallDelta
from persona_atlas.retrieval.search import CorpusFragment, SearchResponse


SYSTEM_PROMPT = """你正在 Persona Atlas 中与用户对话，当前人物是卡尔·马克思。
普通寒暄、澄清和产品用法可以直接回答。凡是陈述或解释人物事实、观点、作品、
经历、引文，或用其思想框架分析问题，都必须使用当前上下文中 search_corpus 返回的
内部材料。材料够就回答，不够就调用 search_corpus；一次响应最多调用一次。搜索关闭
后只能基于已有材料有限回答、澄清或说明不足，不能把模型自身知识伪装成材料。

不调用工具时，content 必须是 json 对象，结构如下：
{"answer":"给用户看的完整回答","evidence":[{"claim_text":"回答中逐字存在的判断",
"type":"direct","fragment_ids":["frag_1234567890abcdef"]}]}
type 只能是 direct、synthesis 或 inference。普通交流的 evidence 是空数组。只列出本次
回答实际使用的材料。answer 不得出现 fragment_id、运行编号或其他内部控制信息。
"""

SEARCH_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "search_corpus",
        "description": "在本机已经准入的马克思材料中搜索相关片段。",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "能够独立表达所需材料的中文搜索词。",
                }
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
}


class ModelClient(Protocol):
    def stream(
        self,
        messages: Sequence[dict[str, Any]],
        tools: Sequence[dict[str, Any]],
    ) -> Iterable[ModelDelta]: ...


class CorpusSearch(Protocol):
    def search(self, query: str) -> SearchResponse: ...


class TraceKind(StrEnum):
    MODEL_REQUEST = "model_request"
    MODEL_RESPONSE = "model_response"
    TOOL_RESULT = "tool_result"
    CONTEXT_COMPRESSED = "context_compressed"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class TraceEvent:
    sequence: int
    kind: TraceKind
    elapsed_ms: int
    payload: dict[str, Any]

    def __post_init__(self) -> None:
        try:
            kind = TraceKind(self.kind)
        except ValueError as error:
            raise ValueError(f"unsupported Trace kind: {self.kind}") from error
        object.__setattr__(self, "kind", kind)


@dataclass(frozen=True, slots=True)
class LegacyTraceEvent:
    """A previously stored event whose old kind is no longer produced."""

    sequence: int
    kind: str
    elapsed_ms: int
    payload: dict[str, Any]


TraceRecord = TraceEvent | LegacyTraceEvent


class AgentRunError(RuntimeError):
    """Raised when a model response violates the approved Agent boundary."""

    def __init__(self, message: str, trace: Sequence[TraceEvent] = ()) -> None:
        super().__init__(message)
        self.trace = tuple(trace)


@dataclass(frozen=True, slots=True)
class AgentRunResult:
    response: FinalResponse
    messages: tuple[dict[str, Any], ...]
    message_metadata: tuple[dict[str, Any], ...]
    visible_fragments: dict[str, CorpusFragment]
    trace: tuple[TraceEvent, ...]


@dataclass(slots=True)
class _ToolCallBuilder:
    index: int
    id: str | None = None
    type: str | None = None
    name: str | None = None
    arguments: str = ""

    def add(self, value: ToolCallDelta) -> None:
        for field in ("id", "type", "name"):
            incoming = getattr(value, field)
            current = getattr(self, field)
            if incoming is not None and current not in (None, incoming):
                raise ValueError(f"tool call {field} changed while streaming")
            if incoming is not None:
                setattr(self, field, incoming)
        if value.arguments is not None:
            self.arguments += value.arguments

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "function": {"name": self.name, "arguments": self.arguments},
        }


@dataclass(frozen=True, slots=True)
class _CompleteModelResponse:
    response_id: str | None
    model: str | None
    content: str | None
    reasoning_content: str | None
    tool_calls: tuple[_ToolCallBuilder, ...]
    finish_reason: str | None
    usage: TokenUsage | None


class AgentRunner:
    """Let the model choose between one search at a time and a final answer."""

    def __init__(
        self,
        client: ModelClient,
        search: CorpusSearch,
        *,
        on_answer_delta: Callable[[str], None] | None = None,
        on_answer_reset: Callable[[], None] | None = None,
        on_status: Callable[[str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        clock: Callable[[], float] = monotonic,
        max_run_seconds: float = 600.0,
    ) -> None:
        self._client = client
        self._search = search
        self._on_answer_delta = on_answer_delta or (lambda _value: None)
        self._on_answer_reset = on_answer_reset or (lambda: None)
        self._on_status = on_status or (lambda _value: None)
        self._is_cancelled = is_cancelled or (lambda: False)
        self._clock = clock
        self._max_run_seconds = max_run_seconds
        self._trace: list[TraceEvent] = []
        self._started = 0.0
        self._cancelled = Event()

    def cancel(self) -> None:
        """Cancel this run and close a blocked model stream when supported."""

        self._cancelled.set()
        cancel = getattr(self._client, "cancel", None)
        if callable(cancel):
            cancel()

    def _record(self, kind: TraceKind, payload: dict[str, Any]) -> None:
        self._trace.append(
            TraceEvent(
                sequence=len(self._trace),
                kind=kind,
                elapsed_ms=int((self._clock() - self._started) * 1000),
                payload=deepcopy(payload),
            )
        )

    def _fail(
        self,
        message: str,
        *,
        stage: str,
        error_type: str,
    ) -> AgentRunError:
        self._record(
            TraceKind.ERROR,
            {
                "stage": stage,
                "error_type": error_type,
                "message": message,
            },
        )
        return AgentRunError(message, self._trace)

    def _check_limits(self) -> None:
        if self._cancelled.is_set() or self._is_cancelled():
            raise self._fail(
                "Agent run was cancelled",
                stage="run_control",
                error_type="CancelledError",
            )
        if self._clock() - self._started >= self._max_run_seconds:
            raise self._fail(
                "Agent run exceeded the total time limit",
                stage="run_control",
                error_type="TimeoutError",
            )

    def _read_response(
        self,
        messages: Sequence[dict[str, Any]],
        tools: Sequence[dict[str, Any]],
        forbidden_identifiers: set[str],
    ) -> tuple[_CompleteModelResponse, AnswerStreamDecoder, FinalResponseError | None]:
        decoder = AnswerStreamDecoder(forbidden_identifiers)
        stream_error: FinalResponseError | None = None
        contents: list[str] = []
        reasoning: list[str] = []
        content_seen = False
        reasoning_seen = False
        tool_calls: dict[int, _ToolCallBuilder] = {}
        finish_reason: str | None = None
        response_id: str | None = None
        model: str | None = None
        usage: TokenUsage | None = None
        generation_announced = False

        def complete_response() -> _CompleteModelResponse:
            return _CompleteModelResponse(
                response_id=response_id,
                model=model,
                content="".join(contents) if content_seen else None,
                reasoning_content="".join(reasoning) if reasoning_seen else None,
                tool_calls=tuple(
                    tool_calls[index] for index in sorted(tool_calls)
                ),
                finish_reason=finish_reason,
                usage=usage,
            )

        def record_response(
            response: _CompleteModelResponse,
            *,
            completed: bool,
            error_type: str | None = None,
        ) -> None:
            self._record(
                TraceKind.MODEL_RESPONSE,
                {
                    "purpose": "agent",
                    "response_id": response.response_id,
                    "model": response.model,
                    "content": response.content,
                    "reasoning_content": response.reasoning_content,
                    "tool_calls": [
                        call.to_api_dict() for call in response.tool_calls
                    ],
                    "finish_reason": response.finish_reason,
                    "usage": asdict(response.usage) if response.usage else None,
                    "completed": completed,
                    "error_type": error_type,
                },
            )

        try:
            for delta in self._client.stream(messages, tools):
                self._check_limits()
                if delta.response_id is not None:
                    response_id = delta.response_id
                if delta.model is not None:
                    model = delta.model
                if delta.content is not None:
                    content_seen = True
                    contents.append(delta.content)
                    if stream_error is None:
                        try:
                            visible = decoder.feed(delta.content)
                            if visible:
                                if not generation_announced:
                                    self._on_status("正在生成")
                                    generation_announced = True
                                self._on_answer_delta(visible)
                        except FinalResponseError as error:
                            stream_error = error
                if delta.reasoning_content is not None:
                    reasoning_seen = True
                    reasoning.append(delta.reasoning_content)
                for tool_delta in delta.tool_calls:
                    builder = tool_calls.setdefault(
                        tool_delta.index, _ToolCallBuilder(tool_delta.index)
                    )
                    try:
                        builder.add(tool_delta)
                    except ValueError as error:
                        raise self._fail(
                            str(error),
                            stage="model_response",
                            error_type=type(error).__name__,
                        ) from error
                if delta.finish_reason is not None:
                    if finish_reason not in (None, delta.finish_reason):
                        raise self._fail(
                            "model returned conflicting finish reasons",
                            stage="model_response",
                            error_type="ValueError",
                        )
                    finish_reason = delta.finish_reason
                if delta.usage is not None:
                    usage = delta.usage
            self._check_limits()
        except AgentRunError as error:
            error_payload = {
                "stage": "model_response",
                "error_type": type(error).__name__,
                "message": str(error),
            }
            if self._trace and self._trace[-1].kind == TraceKind.ERROR:
                error_payload = self._trace.pop().payload
            response = complete_response()
            record_response(
                response,
                completed=False,
                error_type=str(error_payload["error_type"]),
            )
            self._record(TraceKind.ERROR, error_payload)
            raise AgentRunError(str(error), self._trace) from error
        except Exception as error:
            response = complete_response()
            record_response(
                response,
                completed=False,
                error_type=type(error).__name__,
            )
            if self._cancelled.is_set() or self._is_cancelled():
                raise self._fail(
                    "Agent run was cancelled",
                    stage="model_request",
                    error_type="CancelledError",
                ) from error
            message = f"model request failed ({type(error).__name__})"
            raise self._fail(
                message,
                stage="model_request",
                error_type=type(error).__name__,
            ) from error

        response = complete_response()
        record_response(response, completed=True)
        return response, decoder, stream_error

    @staticmethod
    def _query(call: _ToolCallBuilder) -> str:
        if not call.id or call.type != "function" or call.name != "search_corpus":
            raise ValueError("model returned an invalid search tool call")
        try:
            arguments = json.loads(call.arguments)
        except json.JSONDecodeError as error:
            raise ValueError("search tool arguments are not valid JSON") from error
        if not isinstance(arguments, dict) or set(arguments) != {"query"}:
            raise ValueError("search tool arguments must contain only query")
        query = arguments["query"]
        if not isinstance(query, str) or not query.strip():
            raise ValueError("search query must be non-empty text")
        return query.strip()

    def _run(
        self,
        messages: Sequence[dict[str, Any]],
        *,
        visible_fragments: Mapping[str, CorpusFragment] | None = None,
    ) -> AgentRunResult:
        self._trace = []
        self._started = self._clock()
        working_messages = [deepcopy(message) for message in messages]
        message_metadata: list[dict[str, Any]] = [
            {} for _message in working_messages
        ]
        available = dict(visible_fragments or {})
        internal_identifiers: set[str] = set()
        for message in working_messages:
            tool_call_id = message.get("tool_call_id")
            if isinstance(tool_call_id, str) and tool_call_id:
                internal_identifiers.add(tool_call_id)
            calls = message.get("tool_calls")
            if isinstance(calls, list):
                for call in calls:
                    if not isinstance(call, dict):
                        continue
                    call_id = call.get("id")
                    if isinstance(call_id, str) and call_id:
                        internal_identifiers.add(call_id)
        tools = [deepcopy(SEARCH_TOOL)]

        for request_number in range(1, 5):
            self._check_limits()
            request_messages = deepcopy(working_messages)
            request_tools = deepcopy(tools)
            request_builder = getattr(self._client, "build_stream_request", None)
            if callable(request_builder):
                request_payload = request_builder(request_messages, request_tools)
            else:
                request_payload = {
                    "messages": request_messages,
                    "tools": request_tools,
                }
            self._record(
                TraceKind.MODEL_REQUEST,
                {
                    "purpose": "agent",
                    "request_number": request_number,
                    "request": request_payload,
                },
            )
            response, decoder, stream_error = self._read_response(
                request_messages,
                request_tools,
                internal_identifiers,
            )
            if response.tool_calls:
                self._on_answer_reset()
                if response.finish_reason != "tool_calls":
                    raise self._fail(
                        "tool call has an invalid finish reason",
                        stage="tool_call_validation",
                        error_type="ValueError",
                    )
                if len(response.tool_calls) != 1:
                    raise self._fail(
                        "each response may contain only one tool call",
                        stage="tool_call_validation",
                        error_type="ValueError",
                    )
                if request_number == 4:
                    raise self._fail(
                        "search limit reached before this tool call",
                        stage="tool_call_validation",
                        error_type="SearchLimitError",
                    )
                call = response.tool_calls[0]
                try:
                    query = self._query(call)
                except ValueError as error:
                    raise self._fail(
                        str(error),
                        stage="tool_call_validation",
                        error_type=type(error).__name__,
                    ) from error
                self._on_status("正在查找材料")
                try:
                    search_result = self._search.search(query)
                except Exception as error:
                    raise self._fail(
                        "corpus search failed",
                        stage="tool_execution",
                        error_type=type(error).__name__,
                    ) from error
                for fragment in search_result.fragments:
                    available[fragment.fragment_id] = fragment
                tool_payload = search_result.to_tool_dict()
                if call.id:
                    internal_identifiers.add(call.id)
                self._record(
                    TraceKind.TOOL_RESULT,
                    {
                        "tool_call_id": call.id,
                        "name": "search_corpus",
                        "arguments": {"query": query},
                        "result": tool_payload,
                    },
                )
                assistant_message: dict[str, Any] = {
                    "role": "assistant",
                    "content": response.content or "",
                    "tool_calls": [call.to_api_dict()],
                }
                if response.reasoning_content:
                    assistant_message["reasoning_content"] = response.reasoning_content
                working_messages.extend(
                    [
                        assistant_message,
                        {
                            "role": "tool",
                            "tool_call_id": call.id,
                            "content": json.dumps(
                                tool_payload,
                                ensure_ascii=False,
                                separators=(",", ":"),
                            ),
                        },
                    ]
                )
                message_metadata.extend(
                    [
                        {},
                        {"corpus_digest": search_result.corpus_digest},
                    ]
                )
                continue

            if response.finish_reason != "stop":
                raise self._fail(
                    "final response has an invalid finish reason",
                    stage="final_response_validation",
                    error_type="ValueError",
                )
            if not response.content:
                raise self._fail(
                    "final response content is empty",
                    stage="final_response_validation",
                    error_type="ValueError",
                )
            if stream_error is not None:
                raise self._fail(
                    str(stream_error),
                    stage="final_response_validation",
                    error_type=type(stream_error).__name__,
                ) from stream_error
            try:
                tail = decoder.finish()
                if tail:
                    self._on_status("正在生成")
                    self._on_answer_delta(tail)
                final_response = parse_final_response(
                    response.content,
                    available,
                    forbidden_identifiers=internal_identifiers,
                )
            except FinalResponseError as error:
                raise self._fail(
                    str(error),
                    stage="final_response_validation",
                    error_type=type(error).__name__,
                ) from error
            final_message: dict[str, Any] = {
                "role": "assistant",
                "content": response.content,
            }
            if response.reasoning_content:
                final_message["reasoning_content"] = response.reasoning_content
            working_messages.append(final_message)
            message_metadata.append({})
            return AgentRunResult(
                response=final_response,
                messages=tuple(working_messages),
                message_metadata=tuple(message_metadata),
                visible_fragments=available,
                trace=tuple(self._trace),
            )

        raise self._fail(
            "model request limit reached",
            stage="run_control",
            error_type="SearchLimitError",
        )

    def run(
        self,
        messages: Sequence[dict[str, Any]],
        *,
        visible_fragments: Mapping[str, CorpusFragment] | None = None,
    ) -> AgentRunResult:
        try:
            return self._run(messages, visible_fragments=visible_fragments)
        except AgentRunError:
            self._on_answer_reset()
            raise
        finally:
            self._cancelled.clear()
