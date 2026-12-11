"""Execute an Agent turn independently of the desktop event loop."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from threading import Event
from time import monotonic
from typing import Any

from mind_spark.agent.context import ContextBuilder, ConversationSummary
from mind_spark.agent.runner import (
    AgentErrorCode,
    AgentRunner,
    TraceEvent,
    TraceKind,
)
from mind_spark.agent.prompts import PromptResourcesError, build_system_prompt, load_prompt_guides
from mind_spark.agent.turn import AgentTurn, AgentTurnError, AgentTurnResult
from mind_spark.llm.client import DeepSeekClient
from mind_spark.llm.settings import ModelSettings
from mind_spark.paths import AppPaths
from mind_spark.retrieval.search import SearchSession
from mind_spark.storage.conversations import StoredMessage
from mind_spark.thought_systems import get_thought_system


TurnFactory = Callable[..., tuple[Any, AgentRunner | None]]


def _default_turn(
    paths: AppPaths,
    settings: ModelSettings,
    api_key: str,
    *,
    subject_id: str,
    on_reasoning_delta: Callable[[str], None] | None,
    on_reasoning_reset: Callable[[int], None] | None,
    on_status: Callable[[str], None] | None,
    is_cancelled: Callable[[], bool],
) -> tuple[AgentTurn, AgentRunner]:
    subject = get_thought_system(subject_id)
    expression_guide, overview = load_prompt_guides(paths.corpus, subject.id)
    system_prompt = build_system_prompt(subject, expression_guide=expression_guide, overview=overview)
    client = DeepSeekClient(settings, api_key)
    runner = AgentRunner(
        client,
        SearchSession(paths.index_db),
        on_reasoning_delta=on_reasoning_delta,
        on_reasoning_reset=on_reasoning_reset,
        on_status=on_status,
        is_cancelled=is_cancelled,
        max_iterations=settings.max_agent_iterations,
        max_auto_retries=settings.max_auto_retries,
        max_run_seconds=settings.run_timeout_seconds,
        context_window=settings.context_window,
        max_output_tokens=settings.max_output_tokens,
        redact_values=(api_key,),
    )
    context = ContextBuilder(
        paths.index_db,
        client,
        system_prompt=system_prompt,
        context_window=settings.context_window,
        max_output_tokens=settings.max_output_tokens,
        redact_values=(api_key,),
        retry_waiter=runner.wait_for_retry,
        is_cancelled=is_cancelled,
        max_auto_retries=settings.max_auto_retries,
        summary_max_output_tokens=settings.summary_max_output_tokens,
        check_run_limits=runner.ensure_running,
    )
    return AgentTurn(context, runner), runner


def _provider_message(details: Mapping[str, Any]) -> str | None:
    body = details.get("body")
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict) and isinstance(error.get("message"), str):
            return error["message"]
    message = details.get("message")
    return message if isinstance(message, str) and message else None


def _safe_failure(
    code: AgentErrorCode,
    details: Mapping[str, Any],
) -> str:
    if code == AgentErrorCode.MATERIAL_ERROR:
        if details.get("reason") == "prompt_resources":
            return "缺少内置原著资料，请重新安装应用。"
        return "本地资料库暂时不可用，请重启或重新安装应用。"
    if code == AgentErrorCode.CONTEXT_ERROR:
        return "当前对话内容过长，请缩短问题后重试。"
    if code == AgentErrorCode.INVALID_MODEL_RESPONSE:
        if details.get("reason") == "checker_rejected":
            return "未能生成有效回答，请重试。"
        return "模型返回的内容不完整，请重试。"
    if code == AgentErrorCode.REACT_ITERATION_LIMIT:
        limit = details.get("max_iterations")
        if isinstance(limit, int):
            return f"查找次数已达上限（{limit} 轮），本次回答未能完成。"
        return "查找次数已达上限，本次回答未能完成。"
    if code == AgentErrorCode.PROVIDER_ERROR:
        status = details.get("status_code")
        suffix = f"（HTTP {status}）" if isinstance(status, int) else ""
        provider_message = _provider_message(details)
        if provider_message:
            return f"模型服务请求失败{suffix}：{provider_message}"
        return f"模型服务请求失败{suffix}，可以重试。"
    return "回答没有完整生成，可以重试。"


@dataclass(frozen=True, slots=True)
class RunOutcome:
    status: str
    trace: tuple[TraceEvent, ...] = ()
    summary_update: ConversationSummary | None = None
    result: AgentTurnResult | None = None
    error: str = ""


class TurnExecution:
    def __init__(
        self,
        paths: AppPaths,
        settings: ModelSettings,
        api_key: str,
        history: Sequence[StoredMessage],
        current_user_message: dict[str, Any],
        summary: ConversationSummary | None,
        *,
        subject_id: str,
        turn_factory: TurnFactory = _default_turn,
    ) -> None:
        self._paths = paths
        self._settings = settings
        self._api_key = api_key
        self._history = tuple(history)
        self._current_user_message = dict(current_user_message)
        self._summary = summary
        self._subject_id = subject_id
        self._turn_factory = turn_factory
        self._cancelled = Event()
        self._runner: AgentRunner | None = None

    def run(
        self,
        *,
        on_status: Callable[[str], None] | None = None,
        on_reasoning_delta: Callable[[str], None] | None = None,
        on_reasoning_reset: Callable[[int], None] | None = None,
    ) -> RunOutcome:
        if self._cancelled.is_set():
            return RunOutcome("cancelled")

        started = monotonic()
        stage = "initialization"
        try:
            if on_status is not None:
                on_status("处理中")
            turn, self._runner = self._turn_factory(
                self._paths,
                self._settings,
                self._api_key,
                subject_id=self._subject_id,
                on_reasoning_delta=on_reasoning_delta,
                on_reasoning_reset=on_reasoning_reset,
                on_status=on_status,
                is_cancelled=self._cancelled.is_set,
            )
            stage = "execution"
            result = turn.execute(self._history, self._current_user_message, self._summary)
            if self._cancelled.is_set():
                return RunOutcome("cancelled", tuple(result.trace), result.summary_update)
            return RunOutcome("completed", tuple(result.trace), result.summary_update, result)
        except AgentTurnError as error:
            if self._cancelled.is_set() or error.cancelled:
                return RunOutcome("cancelled", tuple(error.trace), error.summary_update)
            return RunOutcome(
                "failed",
                tuple(error.trace),
                error.summary_update,
                error=_safe_failure(error.code, error.details),
            )
        except Exception as error:
            cancelled = self._cancelled.is_set()
            prompt_error = isinstance(error, PromptResourcesError)
            code = (
                AgentErrorCode.CANCELLED if cancelled else
                AgentErrorCode.MATERIAL_ERROR if prompt_error else AgentErrorCode.UNEXPECTED_ERROR
            )
            details = {"error_type": type(error).__name__}
            if prompt_error:
                details.update(reason="prompt_resources", message=str(error))
            trace = (
                TraceEvent(
                    0,
                    TraceKind.ERROR,
                    int((monotonic() - started) * 1000),
                    {
                        "stage": "prompt_preparation" if prompt_error else stage,
                        "code": code.value,
                        "message": "运行已取消。" if cancelled else "回答没有完整生成，可以重试。",
                        "details": details,
                    },
                ),
            )
            if cancelled:
                return RunOutcome("cancelled", trace)
            return RunOutcome("failed", trace, error=_safe_failure(code, details))

    def cancel(self) -> None:
        self._cancelled.set()
        if self._runner is not None:
            self._runner.cancel()
