"""Background execution for one Agent turn."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from threading import Event
from time import monotonic
from typing import Any

from PySide6.QtCore import QObject, Signal, Slot

from persona_atlas.agent.context import ContextBuilder, ConversationSummary
from persona_atlas.agent.runner import AgentRunner, TraceEvent, TraceKind
from persona_atlas.agent.turn import AgentTurn, AgentTurnError, AgentTurnResult
from persona_atlas.llm.client import DeepSeekClient
from persona_atlas.llm.settings import ModelSettings
from persona_atlas.paths import AppPaths
from persona_atlas.retrieval.search import SearchSession
from persona_atlas.storage.conversations import StoredMessage


TurnFactory = Callable[..., tuple[Any, AgentRunner | None]]


_SETTINGS_FAILURES = frozenset(
    {
        "API Key 无效或没有访问权限，请检查模型设置。",
        "API 地址或模型配置不可用，请检查模型设置。",
        "无法连接在线模型，请检查网络或 API 地址。",
        "连接在线模型失败，可以重试。",
    }
)


def _default_turn(
    paths: AppPaths,
    settings: ModelSettings,
    api_key: str,
    *,
    on_delta: Callable[[str], None],
    on_reset: Callable[[], None],
    on_status: Callable[[str], None],
    is_cancelled: Callable[[], bool],
) -> tuple[AgentTurn, AgentRunner]:
    client = DeepSeekClient(settings, api_key)
    runner = AgentRunner(
        client,
        SearchSession(paths.index_db),
        on_answer_delta=on_delta,
        on_answer_reset=on_reset,
        on_status=on_status,
        is_cancelled=is_cancelled,
    )
    context = ContextBuilder(
        paths.index_db,
        client,
        context_window=settings.context_window,
        max_output_tokens=settings.max_output_tokens,
    )
    return AgentTurn(context, runner), runner


def _safe_failure(message: str) -> str:
    lowered = message.casefold()
    if "corpus" in lowered or "index" in lowered or "material" in lowered:
        return "本地材料库暂时不可用，请检查材料库后重试。"
    if "context" in lowered or "too long" in lowered:
        return "当前对话内容过长，请缩短问题后重试。"
    if "authenticationerror" in lowered or "permissiondeniederror" in lowered:
        return "API Key 无效或没有访问权限，请检查模型设置。"
    if "badrequesterror" in lowered or "notfounderror" in lowered:
        return "API 地址或模型配置不可用，请检查模型设置。"
    if "ratelimiterror" in lowered or "quota" in lowered:
        return "模型服务当前限流或额度不足，请稍后重试。"
    if (
        "apiconnectionerror" in lowered
        or "apitimeouterror" in lowered
        or "network" in lowered
        or "connection" in lowered
    ):
        return "无法连接在线模型，请检查网络或 API 地址。"
    if "request failed" in lowered:
        return "连接在线模型失败，可以重试。"
    return "回答没有完整生成，可以重试。"


def failure_needs_settings(message: str) -> bool:
    """Return whether changing the model connection could resolve a safe failure."""

    return message in _SETTINGS_FAILURES


class AgentWorker(QObject):
    """Run model and corpus work off the PySide main thread."""

    status_changed = Signal(str)
    answer_delta = Signal(str)
    answer_reset = Signal()
    succeeded = Signal(object)
    failed = Signal(str, object, object)
    cancelled = Signal(object, object)
    finished = Signal()

    def __init__(
        self,
        paths: AppPaths,
        settings: ModelSettings,
        api_key: str,
        history: Sequence[StoredMessage],
        current_user_message: dict[str, Any],
        summary: ConversationSummary | None,
        *,
        turn_factory: TurnFactory = _default_turn,
    ) -> None:
        super().__init__()
        self._paths = paths
        self._settings = settings
        self._api_key = api_key
        self._history = tuple(history)
        self._current_user_message = dict(current_user_message)
        self._summary = summary
        self._turn_factory = turn_factory
        self._cancelled = Event()
        self._runner: AgentRunner | None = None

    @Slot()
    def run(self) -> None:
        started = monotonic()
        stage = "initialization"
        try:
            if self._cancelled.is_set():
                self.cancelled.emit((), None)
                return
            self.status_changed.emit("处理中")
            turn, self._runner = self._turn_factory(
                self._paths,
                self._settings,
                self._api_key,
                on_delta=self.answer_delta.emit,
                on_reset=self.answer_reset.emit,
                on_status=self.status_changed.emit,
                is_cancelled=self._cancelled.is_set,
            )
            stage = "execution"
            result: AgentTurnResult = turn.execute(
                self._history,
                self._current_user_message,
                self._summary,
            )
            if self._cancelled.is_set():
                self.cancelled.emit(result.trace, result.summary_update)
            else:
                self.succeeded.emit(result)
        except AgentTurnError as error:
            if self._cancelled.is_set() or "cancelled" in str(error).casefold():
                self.cancelled.emit(error.trace, error.summary_update)
            else:
                self.failed.emit(
                    _safe_failure(str(error)),
                    error.trace,
                    error.summary_update,
                )
        except Exception as error:
            trace = (
                TraceEvent(
                    0,
                    TraceKind.ERROR,
                    int((monotonic() - started) * 1000),
                    {"stage": stage, "error_type": type(error).__name__},
                ),
            )
            if self._cancelled.is_set():
                self.cancelled.emit(trace, None)
            else:
                self.failed.emit(_safe_failure(str(error)), trace, None)
        finally:
            self.finished.emit()

    def cancel(self) -> None:
        self._cancelled.set()
        if self._runner is not None:
            self._runner.cancel()
