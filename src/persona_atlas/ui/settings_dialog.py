"""Small settings dialog for the approved DeepSeek connection."""

from __future__ import annotations

from collections.abc import Callable
from threading import Event

from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from persona_atlas.llm.client import DeepSeekClient
from persona_atlas.llm.configuration import (
    ModelConnectionManager,
    StaleConnectionTestError,
)
from persona_atlas.llm.settings import ModelSettings, SettingsError
from persona_atlas.storage.conversations import ConversationStore


class _ConnectionTestWorker(QObject):
    succeeded = Signal()
    failed = Signal(str)
    finished = Signal()

    def __init__(
        self,
        settings: ModelSettings,
        api_key: str,
        client_factory: Callable[[ModelSettings, str], DeepSeekClient],
    ) -> None:
        super().__init__()
        self._settings = settings
        self._api_key = api_key
        self._client_factory = client_factory
        self._cancelled = Event()
        self._client: DeepSeekClient | None = None

    @Slot()
    def run(self) -> None:
        try:
            client = self._client_factory(self._settings, self._api_key)
            self._client = client
            if self._cancelled.is_set():
                client.cancel()
                return
            if not client.test_connection():
                raise RuntimeError("empty response")
        except Exception:
            if not self._cancelled.is_set():
                self.failed.emit("连接测试失败，请检查地址、模型和 API Key。")
        else:
            if not self._cancelled.is_set():
                self.succeeded.emit()
        finally:
            self._client = None
            self.finished.emit()

    def cancel(self) -> None:
        self._cancelled.set()
        client = self._client
        if client is not None:
            client.cancel()


class SettingsDialog(QDialog):
    """Edit the few model settings supported by the first version."""

    def __init__(
        self,
        store: ConversationStore,
        manager: ModelConnectionManager,
        parent: QWidget | None = None,
        *,
        client_factory: Callable[[ModelSettings, str], DeepSeekClient] = DeepSeekClient,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("模型设置")
        self.setMinimumWidth(520)
        self._store = store
        self._manager = manager
        self._client_factory = client_factory
        self._thread: QThread | None = None
        self._worker: _ConnectionTestWorker | None = None
        self._testing_settings: ModelSettings | None = None
        self._testing_key_revision: int | None = None
        self._loaded = store.load_model_settings()

        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.provider_label = QLabel("DeepSeek", self)
        form.addRow("供应商", self.provider_label)
        self.base_url_edit = QLineEdit(self._loaded.settings.base_url, self)
        form.addRow("API 地址", self.base_url_edit)
        self.model_label = QLabel("deepseek-flash", self)
        form.addRow("模型", self.model_label)
        self.api_key_edit = QLineEdit(self)
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("API Key", self.api_key_edit)
        self.key_status = QLabel(self)
        form.addRow("Key 状态", self.key_status)
        self.reasoning_combo = QComboBox(self)
        self.reasoning_combo.addItems(["none", "low", "high", "max"])
        self.reasoning_combo.setCurrentText(self._loaded.settings.reasoning_effort)
        form.addRow("推理强度", self.reasoning_combo)
        self.enabled_checkbox = QCheckBox("启用在线模型连接", self)
        self.enabled_checkbox.setChecked(self._loaded.settings.enabled)
        form.addRow("", self.enabled_checkbox)
        layout.addLayout(form)

        notice = QLabel(
            "启用后，当前会话内容和回答所需的材料摘录会发送到在线模型；"
            "完整材料库和其他会话不会发送。",
            self,
        )
        notice.setWordWrap(True)
        notice.setObjectName("subtleLabel")
        layout.addWidget(notice)
        self.feedback_label = QLabel("", self)
        self.feedback_label.setWordWrap(True)
        layout.addWidget(self.feedback_label)

        buttons = QHBoxLayout()
        self.delete_key_button = QPushButton("删除 Key", self)
        self.delete_key_button.clicked.connect(self._delete_key)
        buttons.addWidget(self.delete_key_button)
        buttons.addStretch(1)
        self.test_button = QPushButton("测试连接", self)
        self.test_button.clicked.connect(self._test_connection)
        buttons.addWidget(self.test_button)
        self.save_button = QPushButton("保存", self)
        self.save_button.clicked.connect(self._save)
        buttons.addWidget(self.save_button)
        layout.addLayout(buttons)
        self._refresh_key_status()

    def _settings_from_form(self) -> ModelSettings:
        return ModelSettings(
            base_url=self.base_url_edit.text(),
            reasoning_effort=self.reasoning_combo.currentText(),
            enabled=self.enabled_checkbox.isChecked(),
        )

    def _refresh_key_status(self) -> None:
        try:
            saved = self._manager.load_api_key() is not None
        except Exception:
            self.key_status.setText("凭据管理器不可用")
            self.api_key_edit.setPlaceholderText("无法读取已保存的 API Key")
            return
        self.key_status.setText("已保存" if saved else "未保存")
        self.api_key_edit.setPlaceholderText(
            "已保存的 Key 不会回显；留空表示保持不变"
            if saved
            else "输入 API Key"
        )

    def _set_form_enabled(self, enabled: bool) -> None:
        for widget in (
            self.base_url_edit,
            self.api_key_edit,
            self.reasoning_combo,
            self.enabled_checkbox,
            self.save_button,
            self.delete_key_button,
        ):
            widget.setEnabled(enabled)

    @Slot()
    def _save(self) -> bool:
        try:
            settings = self._settings_from_form()
            api_key = self.api_key_edit.text().strip()
            if api_key:
                self._manager.save_key(settings, api_key)
                self.api_key_edit.clear()
            else:
                self._manager.save_settings(settings)
            self._loaded = self._store.load_model_settings()
        except SettingsError as error:
            message = str(error).replace("base URL must use HTTPS", "API 地址必须使用 HTTPS")
            self.feedback_label.setText(message)
            return False
        except Exception:
            self.feedback_label.setText("设置保存失败，请检查 Windows 凭据管理器。")
            return False
        self._refresh_key_status()
        if self.key_status.text() == "已保存":
            self.feedback_label.setText(
                "设置已保存。API Key 已安全保存，不会在输入框中回显。"
            )
        else:
            self.feedback_label.setText("设置已保存，尚未保存 API Key。")
        return True

    @Slot()
    def _delete_key(self) -> None:
        try:
            self._manager.delete_key(self._loaded.settings)
        except Exception:
            self.feedback_label.setText("删除 Key 失败，请检查 Windows 凭据管理器。")
            return
        self._loaded = self._store.load_model_settings()
        self.feedback_label.setText("API Key 已删除。")
        self._refresh_key_status()

    @Slot()
    def _test_connection(self) -> None:
        if self._thread is not None:
            return
        if not self._save():
            return
        configuration = self._store.load_model_settings()
        settings = configuration.settings
        try:
            api_key = self._manager.load_api_key()
        except Exception:
            api_key = None
        if not api_key:
            self.feedback_label.setText("请先保存 API Key。")
            return
        self.test_button.setEnabled(False)
        self._set_form_enabled(False)
        self.feedback_label.setText("正在测试连接……")
        thread = QThread(self)
        worker = _ConnectionTestWorker(settings, api_key, self._client_factory)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.succeeded.connect(self._connection_succeeded)
        worker.failed.connect(self.feedback_label.setText)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(self._test_finished)
        self._thread = thread
        self._worker = worker
        self._testing_settings = settings
        self._testing_key_revision = configuration.key_revision
        thread.start()

    @Slot()
    def _connection_succeeded(self) -> None:
        settings = self._testing_settings
        if settings is None:
            return
        try:
            self._manager.mark_tested(
                settings,
                expected_key_revision=self._testing_key_revision,
            )
        except StaleConnectionTestError:
            self.feedback_label.setText("连接测试期间设置发生了变化，请重新测试。")
        except Exception:
            self.feedback_label.setText("连接成功，但保存测试结果失败。")
        else:
            self.feedback_label.setText("连接成功；设置已保存，可以关闭此窗口。")

    def _test_finished(self) -> None:
        thread = self._thread
        self._thread = None
        self._worker = None
        self._testing_settings = None
        self._testing_key_revision = None
        self.test_button.setEnabled(True)
        self._set_form_enabled(True)
        if thread is not None:
            thread.deleteLater()

    def shutdown(self, wait_ms: int = 5000) -> bool:
        thread = self._thread
        if thread is None or not thread.isRunning():
            return True
        if self._worker is not None:
            self._worker.cancel()
        thread.quit()
        return thread.wait(wait_ms)

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self.shutdown():
            self.feedback_label.setText("连接测试仍在停止，请稍后再关闭。")
            event.ignore()
            return
        super().closeEvent(event)
