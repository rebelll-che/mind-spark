"""Asynchronous Qt access to the backend's HTTP API."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QByteArray, QObject, QUrl, Signal, Slot
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkProxy, QNetworkReply, QNetworkRequest


class ApiClient(QObject):
    health_finished = Signal(bool)
    connection_error = "暂时连接不到本地服务。"

    def __init__(self, base_url: str, token: str, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._base_url = base_url.rstrip("/")
        self._authorization = b"Bearer " + token.encode("ascii")
        self._network = QNetworkAccessManager(self)
        self._network.finished.connect(self._finish_reply)
        self._requests: dict[QNetworkReply, tuple[Callable, Callable]] = {}
        self._streams: dict[QNetworkReply, tuple[bytearray, Callable, Callable]] = {}
        if QUrl(base_url).host() in {"127.0.0.1", "::1", "localhost"}:
            self._network.setProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))

    def _request(self, path: str, timeout_ms: int) -> QNetworkRequest:
        request = QNetworkRequest(QUrl(f"{self._base_url}/api/v1{path}"))
        request.setRawHeader(b"Authorization", self._authorization)
        request.setAttribute(
            QNetworkRequest.Attribute.RedirectPolicyAttribute,
            QNetworkRequest.RedirectPolicy.ManualRedirectPolicy,
        )
        request.setTransferTimeout(timeout_ms)
        return request

    def check_health(self) -> None:
        self.request(
            "GET", "/health", timeout_ms=3000,
            on_success=lambda data: self.health_finished.emit(data == {"status": "ready"}),
            on_error=lambda _error: self.health_finished.emit(False),
        )

    def request(
        self, method: str, path: str, body: dict | None = None, *,
        on_success: Callable[[Any], None], on_error: Callable[[str], None],
        timeout_ms: int = 30_000,
    ) -> None:
        request = self._request(path, timeout_ms)
        payload = QByteArray()
        if body is not None:
            request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
            payload = QByteArray(json.dumps(body, ensure_ascii=False).encode("utf-8"))
        reply = self._network.sendCustomRequest(request, method.encode("ascii"), payload)
        self._requests[reply] = on_success, on_error

    def subscribe(
        self, path: str, on_event: Callable[[dict], None], on_disconnect: Callable[[], None],
    ) -> QNetworkReply:
        request = self._request(path, 25_000)
        request.setRawHeader(b"Accept", b"text/event-stream")
        reply = self._network.get(request)
        self._streams[reply] = bytearray(), on_event, on_disconnect
        reply.readyRead.connect(self._stream_data)
        return reply

    def unsubscribe(self, reply: QNetworkReply) -> None:
        if self._streams.pop(reply, None) is not None:
            reply.abort()

    def disconnect_all(self) -> None:
        for reply in tuple(self._streams):
            self.unsubscribe(reply)
        for reply in tuple(self._requests):
            self._requests.pop(reply, None)
            reply.abort()

    @Slot()
    def _stream_data(self) -> None:
        self._read_events(self.sender())

    def _read_events(self, reply: QNetworkReply) -> None:
        callbacks = self._streams.get(reply)
        if callbacks is None:
            return
        buffer, on_event, _ = callbacks
        buffer.extend(bytes(reply.readAll()))
        while (boundary := buffer.find(b"\n\n")) >= 0:
            frame = bytes(buffer[:boundary])
            del buffer[:boundary + 2]
            payload = b"\n".join(line[5:].lstrip() for line in frame.splitlines() if line.startswith(b"data:"))
            if not payload:
                continue
            try:
                event = json.loads(payload)
            except ValueError:
                continue
            if isinstance(event, dict):
                on_event(event)

    @Slot(QNetworkReply)
    def _finish_reply(self, reply: QNetworkReply) -> None:
        if reply in self._streams:
            self._read_events(reply)
            stream = self._streams.pop(reply, None)
            reply.deleteLater()
            if stream is not None:
                stream[2]()
            return
        callbacks = self._requests.pop(reply, None)
        if callbacks is None:
            reply.deleteLater()
            return
        on_success, on_error = callbacks
        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        try:
            data = json.loads(bytes(reply.readAll()))
        except ValueError:
            data = None
        finally:
            reply.deleteLater()
        if isinstance(status, int) and 200 <= status < 300 and data is not None:
            on_success(data)
        else:
            message = data.get("message") if isinstance(data, dict) else None
            # An incomplete response, including one whose 202 headers arrived,
            # leaves a submission's outcome unknown. The caller may replay its ID.
            on_error(message if isinstance(message, str) and message else self.connection_error)
