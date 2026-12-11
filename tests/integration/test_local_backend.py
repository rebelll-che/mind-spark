from __future__ import annotations

from contextlib import closing
from http.client import HTTPConnection
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

import pytest
from PySide6.QtCore import QUrl

from mind_spark.ui.api_client import ApiClient
from mind_spark.ui.local_backend import LocalBackend, backend_command, process_creation_flags


_ROOT = Path(__file__).resolve().parents[2]


def _command() -> list[str]:
    packaged = os.environ.get("MINDSPARK_TEST_BACKEND_EXE")
    command = [packaged] if packaged else backend_command()
    return [*command, "--data-dir", os.environ["MINDSPARK_TEST_DATA_DIR"]]


@pytest.fixture(autouse=True)
def use_test_backend_environment(monkeypatch, tmp_path):
    pythonpath = os.pathsep.join(filter(None, (str(_ROOT / "src"), os.environ.get("PYTHONPATH"))))
    monkeypatch.setenv("PYTHONPATH", pythonpath)
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    monkeypatch.setenv("MINDSPARK_TEST_DATA_DIR", str(tmp_path / "profile"))
    with closing(sqlite3.connect(tmp_path / "index.db")) as connection:
        with connection:
            connection.execute("CREATE TABLE index_metadata (key TEXT, value TEXT)")
            connection.execute("INSERT INTO index_metadata VALUES ('corpus_digest', 'test-corpus')")
    monkeypatch.setenv("MINDSPARK_CORPUS_PACKAGE", str(tmp_path))


def test_lifecycle_authenticates_readiness_and_closes_backend(qtbot) -> None:
    backend = LocalBackend(_command())
    try:
        with qtbot.waitSignal(backend.ready, timeout=35000) as started:
            assert backend.start()
            assert not backend.start()
        endpoint, token = started.args
        assert QUrl(endpoint).host() == "127.0.0.1"
        assert QUrl(endpoint).port() > 0

        unauthorized = ApiClient(endpoint, "different-token")
        with qtbot.waitSignal(unauthorized.health_finished, timeout=3000) as denied:
            unauthorized.check_health()
        assert denied.args == [False]

        client = ApiClient(endpoint, token)
        with qtbot.waitSignal(client.health_finished, timeout=3000) as accepted:
            client.check_health()
        assert accepted.args == [True]
    finally:
        backend.stop()
        assert backend.wait_closed(10)

    connection = HTTPConnection("127.0.0.1", QUrl(endpoint).port(), timeout=0.5)
    try:
        with pytest.raises(OSError):
            connection.connect()
    finally:
        connection.close()


def test_lifecycle_startup_timeout_reaps_child_before_next_attempt(qtbot) -> None:
    backend = LocalBackend(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        startup_timeout=0.2,
        shutdown_timeout=0.2,
    )
    try:
        for _ in range(2):
            with qtbot.waitSignal(backend.failed, timeout=5000):
                assert backend.start()
            assert backend.wait_closed(2)
    finally:
        backend.stop()
        assert backend.wait_closed(5)


def test_lifecycle_explains_when_source_corpus_cannot_open(qtbot, monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("MINDSPARK_CORPUS_PACKAGE", str(tmp_path / "unavailable"))
    backend = LocalBackend(backend_command())
    try:
        with qtbot.waitSignal(backend.failed, timeout=5000) as failed:
            assert backend.start()
        assert "内置资料" in failed.args[0]
    finally:
        backend.stop()
        assert backend.wait_closed(5)


def test_lifecycle_reports_failed_cleanup_and_blocks_duplicate_backend(qtbot, monkeypatch) -> None:
    class SurvivingChild:
        stdin = BytesIO()
        stdout = BytesIO(b'{"port": 34567}\n')
        exit_code = None

        def poll(self):
            return self.exit_code

        def wait(self, timeout):
            raise subprocess.TimeoutExpired("backend", timeout)

        def kill(self):
            raise PermissionError("simulated termination failure")

    child = SurvivingChild()
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: child)
    backend = LocalBackend(["backend"], shutdown_timeout=0.1)
    with qtbot.waitSignal(backend.ready, timeout=2000):
        assert backend.start()
    with qtbot.waitSignal(backend.failed, timeout=2000) as failure:
        backend.stop()
    assert "未退出" in failure.args[0]
    assert not backend.wait_closed(2)
    assert not backend.start()
    child.exit_code = 0
    assert backend.wait_closed(2)


def test_lifecycle_forced_parent_exit_releases_backend_port(tmp_path) -> None:
    marker = tmp_path / "backend-port"
    token = "parent-exit-test-token"
    parent_script = '''
import json, os, pathlib, subprocess, sys, time
from mind_spark.ui.local_backend import process_creation_flags
marker, token, *command = sys.argv[1:]
child = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         creationflags=process_creation_flags())
child.stdin.write(token.encode("ascii") + b"\\n")
child.stdin.flush()
port = json.loads(child.stdout.readline())["port"]
target = pathlib.Path(marker)
pending = target.with_suffix(".tmp")
pending.write_text(json.dumps({"port": port, "pid": child.pid}), encoding="utf-8")
pending.replace(target)
time.sleep(60)
'''
    parent = subprocess.Popen(
        [sys.executable, "-c", parent_script, str(marker), token, *_command()],
        creationflags=process_creation_flags(),
    )
    try:
        end = time.monotonic() + 30
        while not marker.is_file() and time.monotonic() < end and parent.poll() is None:
            time.sleep(0.05)
        assert marker.is_file()
        backend_info = json.loads(marker.read_text(encoding="utf-8"))
        port = backend_info["port"]
        connection = HTTPConnection("127.0.0.1", port, timeout=2)
        try:
            connection.request("GET", "/api/v1/health", headers={"Authorization": f"Bearer {token}"})
            assert json.loads(connection.getresponse().read()) == {"status": "ready"}
        finally:
            connection.close()
    finally:
        if parent.poll() is None:
            parent.kill()
        parent.wait(timeout=5)

    end = time.monotonic() + 8
    while time.monotonic() < end:
        connection = HTTPConnection("127.0.0.1", port, timeout=0.5)
        try:
            connection.connect()
        except OSError:
            break
        finally:
            connection.close()
        time.sleep(0.05)
    else:
        raise AssertionError("backend still listening after its parent exited")

    if sys.platform == "win32":
        _assert_windows_process_exited(backend_info["pid"])


def _assert_windows_process_exited(pid: int) -> None:
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32.dll", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        assert ctypes.get_last_error() == 87  # PID no longer exists.
        return
    try:
        assert kernel.WaitForSingleObject(handle, 5000) == 0
    finally:
        kernel.CloseHandle(handle)
