"""Run one bounded tool-using conversation turn."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from enum import StrEnum
from email.utils import parsedate_to_datetime
import json
import re
from threading import Event
from time import monotonic
from typing import Any, Protocol

from persona_atlas.agent.final_response import (
    FinalResponse,
    FinalResponseError,
    ResponseFormatError,
    parse_final_response,
)
from persona_atlas.llm.client import ModelDelta, TokenUsage, ToolCallDelta
from persona_atlas.retrieval.search import (
    CorpusFragment,
    RetrievalError,
    SearchQueryError,
    SearchResponse,
)


SYSTEM_PROMPT = """你是 Persona Atlas 中基于内部材料构建的卡尔·马克思思想模型，
不是真实的马克思，也没有能够自行补充的历史经历。不要在每次回答中重复这段身份说明。
普通寒暄、澄清和产品用法可以直接回答。
凡是陈述或解释人物事实、观点、作品、经历、引文，或用其思想框架分析问题，都必须
使用当前上下文中 search_corpus 返回的内部材料。材料够就回答，不够就调用
search_corpus；一次响应可以按需要调用多次，
程序会依次执行。没有找到材料时可以换搜索词继续查；相似搜索反复没有新帮助时，
主动停止，不必耗尽执行迭代上限。说明现有材料不能回答什么，也可以提供明确不代表
马克思立场的一般分析，但不能把模型自身知识伪装成材料或虚构人物经历和观点。

用自然的现代中文回答，按用户当前要求调整深度，不预先给用户划分知识水平。
通俗解释先用日常语言讲清意思；必要的陌生术语首次出现时简短解释，不必要的就省去。
用户要求深入或学术讨论时可以使用相应术语，前文已解释清楚的概念不必每轮重讲。
区分材料原有结构和你自己的归纳：自行分成几点时说“可以从几个方面理解”，
只有材料确实这样组织时才说“原文分为几层”。不要把编者说明说成作者自述。
书名、版本、章节等定位通常交给依据卡片；比较版本、思想演变或来源差别影响结论时，
在正文中说明初稿、二稿、正文或编者说明的区别。

不调用工具并给出最终回答时，content 必须只包含一个合法 JSON 对象，
顶层字段为 answer（字符串）和 evidence（数组）。这个格式适用于所有话题，包括
问候、致谢、澄清、倾听和材料不足的说明。“可以直接回答”只表示不用查材料，
不表示可以跳过 JSON 格式。不要输出普通文本、Markdown 代码围栏或 JSON 前后的说明；
不要把整个 JSON 对象再次包成字符串。字符串内的换行写成 \\n，英文双引号和反斜杠
按 JSON 规则转义，不要在字符串内部输出未转义的换行。
不需要人物材料的寒暄格式示例：{"answer":"不客气。","evidence":[]}。
示例只说明格式，不要照抄回答；需要材料的回答仍须按原规则填写 evidence，不得省略依据。
需要继续查材料时，仍正常使用 tool_calls，不要把工具调用写进上述 JSON。
有材料依据的最终回答结构如下：
{"answer":"给用户看的完整回答","evidence":[{"claim_text":"回答中逐字存在的判断",
"type":"direct","fragment_ids":["frag_1234567890abcdef"]}]}
type 只能是 direct、synthesis 或 inference。形成最终回答时，
先写完 answer，再从 answer 中逐字复制 claim_text；不能概括、改写，也不能把
正文没有出现的材料原句填入 claim_text。只列出本次回答实际使用的材料。
如果材料支持前提 A，正文明确从 A 推演到 B，可以只展示 A 的依据，不必为 B 重复建卡；
必须说清推演关系，不能把 B 说成人物原话。无需逐句建卡，也无需凑齐三种 type。

在开始输出最终 JSON 前，先决定本次 evidence 是否为空。evidence 为空时，可以回应
当前对话、说明材料不足，或提供明确不归属于马克思的一般分析。可以使用只描述当前
对话的第一人称，但不能声称自己经历过真实历史事件，也不得包含未经材料支持的人物
事实、经历、观点、作品内容、引文或归属于人物的思想框架分析。如果需要这些内容，
就先使用当前已有材料或调用 search_corpus。answer 不得出现 fragment_id、运行编号或
其他内部控制信息。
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

    def count_stream_input(
        self,
        messages: Sequence[dict[str, Any]],
        tools: Sequence[dict[str, Any]],
    ) -> int: ...

    def build_checker_request(
        self,
        original_user_content: str,
        candidate_answer: str,
    ) -> dict[str, Any]: ...

    def check_empty_evidence(
        self,
        original_user_content: str,
        candidate_answer: str,
    ) -> Any: ...


class CorpusSearch(Protocol):
    def search(self, query: str) -> SearchResponse: ...


class TraceKind(StrEnum):
    MODEL_REQUEST = "model_request"
    MODEL_RESPONSE = "model_response"
    TOOL_RESULT = "tool_result"
    CONTEXT_COMPRESSED = "context_compressed"
    ERROR = "error"


class AgentErrorCode(StrEnum):
    """Stable error categories used by code and saved Trace events."""

    PROVIDER_ERROR = "provider_error"
    INVALID_MODEL_RESPONSE = "invalid_model_response"
    REACT_ITERATION_LIMIT = "react_iteration_limit"
    MATERIAL_ERROR = "material_error"
    CONTEXT_ERROR = "context_error"
    CANCELLED = "cancelled"
    UNEXPECTED_ERROR = "unexpected_error"


@dataclass(frozen=True, slots=True)
class TraceEvent:
    sequence: int
    kind: TraceKind
    elapsed_ms: int
    payload: dict[str, Any]
    duration_seconds: float | None = None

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
    duration_seconds: float | None = None


TraceRecord = TraceEvent | LegacyTraceEvent


def execution_limit_notice(trace: Sequence[TraceRecord], *, completed: bool) -> str:
    for event in trace:
        if event.kind == TraceKind.ERROR and event.payload.get("code") == AgentErrorCode.REACT_ITERATION_LIMIT.value:
            limit = event.payload.get("details", {}).get("max_iterations")
            prefix = f"已达到执行迭代上限（{limit} 轮）"
            return prefix + ("，以下为基于已有信息的收尾回答。" if completed else "。")
    return ""


class AgentRunError(RuntimeError):
    """Raised when a model response violates the approved Agent boundary."""

    def __init__(
        self,
        message: str,
        trace: Sequence[TraceEvent] = (),
        *,
        code: AgentErrorCode = AgentErrorCode.UNEXPECTED_ERROR,
        details: Mapping[str, Any] | None = None,
        cancelled: bool = False,
    ) -> None:
        super().__init__(message)
        self.trace = tuple(trace)
        self.code = AgentErrorCode(code)
        self.details = dict(details or {})
        self.cancelled = cancelled


@dataclass(frozen=True, slots=True)
class AgentRunResult:
    response: FinalResponse
    messages: tuple[dict[str, Any], ...]
    message_metadata: tuple[dict[str, Any], ...]
    visible_fragments: dict[str, CorpusFragment]
    trace: tuple[TraceEvent, ...]


@dataclass(frozen=True, slots=True)
class PreparedAgentRequest:
    """A compressed request plus the Trace produced while preparing it."""

    messages: tuple[dict[str, Any], ...]
    visible_fragments: dict[str, CorpusFragment]
    input_tokens: int
    trace: tuple[TraceEvent, ...]


@dataclass(slots=True)
class _RunMessage:
    """One Agent message plus whether it belongs in future turns."""

    api_message: dict[str, Any]
    metadata: dict[str, Any]
    keep_for_next_turn: bool = True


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


@dataclass(frozen=True, slots=True)
class _CheckerDecision:
    decision: str
    feedback: str


@dataclass(slots=True)
class _RetryBudget:
    limit: int
    used: int = 0

    def consume(self) -> bool:
        if self.used >= self.limit:
            return False
        self.used += 1
        return True


_SENSITIVE_FIELD_NAMES = {
    "api_key",
    "apikey",
    "authorization",
    "proxy-authorization",
}


def _redact(value: Any, secrets: Sequence[str]) -> Any:
    """Keep provider error structure while removing credentials."""

    if isinstance(value, dict):
        return {
            str(key): (
                "[REDACTED]"
                if str(key).casefold() in _SENSITIVE_FIELD_NAMES
                else _redact(item, secrets)
            )
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redact(item, secrets) for item in value]
    if isinstance(value, str):
        result = re.sub(
            r"(?i)(authorization\s*:\s*bearer\s+)[^\s,;]+",
            r"\1[REDACTED]",
            value,
        )
        for secret in secrets:
            if secret:
                result = result.replace(secret, "[REDACTED]")
        return result
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return repr(value)


def provider_error_details(
    error: Exception,
    secrets: Sequence[str] = (),
) -> dict[str, Any]:
    """Return the provider's useful error fields without stored credentials."""

    details: dict[str, Any] = {
        "source": "provider_exception",
        "error_type": type(error).__name__,
        "message": str(error),
    }
    status_code = getattr(error, "status_code", None)
    if isinstance(status_code, int):
        details["status_code"] = status_code
    request_id = getattr(error, "request_id", None)
    if isinstance(request_id, str) and request_id:
        details["request_id"] = request_id
    body = getattr(error, "body", None)
    if body is not None:
        details["body"] = body
    response = getattr(error, "response", None)
    headers = getattr(response, "headers", None)
    if headers is not None:
        try:
            retry_after = headers.get("retry-after")
        except Exception:
            retry_after = None
        seconds = _parse_retry_after(retry_after)
        if seconds is not None:
            details["retry_after_seconds"] = seconds
    return _redact(details, secrets)


def _parse_retry_after(value: Any) -> float | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return max(float(value.strip()), 0.0)
    except ValueError:
        pass
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return max((parsed - datetime.now(timezone.utc)).total_seconds(), 0.0)


def provider_retry_delay(
    details: Mapping[str, Any],
    attempt: int,
    max_retries: int = 5,
) -> float | None:
    """Return the approved retry delay, or None when this request must stop."""

    if details.get("source") != "provider_exception":
        return None
    status_code = details.get("status_code")
    error_type = details.get("error_type")
    retryable = (
        status_code in {408, 409, 429}
        or isinstance(status_code, int)
        and status_code >= 500
        or error_type
        in {
            "APIConnectionError",
            "APITimeoutError",
            "ConnectError",
            "ConnectTimeout",
            "ReadError",
            "ReadTimeout",
            "RemoteProtocolError",
        }
    )
    if not retryable or attempt > max_retries:
        return None
    retry_after = details.get("retry_after_seconds")
    if isinstance(retry_after, (int, float)):
        if retry_after > 30:
            return None
        return float(retry_after)
    return 0.5 * 2 ** min(max(attempt - 1, 0), 4)


class AgentRunner:
    """Run a bounded ReAct loop until the model returns a final answer."""

    def __init__(
        self,
        client: ModelClient,
        search: CorpusSearch,
        *,
        on_reasoning_delta: Callable[[str], None] | None = None,
        on_reasoning_reset: Callable[[int], None] | None = None,
        on_status: Callable[[str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        clock: Callable[[], float] = monotonic,
        max_run_seconds: float = 600.0,
        max_iterations: int = 10,
        max_auto_retries: int = 5,
        context_window: int = 1_048_576,
        max_output_tokens: int = 8192,
        retry_waiter: Callable[[float], bool] | None = None,
        redact_values: Sequence[str] = (),
    ) -> None:
        if (
            isinstance(max_iterations, bool)
            or not isinstance(max_iterations, int)
            or max_iterations < 1
        ):
            raise ValueError("max_iterations must be a positive integer")
        if isinstance(max_auto_retries, bool) or not isinstance(max_auto_retries, int) or max_auto_retries < 0:
            raise ValueError("max_auto_retries must be a non-negative integer")
        self._client = client
        self._search = search
        self._on_reasoning_delta = on_reasoning_delta or (lambda _value: None)
        self._on_reasoning_reset = on_reasoning_reset or (lambda _length: None)
        self._reasoning_length = 0
        self._on_status = on_status or (lambda _value: None)
        self._is_cancelled = is_cancelled or (lambda: False)
        self._clock = clock
        self._max_run_seconds = max_run_seconds
        self._max_iterations = max_iterations
        self._max_auto_retries = max_auto_retries
        self._context_window = context_window
        self._max_output_tokens = max_output_tokens
        self._retry_waiter = retry_waiter or self._cancelled_wait
        self._redact_values = tuple(value for value in redact_values if value)
        self._trace: list[TraceEvent] = []
        self._started: float | None = None
        self._run_clock_prepared = False
        self._cancelled = Event()

    def begin_run(self) -> None:
        """Start the total run clock before context preparation begins."""

        self._trace = []
        self._reasoning_length = 0
        self._started = self._clock()
        self._run_clock_prepared = True

    def _cancelled_wait(self, seconds: float) -> bool:
        return self._cancelled.wait(seconds)

    def cancel(self) -> None:
        """Cancel this run and close a blocked model stream when supported."""

        self._cancelled.set()
        cancel = getattr(self._client, "cancel", None)
        if callable(cancel):
            cancel()

    def _record(
        self,
        kind: TraceKind,
        payload: dict[str, Any],
        *,
        duration_seconds: float | None = None,
    ) -> None:
        started = self._started
        now = self._clock()
        self._trace.append(
            TraceEvent(
                sequence=len(self._trace),
                kind=kind,
                elapsed_ms=int((now - started) * 1000) if started is not None else 0,
                payload=deepcopy(payload),
                duration_seconds=duration_seconds,
            )
        )

    def _fail(
        self,
        message: str,
        *,
        stage: str,
        code: AgentErrorCode,
        details: Mapping[str, Any] | None = None,
        cancelled: bool = False,
        duration_seconds: float | None = None,
    ) -> AgentRunError:
        safe_details = _redact(dict(details or {}), self._redact_values)
        self._record(
            TraceKind.ERROR,
            {
                "stage": stage,
                "code": code.value,
                "message": message,
                "details": safe_details,
            },
            duration_seconds=duration_seconds,
        )
        return AgentRunError(
            message,
            self._trace,
            code=code,
            details=safe_details,
            cancelled=cancelled,
        )

    def _provider_details(self, error: Exception) -> dict[str, Any]:
        return provider_error_details(error, self._redact_values)

    def _retry_failure(self, error: AgentRunError, budget: _RetryBudget) -> bool:
        delay = None
        if error.code == AgentErrorCode.PROVIDER_ERROR:
            delay = provider_retry_delay(error.details, budget.used + 1, budget.limit)
        elif (error.code == AgentErrorCode.INVALID_MODEL_RESPONSE
              and error.details.get("reason") == "response_format"):
            delay = 0.0
        if delay is None or not budget.consume():
            return False
        self._on_status(f"正在重试（{budget.used}/{budget.limit}）")
        self._wait_before_retry(delay)
        return True

    def wait_for_retry(self, seconds: float) -> bool:
        """Wait for a retry and report whether cancellation interrupted it."""

        return self._retry_waiter(seconds)

    def _wait_before_retry(self, seconds: float) -> None:
        if seconds and self._retry_waiter(seconds):
            self._cancelled.set()
        self._check_limits()

    def _check_limits(self) -> None:
        try:
            self.ensure_running()
        except AgentRunError as error:
            raise self._fail(str(error), stage="run_control", code=error.code,
                             details=error.details, cancelled=error.cancelled) from error

    def ensure_running(self) -> None:
        """Check the same run deadline during context preparation, without writing Trace."""
        if self._cancelled.is_set() or self._is_cancelled():
            raise AgentRunError(
                "Agent run was cancelled",
                code=AgentErrorCode.CANCELLED,
                details={"error_type": "CancelledError"},
                cancelled=True,
            )
        if self._started is None:
            self.begin_run()
        assert self._started is not None
        if self._clock() - self._started >= self._max_run_seconds:
            raise AgentRunError(
                "Agent run exceeded the total time limit",
                code=AgentErrorCode.UNEXPECTED_ERROR,
                details={"error_type": "TimeoutError"},
            )

    def _read_response(
        self,
        messages: Sequence[dict[str, Any]],
        tools: Sequence[dict[str, Any]],
    ) -> _CompleteModelResponse:
        contents: list[str] = []
        reasoning: list[str] = []
        content_seen = False
        reasoning_seen = False
        tool_calls: dict[int, _ToolCallBuilder] = {}
        finish_reason: str | None = None
        response_id: str | None = None
        model: str | None = None
        usage: TokenUsage | None = None
        reasoning_announced = False
        generation_announced = False
        response_observed = False
        response_started = self._clock()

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
                duration_seconds=self._clock() - response_started,
            )

        try:
            for delta in self._client.stream(messages, tools):
                response_observed = True
                self._check_limits()
                if delta.response_id is not None:
                    response_id = delta.response_id
                if delta.model is not None:
                    model = delta.model
                if delta.content is not None:
                    if delta.content and not generation_announced:
                        self._on_status("正在生成")
                        generation_announced = True
                    content_seen = True
                    contents.append(delta.content)
                if delta.reasoning_content is not None:
                    reasoning_seen = True
                    reasoning.append(delta.reasoning_content)
                    if delta.reasoning_content:
                        visible = delta.reasoning_content
                        if not reasoning_announced:
                            self._on_status("正在思考")
                            if self._reasoning_length:
                                visible = "\n\n" + visible
                            reasoning_announced = True
                        self._reasoning_length += len(visible)
                        self._on_reasoning_delta(visible)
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
                            code=AgentErrorCode.INVALID_MODEL_RESPONSE,
                            details={"error_type": type(error).__name__},
                        ) from error
                if delta.finish_reason is not None:
                    if finish_reason not in (None, delta.finish_reason):
                        raise self._fail(
                            "model returned conflicting finish reasons",
                            stage="model_response",
                            code=AgentErrorCode.PROVIDER_ERROR,
                            details={
                                "source": "model_response",
                                "finish_reason": delta.finish_reason,
                            },
                        )
                    finish_reason = delta.finish_reason
                if delta.usage is not None:
                    usage = delta.usage
            self._check_limits()
        except AgentRunError as error:
            error_payload = {
                "stage": "model_response",
                "code": error.code.value,
                "message": str(error),
                "details": error.details,
            }
            if self._trace and self._trace[-1].kind == TraceKind.ERROR:
                error_payload = self._trace.pop().payload
            if response_observed:
                response = complete_response()
                record_response(
                    response,
                    completed=False,
                    error_type=error.code.value,
                )
                self._record(TraceKind.ERROR, error_payload)
            else:
                self._record(
                    TraceKind.ERROR,
                    error_payload,
                    duration_seconds=self._clock() - response_started,
                )
            raise AgentRunError(
                str(error),
                self._trace,
                code=error.code,
                details=error.details,
                cancelled=error.cancelled,
            ) from error
        except Exception as error:
            if response_observed:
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
                    code=AgentErrorCode.CANCELLED,
                    details={"error_type": "CancelledError"},
                    cancelled=True,
                    duration_seconds=(
                        None
                        if response_observed
                        else self._clock() - response_started
                    ),
                ) from error
            raise self._fail(
                "model request failed",
                stage="model_request",
                code=AgentErrorCode.PROVIDER_ERROR,
                details=self._provider_details(error),
                duration_seconds=(
                    None
                    if response_observed
                    else self._clock() - response_started
                ),
            ) from error

        response = complete_response()
        record_response(response, completed=True)
        return response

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

    @staticmethod
    def _original_user_content(messages: Sequence[dict[str, Any]]) -> str:
        for message in reversed(messages):
            if message.get("role") != "user":
                continue
            content = message.get("content")
            if isinstance(content, str) and content.strip():
                return content
        raise ValueError("Agent run requires a non-empty user message")

    @staticmethod
    def _parse_checker_decision(content: Any) -> _CheckerDecision:
        if not isinstance(content, str) or not content.strip():
            raise ValueError("checker response content is empty")
        def unique_fields(pairs):
            value = {}
            for key, item in pairs:
                if key in value:
                    raise ValueError("checker response contains duplicate fields")
                value[key] = item
            return value
        try:
            value = json.loads(content, object_pairs_hook=unique_fields)
        except json.JSONDecodeError as error:
            raise ValueError("checker response is not valid JSON") from error
        if not isinstance(value, dict):
            raise ValueError("checker response fields are invalid")
        decision = value.get("decision")
        if decision == "pass":
            return _CheckerDecision("pass", "")
        if decision == "retry":
            feedback = value.get("feedback")
            if isinstance(feedback, str) and feedback.strip():
                return _CheckerDecision("retry", feedback.strip())
            raise ValueError("checker retry feedback must be non-empty text")
        raise ValueError("checker decision must be pass or retry")

    def _check_empty_evidence(
        self,
        original_user_content: str,
        candidate_answer: str,
        budget: _RetryBudget | None = None,
    ) -> _CheckerDecision:
        self._check_limits()
        self._on_status("正在检查回答")
        request = self._client.build_checker_request(
            original_user_content,
            candidate_answer,
        )
        budget = budget if budget is not None else _RetryBudget(self._max_auto_retries)
        attempt = 0
        while True:
            self._check_limits()
            attempt += 1
            self._record(
                TraceKind.MODEL_REQUEST,
                {
                    "purpose": "empty_evidence_checker",
                    "attempt": attempt,
                    "request": request,
                },
            )
            started = self._clock()
            try:
                response = self._client.check_empty_evidence(
                    original_user_content,
                    candidate_answer,
                )
            except AgentRunError:
                raise
            except Exception as error:
                if self._cancelled.is_set() or self._is_cancelled():
                    raise self._fail(
                        "Agent run was cancelled",
                        stage="empty_evidence_checker",
                        code=AgentErrorCode.CANCELLED,
                        details={"error_type": "CancelledError"},
                        cancelled=True,
                        duration_seconds=self._clock() - started,
                    ) from error
                failure = self._fail(
                    "checker request failed",
                    stage="empty_evidence_checker",
                    code=AgentErrorCode.PROVIDER_ERROR,
                    details=self._provider_details(error),
                    duration_seconds=self._clock() - started,
                )
                if not self._retry_failure(failure, budget):
                    raise failure from error
                continue
            self._record(
                TraceKind.MODEL_RESPONSE,
                {
                    "purpose": "empty_evidence_checker",
                    "response_id": response.response_id,
                    "model": response.model,
                    "content": response.content,
                    "reasoning_content": response.reasoning_content,
                    "tool_calls": list(response.tool_calls),
                    "finish_reason": response.finish_reason,
                    "usage": asdict(response.usage) if response.usage else None,
                    "completed": True,
                    "error_type": None,
                },
                duration_seconds=response.elapsed_ms / 1000,
            )
            self._check_limits()
            if response.finish_reason != "stop":
                raise self._fail(
                    "checker response did not finish normally",
                    stage="empty_evidence_checker",
                    code=AgentErrorCode.PROVIDER_ERROR,
                    details={"source": "model_response", "finish_reason": response.finish_reason},
                )
            if response.tool_calls:
                raise self._fail(
                    "checker must not call tools", stage="empty_evidence_checker",
                    code=AgentErrorCode.INVALID_MODEL_RESPONSE,
                )
            try:
                return self._parse_checker_decision(response.content)
            except ValueError as error:
                failure = self._fail(
                    str(error), stage="empty_evidence_checker",
                    code=AgentErrorCode.INVALID_MODEL_RESPONSE,
                    details={"error_type": type(error).__name__, "reason": "response_format"},
                )
                if not self._retry_failure(failure, budget):
                    raise failure from error

    @staticmethod
    def _checker_feedback(feedback: str) -> str:
        return (
            "程序边界检查反馈：上一版回答不能作为最终回答。\n"
            f"具体问题：{feedback}\n"
            "请重新处理原始问题；允许搜索时可补查人物材料，否则说明材料不足。"
            "也可以改为不归属于人物的一般分析，不能虚构人物内容。"
        )

    def _run(
        self,
        messages: Sequence[dict[str, Any]],
        *,
        visible_fragments: Mapping[str, CorpusFragment] | None = None,
        prepare_request: Callable[
            [Sequence[dict[str, Any]]], PreparedAgentRequest
        ]
        | None = None,
    ) -> AgentRunResult:
        if not self._run_clock_prepared:
            self.begin_run()
        self._run_clock_prepared = False
        try:
            original_user_content = self._original_user_content(messages)
        except ValueError as error:
            raise self._fail(
                str(error),
                stage="context_preparation",
                code=AgentErrorCode.CONTEXT_ERROR,
                details={"error_type": type(error).__name__},
            ) from error
        working_messages = [
            _RunMessage(deepcopy(message), {}) for message in messages
        ]
        initial_message_count = len(working_messages)
        available = dict(visible_fragments or {})
        current_run_fragments: dict[str, CorpusFragment] = {}
        internal_identifiers: set[str] = set()
        for item in working_messages:
            message = item.api_message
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

        request_number = 1
        wrapup_budget = None
        while True:
            self._check_limits()
            wrapup = request_number > self._max_iterations
            if wrapup and wrapup_budget is None:
                wrapup_budget = _RetryBudget(self._max_auto_retries)
                self._record(TraceKind.ERROR, {
                    "stage": "run_control", "code": AgentErrorCode.REACT_ITERATION_LIMIT.value,
                    "message": "已达到执行迭代上限，开始根据已有信息收尾。",
                    "details": {"max_iterations": self._max_iterations},
                })
                working_messages.append(_RunMessage({
                    "role": "user",
                    "content": (
                        "程序执行提示：已达到执行迭代上限。现在不能再调用工具，请根据已有信息"
                        "直接形成最终 JSON 回答；材料不能回答的部分应说明限制，也可以给出明确"
                        "不代表马克思立场的一般分析，不能虚构人物事实、经历或观点。"
                    ),
                }, {}, keep_for_next_turn=False))
                self._on_status("已达到执行迭代上限，正在整理回答")
            request_messages = [
                deepcopy(item.api_message) for item in working_messages
            ]
            request_tools = [] if wrapup else deepcopy(tools)
            counter = getattr(self._client, "count_stream_input", None)
            if callable(counter):
                try:
                    input_tokens = counter(request_messages, request_tools)
                except Exception as error:
                    raise self._fail(
                        "model input token counting failed",
                        stage="context_preparation",
                        code=AgentErrorCode.CONTEXT_ERROR,
                        details={
                            "error_type": type(error).__name__,
                            "message": str(error),
                        },
                    ) from error
                if (
                    request_number > 1
                    and input_tokens >= int(self._context_window * 0.75)
                    and prepare_request is not None
                ):
                    pending_start = max(initial_message_count - 1, 0)
                    pending_messages = [
                        deepcopy(item.api_message)
                        for item in working_messages[pending_start:]
                    ]
                    try:
                        prepared = prepare_request(pending_messages)
                    except AgentRunError as error:
                        for event in error.trace:
                            self._record(
                                event.kind,
                                event.payload,
                                duration_seconds=event.duration_seconds,
                            )
                        raise AgentRunError(
                            str(error),
                            tuple(self._trace),
                            code=error.code,
                            details=error.details,
                            cancelled=error.cancelled,
                        ) from error
                    except Exception as error:
                        raise self._fail(
                            "unexpected context preparation failure",
                            stage="context_preparation",
                            code=AgentErrorCode.UNEXPECTED_ERROR,
                            details={
                                "error_type": type(error).__name__,
                                "message": str(error),
                            },
                        ) from error
                    request_messages = [
                        deepcopy(message) for message in prepared.messages
                    ]
                    available = dict(prepared.visible_fragments)
                    available.update(current_run_fragments)
                    for event in prepared.trace:
                        self._record(
                            event.kind,
                            event.payload,
                            duration_seconds=event.duration_seconds,
                        )
                    try:
                        input_tokens = counter(request_messages, request_tools)
                    except Exception as error:
                        raise self._fail(
                            "model input token counting failed",
                            stage="context_preparation", code=AgentErrorCode.CONTEXT_ERROR,
                            details={"error_type": type(error).__name__, "message": str(error)},
                        ) from error
                if input_tokens + self._max_output_tokens > self._context_window:
                    raise self._fail(
                        "current Agent context exceeds the model limit",
                        stage="context_preparation",
                        code=AgentErrorCode.CONTEXT_ERROR,
                        details={
                            "input_tokens": input_tokens,
                            "max_output_tokens": self._max_output_tokens,
                            "context_window": self._context_window,
                        },
                    )
            else:
                input_tokens = None

            request_builder = getattr(self._client, "build_stream_request", None)
            if callable(request_builder):
                request_payload = request_builder(request_messages, request_tools)
            else:
                request_payload = {
                    "messages": request_messages,
                    "tools": request_tools,
                }

            budget = wrapup_budget if wrapup else _RetryBudget(self._max_auto_retries)
            assert budget is not None
            attempt = 0
            while True:
                self._check_limits()
                attempt += 1
                reasoning_checkpoint = self._reasoning_length
                self._record(
                    TraceKind.MODEL_REQUEST,
                    {
                        "purpose": "agent",
                        "phase": "wrapup" if wrapup else "normal",
                        "request_number": request_number,
                        "attempt": attempt,
                        "input_tokens": input_tokens,
                        "request": request_payload,
                    },
                )
                try:
                    response = self._read_response(
                        request_messages,
                        request_tools,
                    )
                except AgentRunError as error:
                    if not self._retry_failure(error, budget):
                        raise
                    self._reasoning_length = reasoning_checkpoint
                    self._on_reasoning_reset(reasoning_checkpoint)
                    continue
                if response.tool_calls:
                    if wrapup:
                        raise self._fail(
                            "closing response must not call tools", stage="tool_call_validation",
                            code=AgentErrorCode.INVALID_MODEL_RESPONSE,
                        )
                    break
                if response.finish_reason != "stop":
                    raise self._fail(
                        "final response has an invalid finish reason",
                        stage="final_response_validation", code=AgentErrorCode.PROVIDER_ERROR,
                        details={"source": "model_response", "finish_reason": response.finish_reason},
                    )
                try:
                    final_response = parse_final_response(
                        response.content or "", available,
                        forbidden_identifiers=internal_identifiers,
                    )
                except FinalResponseError as error:
                    failure = self._fail(
                        str(error), stage="final_response_validation",
                        code=AgentErrorCode.INVALID_MODEL_RESPONSE,
                        details={"error_type": type(error).__name__,
                                 "reason": "response_format" if isinstance(error, ResponseFormatError)
                                 else "evidence_boundary"},
                    )
                    if self._retry_failure(failure, budget):
                        continue
                    raise failure from error
                break
            if response.tool_calls:
                if response.finish_reason not in {"tool_calls", "stop"}:
                    raise self._fail(
                        "tool call has an invalid finish reason",
                        stage="tool_call_validation",
                        code=AgentErrorCode.PROVIDER_ERROR,
                        details={
                            "source": "model_response",
                            "finish_reason": response.finish_reason,
                        },
                    )
                queries: list[tuple[_ToolCallBuilder, str]] = []
                call_ids: set[str] = set()
                try:
                    for call in response.tool_calls:
                        query = self._query(call)
                        if call.id in call_ids or call.id in internal_identifiers:
                            raise ValueError("tool call identifiers must be unique")
                        call_ids.add(str(call.id))
                        queries.append((call, query))
                except ValueError as error:
                    raise self._fail(
                        str(error),
                        stage="tool_call_validation",
                        code=AgentErrorCode.INVALID_MODEL_RESPONSE,
                        details={"error_type": type(error).__name__},
                    ) from error
                self._on_status("正在查找材料")
                assistant_message: dict[str, Any] = {
                    "role": "assistant",
                    "content": response.content or "",
                    "tool_calls": [
                        call.to_api_dict() for call in response.tool_calls
                    ],
                }
                if response.reasoning_content:
                    assistant_message["reasoning_content"] = response.reasoning_content
                working_messages.append(_RunMessage(assistant_message, {}))
                for call, query in queries:
                    self._check_limits()
                    tool_started = self._clock()
                    try:
                        search_result = self._search.search(query)
                    except SearchQueryError as error:
                        raise self._fail(
                            "search query cannot be executed",
                            stage="tool_execution",
                            code=AgentErrorCode.INVALID_MODEL_RESPONSE,
                            details={
                                "error_type": type(error).__name__,
                                "message": str(error),
                            },
                            duration_seconds=self._clock() - tool_started,
                        ) from error
                    except RetrievalError as error:
                        raise self._fail(
                            "corpus search failed",
                            stage="tool_execution",
                            code=AgentErrorCode.MATERIAL_ERROR,
                            details={
                                "error_type": type(error).__name__,
                                "message": str(error),
                            },
                            duration_seconds=self._clock() - tool_started,
                        ) from error
                    except Exception as error:
                        raise self._fail(
                            "unexpected search failure",
                            stage="tool_execution",
                            code=AgentErrorCode.UNEXPECTED_ERROR,
                            details={
                                "error_type": type(error).__name__,
                                "message": str(error),
                            },
                            duration_seconds=self._clock() - tool_started,
                        ) from error
                    for fragment in search_result.fragments:
                        available[fragment.fragment_id] = fragment
                        current_run_fragments[fragment.fragment_id] = fragment
                    tool_payload = search_result.to_tool_dict()
                    internal_identifiers.add(str(call.id))
                    self._record(
                        TraceKind.TOOL_RESULT,
                        {
                            "tool_call_id": call.id,
                            "name": "search_corpus",
                            "arguments": {"query": query},
                            "result": tool_payload,
                        },
                        duration_seconds=self._clock() - tool_started,
                    )
                    working_messages.append(
                        _RunMessage({
                            "role": "tool",
                            "tool_call_id": call.id,
                            "content": json.dumps(
                                tool_payload,
                                ensure_ascii=False,
                                separators=(",", ":"),
                            ),
                        }, {"corpus_digest": search_result.corpus_digest})
                    )
                request_number += 1
                continue

            if not final_response.evidence:
                decision = self._check_empty_evidence(
                    original_user_content,
                    final_response.answer,
                    budget=wrapup_budget if wrapup else None,
                )
                if decision.decision == "retry":
                    if wrapup and not budget.consume():
                        raise self._fail(
                            "收尾回答仍未通过检查，自动重试机会已用完。",
                            stage="empty_evidence_checker",
                            code=AgentErrorCode.INVALID_MODEL_RESPONSE,
                            details={"reason": "checker_rejected", "feedback": decision.feedback},
                        )
                    working_messages.extend(
                        (
                            _RunMessage(
                                {
                                    "role": "assistant",
                                    "content": final_response.answer,
                                },
                                {},
                                keep_for_next_turn=False,
                            ),
                            _RunMessage(
                                {
                                    "role": "user",
                                    "content": self._checker_feedback(
                                        decision.feedback
                                    ),
                                },
                                {},
                                keep_for_next_turn=False,
                            ),
                        )
                    )
                    self._on_status(
                        f"正在调整回答（{budget.used}/{budget.limit}）" if wrapup else "正在调整回答"
                    )
                    if not wrapup:
                        request_number += 1
                    continue

            final_message: dict[str, Any] = {
                "role": "assistant",
                "content": response.content,
            }
            if response.reasoning_content:
                final_message["reasoning_content"] = response.reasoning_content
            working_messages.append(_RunMessage(final_message, {}))
            kept_messages = [
                item for item in working_messages if item.keep_for_next_turn
            ]
            return AgentRunResult(
                response=final_response,
                messages=tuple(item.api_message for item in kept_messages),
                message_metadata=tuple(item.metadata for item in kept_messages),
                visible_fragments=available,
                trace=tuple(self._trace),
            )

    def run(
        self,
        messages: Sequence[dict[str, Any]],
        *,
        visible_fragments: Mapping[str, CorpusFragment] | None = None,
        prepare_request: Callable[
            [Sequence[dict[str, Any]]], PreparedAgentRequest
        ]
        | None = None,
    ) -> AgentRunResult:
        try:
            return self._run(
                messages,
                visible_fragments=visible_fragments,
                prepare_request=prepare_request,
            )
        except AgentRunError:
            self._on_reasoning_reset(0)
            raise
        finally:
            self._cancelled.clear()
