"""Start and reap the private backend without blocking the Qt event loop."""

from __future__ import annotations

from collections.abc import Sequence
import json
import os
from pathlib import Path
from queue import Empty, Queue
from secrets import token_urlsafe
import subprocess
import sys
from threading import Event, Lock, Thread
from time import monotonic
from typing import BinaryIO

from PySide6.QtCore import QObject, Signal


def backend_command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [str(Path(sys.executable).with_name("MindSparkBackend.exe"))]
    return [sys.executable, "-m", "mind_spark.server.main"]


def process_creation_flags() -> int:
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def _read_startup_message(stream: BinaryIO, result: Queue[int | str | None]) -> None:
    try:
        message = json.loads(stream.readline(1024))
        port = message.get("port") if isinstance(message, dict) else None
        errors = {
            "corpus_unavailable": "无法读取内置资料，请尝试重新安装应用。",
            "data_in_use": "Mind Spark 已在运行，请关闭其他窗口后重试。",
            "data_unavailable": "无法打开历史对话数据，请重启应用后重试。",
        }
        error = message.get("error") if isinstance(message, dict) else None
        if isinstance(error, str) and error in errors:
            result.put(errors[error])
            return
    except (ValueError, OSError):
        port = None
    result.put(port if type(port) is int and 0 < port <= 65535 else None)


class LocalBackend(QObject):
    ready = Signal(str, str)
    failed = Signal(str)
    stopped = Signal()

    def __init__(
        self,
        command: Sequence[str] | None = None,
        *,
        startup_timeout: float = 30,
        shutdown_timeout: float = 5,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._command = tuple(command) if command is not None else tuple(backend_command())
        self._startup_timeout = startup_timeout
        self._shutdown_timeout = shutdown_timeout
        self._lock = Lock()
        self._busy = False
        self._stop = Event()
        self._thread: Thread | None = None
        self._unreaped: subprocess.Popen[bytes] | None = None

    def start(self) -> bool:
        with self._lock:
            if self._busy or not self._previous_process_exited():
                return False
            self._busy = True
            self._stop.clear()
            self._thread = Thread(target=self._run, daemon=True)
            self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()

    def wait_closed(self, timeout: float) -> bool:
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
            if thread.is_alive():
                return False
        with self._lock:
            return self._previous_process_exited()

    def _previous_process_exited(self) -> bool:
        if self._unreaped is None:
            return True
        if self._unreaped.poll() is None:
            return False
        if self._unreaped.stdout is not None:
            self._unreaped.stdout.close()
        self._unreaped = None
        return True

    def _run(self) -> None:
        token = token_urlsafe(32)
        process: subprocess.Popen[bytes] | None = None
        failure = ""
        try:
            process = subprocess.Popen(
                self._command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=process_creation_flags(),
            )
            assert process.stdin is not None and process.stdout is not None
            process.stdin.write(token.encode("ascii") + b"\n")
            process.stdin.flush()
            handshake: Queue[int | str | None] = Queue()
            Thread(target=_read_startup_message, args=(process.stdout, handshake), daemon=True).start()
            deadline = monotonic() + self._startup_timeout
            while not self._stop.is_set():
                remaining = deadline - monotonic()
                if remaining <= 0:
                    failure = "本地服务启动超时，请重试。"
                    break
                try:
                    port = handshake.get(timeout=min(remaining, 0.05))
                except Empty:
                    continue
                if port is None:
                    failure = "本地服务未能启动，请尝试重新安装应用。"
                    break
                if isinstance(port, str):
                    failure = port
                    break
                if not self._stop.is_set():
                    self.ready.emit(f"http://127.0.0.1:{port}", token)
                while not self._stop.wait(0.05):
                    if process.poll() is not None:
                        failure = "本地服务已退出，可重试连接。"
                        break
                break
        except OSError:
            failure = "无法启动本地服务，请尝试重新安装应用。"
        finally:
            unreaped = None
            try:
                if process is not None:
                    self._reap(process)
            except (OSError, subprocess.TimeoutExpired):
                unreaped = process
                failure = "本地服务尚未退出，暂时无法重新启动。"
            interrupted = self._stop.is_set()
            with self._lock:
                self._unreaped = unreaped
                self._busy = False
            if failure and (not interrupted or unreaped is not None):
                self.failed.emit(failure)
            else:
                self.stopped.emit()

    def _reap(self, process: subprocess.Popen[bytes]) -> None:
        if process.stdin is not None:
            try:
                process.stdin.close()
            except OSError:
                pass
        try:
            process.wait(timeout=self._shutdown_timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=self._shutdown_timeout)
        finally:
            if process.poll() is not None and process.stdout is not None:
                process.stdout.close()
