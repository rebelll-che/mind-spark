"""Versioned REST and run event stream for the desktop client."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import asdict, dataclass, field, replace
from hashlib import sha256
import json
import logging
from typing import TYPE_CHECKING

from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from mind_spark.paths import AppPaths
from mind_spark.server.local_data import LocalData
from mind_spark.server.model_settings import ModelSettingsError, ModelSettingsService
from mind_spark.storage.conversations import ConversationStore, StoredRun
from mind_spark.thought_systems import DEFAULT_SUBJECT_ID, get_thought_system, list_thought_systems

if TYPE_CHECKING:
    from mind_spark.server.runs import RunOutcome, TurnExecution


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


class RunRequest(BaseModel):
    submission_id: str = Field(min_length=1, max_length=128)
    text: str = Field(max_length=500_000)
    model_id: str | None = None
    reasoning_effort: str | None = None
    conversation_id: str | None = None
    subject_id: str | None = None


class RetryRequest(BaseModel):
    submission_id: str = Field(min_length=1, max_length=128)
    model_id: str | None = None
    reasoning_effort: str | None = None


class RenameRequest(BaseModel):
    title: str = Field(min_length=1, max_length=1000)


@dataclass
class ActiveRun:
    run_id: str
    conversation_id: str
    execution: TurnExecution
    retry_sequence: int | None = None
    sequence: int = 0
    status: str = "running"
    phase: str = "处理中"
    reasoning: str = ""
    subscribers: set[asyncio.Queue] = field(default_factory=set)

    def snapshot(self) -> dict:
        return {
            "type": "snapshot", "run_id": self.run_id, "conversation_id": self.conversation_id,
            "status": self.status, "phase": self.phase, "reasoning": self.reasoning, "sequence": self.sequence,
        }

    def publish(self, event_type: str, **data) -> None:
        self.sequence += 1
        event = {
            "type": event_type, "run_id": self.run_id, "sequence": self.sequence,
            "status": self.status, **data,
        }
        for queue in self.subscribers:
            if queue.full():
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait(self.snapshot())
            else:
                queue.put_nowait(event)


_ACTIVE = {"running", "queued", "cancelling"}


class Service:
    def __init__(self, paths: AppPaths, data: LocalData) -> None:
        self.paths = paths
        self.data = data
        self.store = ConversationStore(paths.user_db, connection=data.connection, owner_id=data.user_id)
        self.store.recover_interrupted_runs(status="interrupted")
        self.models = ModelSettingsService(data.connection, settings_path=paths.root / "settings.json")
        self.active: ActiveRun | None = None
        self.task: asyncio.Task | None = None
        self.discovery: asyncio.Task | None = None
        self.cancel_task: asyncio.Task | None = None
        self.storage_failed = False
        self.closing = False

    def require_idle(self) -> None:
        if self.closing or self.storage_failed:
            raise ApiError(503, "storage_unavailable", "暂时无法保存，请重新打开 Mind Spark。")
        if self.active is not None:
            raise ApiError(409, "run_active", "请等当前回答结束后再操作。")

    def conversation(self, conversation_id: str):
        value = self.store.get_conversation(conversation_id)
        if value is None:
            raise ApiError(404, "not_found", "找不到这条会话。")
        return value

    def run(self, run_id: str) -> StoredRun:
        try:
            run = self.store.get_run(run_id)
        except KeyError:
            raise ApiError(404, "not_found", "找不到这次问答。") from None
        self.conversation(run.conversation_id)
        return run

    def conversation_detail(self, conversation_id: str) -> dict:
        conversation = self.conversation(conversation_id)
        stored_messages = self.store.load_messages(conversation_id)
        original_order = {item.id: item.sequence for item in stored_messages if item.kind == "user"}
        runs = sorted(
            self.store.list_runs(conversation_id),
            key=lambda run: original_order.get(run.user_message_id, len(stored_messages)),
        )
        messages = []
        for item in stored_messages:
            if item.kind in {"user", "assistant_final"}:
                messages.append({
                    "id": item.id, "run_id": item.run_id, "sequence": item.sequence,
                    "kind": item.kind, "display_text": item.display_text, "created_at": item.created_at,
                    "api_message": {"content": item.api_message.get("content")}, "metadata": {},
                })
        return {
            "conversation": asdict(conversation), "messages": messages,
            "runs": [asdict(run) for run in runs],
            "compressed": sorted(self.store.compressed_user_message_ids(conversation_id)),
            "reasoning": {run.id: self.store.load_reasoning(run.id) for run in runs if run.status == "completed"},
            "notices": {
                run.id: self.store.load_execution_limit_notice(run.id, completed=run.status == "completed")
                for run in runs
            },
            "evidence": {
                run.final_message_id: [asdict(claim) for claim in self.store.load_evidence(run.final_message_id)]
                for run in runs if run.final_message_id
            },
        }

    def _context(
        self,
        conversation_id: str,
        before: int | None,
        *,
        messages=None,
        runs=None,
    ):
        if messages is None:
            messages = self.store.load_messages(conversation_id)
        if runs is None:
            runs = self.store.list_runs(conversation_id)
        question_by_run = {run.id: run.user_message_id for run in runs}
        later_messages = defaultdict(list)
        for message in messages:
            if message.kind != "user":
                later_messages[question_by_run.get(message.run_id)].append(message)
        history = []
        for message in messages:
            if message.kind == "user" and (before is None or message.sequence < before):
                history.append(message)
                history.extend(replace(item, sequence=message.sequence) for item in later_messages[message.id])
        summary = self.store.load_summary(conversation_id)
        if summary is not None and (before is None or summary.through_sequence < before):
            from mind_spark.agent.context import ConversationSummary

            return history, ConversationSummary(summary.content, summary.through_sequence)
        return history, None

    def submit(self, request: RunRequest | RetryRequest, *, retry_id: str | None = None) -> dict:
        values = request.model_dump(exclude={"submission_id"})
        fingerprint = sha256(json.dumps([retry_id, values], sort_keys=True).encode()).hexdigest()
        known = self.data.connection.execute(
            """SELECT request_fingerprint, conversation_id, user_message_id, run_id FROM run_submissions
               WHERE owner_id = ? AND submission_id = ?""",
            (self.data.user_id, request.submission_id),
        ).fetchone()
        if known is not None:
            if known[0] != fingerprint:
                raise ApiError(409, "submission_conflict", "这次发送已对应另一条请求。")
            self.run(known["run_id"])
            return {key: known[key] for key in ("conversation_id", "user_message_id", "run_id")}
        self.require_idle()
        before = None
        cached_messages = None
        cached_runs = None
        if retry_id is not None:
            original = self.run(retry_id)
            conversation = self.conversation(original.conversation_id)
            conversation_id, subject_id = conversation.id, conversation.subject_id
            cached_runs = self.store.list_runs(conversation_id)
            attempts = [run for run in cached_runs if run.user_message_id == original.user_message_id]
            if original.status not in {"failed", "cancelled", "interrupted"} or attempts[-1].id != retry_id:
                raise ApiError(409, "retry_unavailable", "这条问题已有较新的运行结果。")
            cached_messages = self.store.load_messages(conversation_id)
            question = next((message for message in cached_messages if message.id == original.user_message_id), None)
            if question is None or not question.display_text:
                raise ApiError(404, "not_found", "原问题已不存在。")
            text, before = question.display_text, question.sequence
        else:
            assert isinstance(request, RunRequest)
            text = request.text.strip()
            if not text:
                raise ApiError(422, "invalid_question", "请输入问题。")
            conversation_id = request.conversation_id
            if conversation_id:
                subject_id = self.conversation(conversation_id).subject_id
            else:
                subject_id = request.subject_id or DEFAULT_SUBJECT_ID
                try:
                    get_thought_system(subject_id)
                except ValueError:
                    raise ApiError(422, "invalid_subject", "请选择可用的思想体系。") from None
        settings, key = self.models.resolve_run(request.model_id, request.reasoning_effort)
        history, summary = (
            self._context(conversation_id, before, messages=cached_messages, runs=cached_runs)
            if conversation_id else ((), None)
        )
        conversation_id, started = self.store.save_submission(
            request.submission_id, fingerprint, text=text, conversation_id=conversation_id,
            subject_id=subject_id, retry_id=retry_id,
        )
        from mind_spark.server.runs import TurnExecution

        execution = TurnExecution(
            self.paths, settings, key, history, {"role": "user", "content": text}, summary,
            subject_id=subject_id,
        )
        active = ActiveRun(started.run_id, conversation_id, execution, before)
        self.active = active
        self.task = asyncio.create_task(self._execute(active))
        return {"conversation_id": conversation_id, **asdict(started)}

    async def _execute(self, active: ActiveRun) -> None:
        loop = asyncio.get_running_loop()

        def notify(kind, value):
            if not loop.is_closed():
                loop.call_soon_threadsafe(self._progress, active, kind, value)

        try:
            outcome = await asyncio.to_thread(
                active.execution.run, on_status=lambda value: notify("phase", value),
                on_reasoning_delta=lambda value: notify("reasoning_delta", value),
                on_reasoning_reset=lambda value: notify("reasoning_reset", value),
            )
            self._save_outcome(active, outcome)
        except Exception:
            logging.getLogger("mind_spark").exception("backend could not save a run")
            try:
                self.store.fail_run(active.run_id, "failed", "回答无法保存，可以重试。", ())
                active.status = "failed"
            except Exception:
                logging.getLogger("mind_spark").exception("backend storage is unavailable")
                self.storage_failed = True
                active.status = "storage_unavailable"
        finally:
            if self.active is active:
                self.active = None
            active.publish("terminal")

    def _save_outcome(self, active: ActiveRun, outcome: RunOutcome) -> None:
        keep_summary = active.retry_sequence is None
        cancelled = active.status == "cancelling" or outcome.status == "cancelled"
        if not cancelled and outcome.result is not None:
            result = outcome.result
            self.store.complete_run(
                active.run_id, result.api_messages, result.response, result.trace,
                message_metadata=result.message_metadata, summary_update=result.summary_update,
                keep_conversation_summary=keep_summary, invalidate_summary_at=active.retry_sequence,
            )
            active.status = "completed"
            return
        status = "cancelled" if cancelled else "failed"
        self.store.fail_run(
            active.run_id, status, None if cancelled else outcome.error,
            outcome.trace, summary_update=outcome.summary_update, keep_conversation_summary=keep_summary,
        )
        active.status = status

    def _progress(self, active: ActiveRun, kind: str, value: str | int) -> None:
        if self.active is not active or active.status != "running":
            return
        if kind == "phase":
            active.phase = str(value)
        elif kind == "reasoning_delta":
            active.reasoning += str(value)
        else:
            active.reasoning = active.reasoning[:int(value)]
        active.publish(kind, value=value)

    def state(self, run_id: str) -> dict:
        run = self.run(run_id)
        if self.active is not None and self.active.run_id == run_id:
            return self.active.snapshot()
        return {
            "type": "snapshot", "run_id": run.id, "conversation_id": run.conversation_id,
            "status": "storage_unavailable" if self.storage_failed and run.status in _ACTIVE else run.status,
            "sequence": 0, "phase": "", "reasoning": self.store.load_reasoning(run.id),
        }

    def cancel(self, run_id: str) -> dict:
        self.run(run_id)
        active = self.active
        if active is not None and active.run_id == run_id and active.status == "running":
            active.status = "cancelling"
            active.phase = "正在停止……"
            active.publish("phase", value=active.phase)
            self.cancel_task = asyncio.create_task(self._cancel_worker(active))
        return self.state(run_id)

    async def _cancel_worker(self, active: ActiveRun) -> None:
        try:
            await asyncio.to_thread(active.execution.cancel)
        except Exception as error:
            logging.getLogger("mind_spark").warning("could not close model stream (%s)", type(error).__name__)

    async def events(self, run_id: str):
        active = self.active
        if active is None or active.run_id != run_id:
            yield _event(self.state(run_id))
            return
        queue = asyncio.Queue(maxsize=128)
        active.subscribers.add(queue)
        try:
            snapshot = active.snapshot()
            yield _event(snapshot)
            if snapshot["status"] not in _ACTIVE:
                return
            while True:
                try:
                    value = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                yield _event(value)
                if value["status"] not in _ACTIVE:
                    return
        finally:
            active.subscribers.discard(queue)

    async def close(self) -> None:
        self.closing = True
        if self.discovery is not None:
            self.discovery.cancel()
        if self.active is not None:
            self.cancel(self.active.run_id)
        pending = {task for task in (self.task, self.cancel_task) if task is not None and not task.done()}
        if pending:
            await asyncio.wait(pending, timeout=2.0)


def _event(data: dict) -> str:
    return "data: " + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n\n"


def register_routes(app: FastAPI, service: Service) -> None:
    routes = APIRouter(prefix="/api/v1")

    @app.exception_handler(ApiError)
    async def api_error(_request: Request, error: ApiError):
        return JSONResponse({"code": error.code, "message": str(error)}, status_code=error.status)

    @app.exception_handler(ModelSettingsError)
    async def settings_error(_request: Request, error: ModelSettingsError):
        return JSONResponse({"code": error.code, "message": str(error)}, status_code=422)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, _error: RequestValidationError):
        return JSONResponse({"code": "invalid_request", "message": "请求内容有误。"}, status_code=422)

    @routes.get("/me")
    async def me():
        return {"user_id": service.data.user_id, "mode": "local"}

    @routes.get("/thought-systems")
    async def thought_systems():
        return [asdict(subject) for subject in list_thought_systems()]

    @routes.get("/conversations")
    async def conversations():
        return [asdict(conversation) for conversation in service.store.list_conversations()]

    @routes.get("/conversations/{conversation_id}")
    async def conversation(conversation_id: str):
        return service.conversation_detail(conversation_id)

    @routes.patch("/conversations/{conversation_id}")
    async def rename(conversation_id: str, request: RenameRequest):
        service.require_idle()
        service.conversation(conversation_id)
        if not request.title.strip():
            raise ApiError(422, "invalid_title", "请输入对话名称。")
        service.store.rename_conversation(conversation_id, request.title)
        return asdict(service.conversation(conversation_id))

    @routes.delete("/conversations/{conversation_id}")
    async def delete(conversation_id: str):
        service.require_idle()
        service.conversation(conversation_id)
        service.store.delete_conversation(conversation_id)
        return {"deleted": True}

    @routes.post("/runs", status_code=202)
    async def submit(request: RunRequest):
        return service.submit(request)

    @routes.get("/runs/{run_id}")
    async def state(run_id: str):
        return service.state(run_id)

    @routes.get("/runs/{run_id}/events")
    async def events(run_id: str):
        service.run(run_id)
        return StreamingResponse(service.events(run_id), media_type="text/event-stream", headers={"Cache-Control": "no-store"})

    @routes.post("/runs/{run_id}/cancel")
    async def cancel(run_id: str):
        return service.cancel(run_id)

    @routes.post("/runs/{run_id}/retry", status_code=202)
    async def retry(run_id: str, request: RetryRequest):
        return service.submit(request, retry_id=run_id)

    @routes.get("/runs/{run_id}/evidence")
    async def evidence(run_id: str):
        run = service.run(run_id)
        return [asdict(claim) for claim in service.store.load_evidence(run.final_message_id)] if run.final_message_id else []

    @routes.get("/runs/{run_id}/trace")
    async def trace(run_id: str):
        service.run(run_id)
        if not service.models.get()["developer_mode"]:
            raise ApiError(403, "developer_mode_disabled", "请先在设置中启用开发者模式。")
        return [asdict(item) for item in service.store.load_trace(run_id)]

    @routes.get("/settings/models")
    async def settings():
        return service.models.get()

    @routes.put("/settings/models")
    async def save_settings(request: dict):
        service.require_idle()
        return service.models.save(request)

    @routes.post("/settings/models/credential-status")
    async def credential_status(request: dict):
        return service.models.credential_status(request)

    @routes.post("/settings/models/reveal-key")
    async def reveal_key(request: dict):
        return JSONResponse(service.models.reveal(request), headers={"Cache-Control": "no-store"})

    @routes.post("/settings/models/test-connection")
    async def test_connection(request: dict):
        return await service.models.test_connection(request)

    @routes.post("/settings/models/discover")
    async def discover(request: dict):
        return await service.models.discover(request)

    app.include_router(routes)
