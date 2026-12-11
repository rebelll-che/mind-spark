"""Unit tests for the local FastAPI /api/v1 service contract."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import asdict, replace
from pathlib import Path
import sqlite3
from threading import Event

import httpx

from mind_spark.agent.context import ConversationSummary
from mind_spark.agent.final_response import FinalResponse
from mind_spark.agent.runner import TraceEvent
from mind_spark.llm.client import CheckerResult, ModelDelta
from mind_spark.llm.credentials import ApiKeyStore
from mind_spark.llm.settings import ModelSettings
from mind_spark.paths import resolve_app_paths
from mind_spark.server import model_settings as model_settings_module
from mind_spark.server import runs as runs_module
from mind_spark.server.api import Service, register_routes
from mind_spark.server.local_data import open_local_data
from mind_spark.server.main import create_application
from mind_spark.storage.conversations import ConversationStore


class MemoryCredentialBackend:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.values.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.values[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self.values.pop((service, username), None)


class ScriptedModel:
    def __init__(self) -> None:
        self.requests: list[list[dict]] = []
        self.started = Event()
        self.release: Event | None = None
        self.reply = "这是测试回答。"

    def count_stream_input(self, messages, tools) -> int:
        return 100

    def stream(self, messages, tools):
        self.requests.append(deepcopy(messages))
        self.started.set()
        if self.release is not None:
            self.release.wait(5)
        yield ModelDelta(
            None,
            None,
            reasoning_content="先理清问题脉络。",
            content=self.reply,
            finish_reason="stop",
        )

    def build_checker_request(self, original_user_content, candidate_answer):
        return {"messages": [{"role": "user", "content": candidate_answer}]}

    def check_empty_evidence(self, original_user_content, candidate_answer):
        return CheckerResult(
            '{"decision":"pass","feedback":""}',
            "check",
            "local",
            None,
            0,
            finish_reason="stop",
        )


def _prepare_fixture(tmp_path: Path) -> Path:
    corpus = tmp_path / "corpus"
    (corpus / "guides/marxism").mkdir(parents=True)
    (corpus / "guides/expression-guide.md").write_text("共同表达指引", encoding="utf-8")
    (corpus / "guides/marxism/overview.md").write_text("马克思主义体系简介", encoding="utf-8")
    with sqlite3.connect(corpus / "index.db") as conn:
        with conn:
            conn.execute("CREATE TABLE index_metadata (key TEXT, value TEXT)")
            conn.execute("INSERT INTO index_metadata VALUES ('corpus_digest', 'fixture-digest')")
    return corpus


def _setup_service(tmp_path: Path, monkeypatch):
    corpus = _prepare_fixture(tmp_path)
    monkeypatch.setenv("MINDSPARK_CORPUS_PACKAGE", str(corpus))
    creds = MemoryCredentialBackend()
    monkeypatch.setattr(model_settings_module, "ApiKeyStore", lambda: ApiKeyStore(creds))
    model = ScriptedModel()
    monkeypatch.setattr(runs_module, "DeepSeekClient", lambda *_args: model)

    base_paths = resolve_app_paths(tmp_path / "profile")
    paths = replace(
        base_paths,
        corpus=corpus,
        originals=corpus / "originals",
        works=corpus / "works",
        index_db=corpus / "index.db",
    )
    return paths, model


def _configure_ready_model(service: Service, *, developer_mode: bool = False) -> None:
    service.models._keys.save(ModelSettings(), "sk-test-secret")
    config = model_settings_module._Configuration(
        settings=ModelSettings(enabled=True),
        models=(model_settings_module._Model("deepseek-flash", "deepseek-flash", True),),
        default_model="deepseek-flash",
        developer_mode=developer_mode,
        key_revision=1,
    )
    with service.models._connection:
        service.models._set_value(model_settings_module._CONFIGURATION_KEY, asdict(config))


async def _wait_idle(client: httpx.AsyncClient, headers: dict[str, str], run_id: str) -> dict:
    for _ in range(250):
        res = await client.get(f"/api/v1/runs/{run_id}", headers=headers)
        assert res.status_code == 200
        body = res.json()
        if body["status"] not in {"queued", "running", "cancelling"}:
            return body
        await asyncio.sleep(0.02)
    raise AssertionError(f"run {run_id} did not finish in time")


def test_bearer_auth_and_cross_owner_404_isolation(tmp_path, monkeypatch):
    paths, _model = _setup_service(tmp_path, monkeypatch)
    headers = {"Authorization": "Bearer secret-token"}

    async def scenario():
        with open_local_data(paths) as data:
            app = create_application(b"secret-token")
            service = Service(paths, data)
            _configure_ready_model(service)
            register_routes(app, service)
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                assert (await client.get("/api/v1/health")).status_code == 401
                assert (
                    await client.get("/api/v1/health", headers={"Authorization": "Bearer wrong"})
                ).status_code == 401
                assert (await client.get("/api/v1/health", headers=headers)).json() == {
                    "status": "ready"
                }

                other_store = ConversationStore(
                    service.paths.user_db,
                    connection=service.data.connection,
                    owner_id="other-owner",
                )
                foreign_conv, foreign_run = other_store.start_new_conversation("marxism", "他人私密会话")
                other_store.fail_run(foreign_run.run_id, "failed", "err", ())

                assert (await client.get("/api/v1/conversations", headers=headers)).json() == []
                assert (
                    await client.get(f"/api/v1/conversations/{foreign_conv.id}", headers=headers)
                ).status_code == 404
                assert (
                    await client.patch(
                        f"/api/v1/conversations/{foreign_conv.id}",
                        json={"title": "篡改"},
                        headers=headers,
                    )
                ).status_code == 404
                assert (
                    await client.delete(f"/api/v1/conversations/{foreign_conv.id}", headers=headers)
                ).status_code == 404
                assert (
                    await client.get(f"/api/v1/runs/{foreign_run.run_id}", headers=headers)
                ).status_code == 404
                assert (
                    await client.post(
                        f"/api/v1/runs/{foreign_run.run_id}/retry",
                        json={"submission_id": "sub-foreign", "model_id": "deepseek-flash"},
                        headers=headers,
                    )
                ).status_code == 404
            await service.close()

    asyncio.run(scenario())


def test_submission_idempotency_conflict_and_sse_events(tmp_path, monkeypatch):
    paths, _model = _setup_service(tmp_path, monkeypatch)
    headers = {"Authorization": "Bearer secret-token"}

    async def scenario():
        with open_local_data(paths) as data:
            app = create_application(b"secret-token")
            service = Service(paths, data)
            _configure_ready_model(service)
            register_routes(app, service)
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                payload = {
                    "submission_id": "sub-1",
                    "text": "你好",
                    "model_id": "deepseek-flash",
                    "subject_id": "marxism",
                }
                first = await client.post("/api/v1/runs", json=payload, headers=headers)
                assert first.status_code == 202
                accepted = first.json()
                finished = await _wait_idle(client, headers, accepted["run_id"])
                assert finished["status"] == "completed"

                duplicate = await client.post("/api/v1/runs", json=payload, headers=headers)
                assert duplicate.status_code == 202
                assert duplicate.json() == accepted

                conflict = await client.post(
                    "/api/v1/runs",
                    json={**payload, "text": "另一个不同的问题"},
                    headers=headers,
                )
                assert conflict.status_code == 409
                assert conflict.json()["code"] == "submission_conflict"

                effort_conflict = await client.post(
                    "/api/v1/runs",
                    json={**payload, "reasoning_effort": "low"},
                    headers=headers,
                )
                assert effort_conflict.status_code == 409
                assert effort_conflict.json()["code"] == "submission_conflict"

                systems_res = await client.get("/api/v1/thought-systems", headers=headers)
                assert systems_res.status_code == 200
                systems = systems_res.json()
                assert len(systems) == 1 and systems[0]["id"] == "marxism"
                assert systems[0]["badge_text"] == "134 篇"
                assert len(systems[0]["authors"]) == 3
                assert len(systems[0]["starters"]) == 3

                sse = await client.get(f"/api/v1/runs/{accepted['run_id']}/events", headers=headers)
                assert sse.status_code == 200
                assert '"type":"snapshot"' in sse.text
                assert '"status":"completed"' in sse.text
            await service.close()

    asyncio.run(scenario())


def test_busy_guard_and_cancellation(tmp_path, monkeypatch):
    paths, model = _setup_service(tmp_path, monkeypatch)
    headers = {"Authorization": "Bearer secret-token"}

    async def scenario():
        with open_local_data(paths) as data:
            app = create_application(b"secret-token")
            service = Service(paths, data)
            _configure_ready_model(service)
            register_routes(app, service)
            model.release = Event()
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                res = await client.post(
                    "/api/v1/runs",
                    json={
                        "submission_id": "sub-busy",
                        "text": "阻塞中的问题",
                        "model_id": "deepseek-flash",
                        "subject_id": "marxism",
                    },
                    headers=headers,
                )
                assert res.status_code == 202
                run_info = res.json()
                for _ in range(100):
                    if model.started.is_set():
                        break
                    await asyncio.sleep(0.02)
                assert model.started.is_set()

                try:
                    assert (
                        await client.post(
                            "/api/v1/runs",
                            json={
                                "submission_id": "sub-second",
                                "text": "并发问题",
                                "model_id": "deepseek-flash",
                                "subject_id": "marxism",
                            },
                            headers=headers,
                        )
                    ).status_code == 409
                    assert (
                        await client.patch(
                            f"/api/v1/conversations/{run_info['conversation_id']}",
                            json={"title": "改名"},
                            headers=headers,
                        )
                    ).status_code == 409
                    assert (
                        await client.delete(
                            f"/api/v1/conversations/{run_info['conversation_id']}",
                            headers=headers,
                        )
                    ).status_code == 409
                    cancel_res = await client.post(
                        f"/api/v1/runs/{run_info['run_id']}/cancel", headers=headers
                    )
                    assert cancel_res.status_code == 200
                finally:
                    model.release.set()

                final_state = await _wait_idle(client, headers, run_info["run_id"])
                assert final_state["status"] in {"cancelled", "completed"}
                assert service.active is None
            await service.close()

    asyncio.run(scenario())


def test_earlier_turn_retry_slices_context_and_invalidates_covered_summary(tmp_path, monkeypatch):
    paths, model = _setup_service(tmp_path, monkeypatch)
    headers = {"Authorization": "Bearer secret-token"}

    async def scenario():
        with open_local_data(paths) as data:
            app = create_application(b"secret-token")
            service = Service(paths, data)
            _configure_ready_model(service)
            register_routes(app, service)
            conv = service.store.create_conversation("多轮重试")
            r1 = service.store.start_run(conv.id, "第一轮问题")
            service.store.fail_run(r1.run_id, "failed", "网络超时", ())
            r2 = service.store.start_run(conv.id, "第二轮问题")
            service.store.complete_run(
                r2.run_id,
                [{"role": "assistant", "content": "第二轮回答"}],
                FinalResponse("第二轮回答", ()),
                (TraceEvent(0, "context_compressed", 1, {"through_sequence": 2}),),
                summary_update=ConversationSummary("覆盖前两轮的摘要", 2),
            )
            assert service.store.load_summary(conv.id) is not None

            model.reply = "补全的第一轮回答"
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                retry_res = await client.post(
                    f"/api/v1/runs/{r1.run_id}/retry",
                    json={"submission_id": "retry-r1", "model_id": "deepseek-flash"},
                    headers=headers,
                )
                assert retry_res.status_code == 202
                new_run_id = retry_res.json()["run_id"]
                finished = await _wait_idle(client, headers, new_run_id)
                assert finished["status"] == "completed"

                sent_messages = model.requests[-1]
                assert not any("第二轮问题" in str(m.get("content")) for m in sent_messages)
                assert not any("覆盖前两轮的摘要" in str(m.get("content")) for m in sent_messages)
                assert sent_messages[-1] == {"role": "user", "content": "第一轮问题"}
                assert service.store.load_summary(conv.id) is None
            await service.close()

    asyncio.run(scenario())


def test_trace_endpoint_enforces_developer_mode(tmp_path, monkeypatch):
    paths, _model = _setup_service(tmp_path, monkeypatch)
    headers = {"Authorization": "Bearer secret-token"}

    async def scenario():
        with open_local_data(paths) as data:
            app = create_application(b"secret-token")
            service = Service(paths, data)
            _configure_ready_model(service, developer_mode=False)
            register_routes(app, service)
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                res = await client.post(
                    "/api/v1/runs",
                    json={
                        "submission_id": "sub-trace",
                        "text": "测试诊断",
                        "model_id": "deepseek-flash",
                        "subject_id": "marxism",
                    },
                    headers=headers,
                )
                run_id = res.json()["run_id"]
                await _wait_idle(client, headers, run_id)

                denied = await client.get(f"/api/v1/runs/{run_id}/trace", headers=headers)
                assert denied.status_code == 403
                assert denied.json()["code"] == "developer_mode_disabled"

                _configure_ready_model(service, developer_mode=True)
                allowed = await client.get(f"/api/v1/runs/{run_id}/trace", headers=headers)
                assert allowed.status_code == 200
                events = allowed.json()
                assert len(events) >= 2
                assert "sk-test-secret" not in str(events)
            await service.close()

    asyncio.run(scenario())
