"""Run the desktop application's backend on a private loopback port."""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
from secrets import compare_digest
import socket
import sys
from threading import Event, Thread

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
import uvicorn

from mind_spark.corpus.deployment import bundled_corpus_directory
from mind_spark.logging_setup import configure_application_logging
from mind_spark.paths import resolve_app_paths
from mind_spark.retrieval.search import RetrievalError, read_corpus_digest
from mind_spark.server.api import Service, register_routes
from mind_spark.server.local_data import LocalDataBusyError, open_local_data
from mind_spark.storage.database import DatabaseMigrationError
from mind_spark.windows_process import hold_installer_marker


def create_application(token: bytes) -> FastAPI:
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

    @app.middleware("http")
    async def authenticate(request: Request, call_next):
        scheme, _, supplied = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not compare_digest(token, supplied.encode("latin-1")):
            return JSONResponse(
                {"code": "unauthorized", "message": "本地服务认证失败。"},
                status_code=401,
            )
        return await call_next(request)

    @app.get("/api/v1/health")
    async def health() -> dict[str, str]:
        return {"status": "ready"}

    return app


class _BackendServer(uvicorn.Server):
    service: Service | None = None

    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        await super().startup(sockets=sockets)
        if self.started and not self.should_exit and sockets:
            if self.service is not None:
                self.service.discovery = asyncio.create_task(self.service.models.refresh_on_startup())
            print(json.dumps({"port": sockets[0].getsockname()[1]}), flush=True)

    async def shutdown(self, sockets: list[socket.socket] | None = None) -> None:
        if self.service is not None:
            await self.service.close()
        await super().shutdown(sockets=sockets)


def _watch_parent(server: _BackendServer, stopped: Event) -> None:
    try:
        while os.read(sys.stdin.fileno(), 1):
            pass
    except OSError:
        pass
    server.should_exit = True
    if not stopped.wait(5):
        os._exit(1)


def main() -> int:
    hold_installer_marker("Backend")
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, help=argparse.SUPPRESS)
    options = parser.parse_args()
    token = sys.stdin.buffer.readline(256).rstrip(b"\r\n")
    if not token or any(character < 33 or character > 126 for character in token):
        return 1

    app = create_application(token)
    server = _BackendServer(uvicorn.Config(
        app,
        loop="asyncio",
        http="h11",
        ws="none",
        lifespan="off",
        access_log=False,
        log_config=None,
        timeout_graceful_shutdown=3,
    ))
    stopped = Event()
    Thread(target=_watch_parent, args=(server, stopped), daemon=True).start()
    try:
        corpus = bundled_corpus_directory()
        try:
            read_corpus_digest(corpus / "index.db")
        except RetrievalError:
            print(json.dumps({"error": "corpus_unavailable"}), flush=True)
            return 1
        if server.should_exit:
            return 0
        paths = replace(
            resolve_app_paths(options.data_dir), corpus=corpus, index_db=corpus / "index.db",
            originals=corpus / "originals", works=corpus / "works",
        )
        logger = configure_application_logging(paths, filename="backend.log")
        try:
            with open_local_data(paths, directories_ready=True) as data:
                if server.should_exit:
                    return 0
                server.service = Service(paths, data)
                register_routes(app, server.service)
                with socket.socket() as listener:
                    listener.bind(("127.0.0.1", 0))
                    server.run(sockets=[listener])
        except LocalDataBusyError:
            logger.warning("user data is in use")
            print(json.dumps({"error": "data_in_use"}), flush=True)
            return 1
        except (DatabaseMigrationError, OSError):
            logger.exception("backend startup failed")
            print(json.dumps({"error": "data_unavailable"}), flush=True)
            return 1
        return 0 if server.started or server.should_exit else 1
    finally:
        stopped.set()


if __name__ == "__main__":
    raise SystemExit(main())
