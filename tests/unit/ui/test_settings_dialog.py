from pathlib import Path
from dataclasses import replace
from threading import Event

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QFrame, QLabel

from persona_atlas.llm.configuration import ModelConnectionManager
from persona_atlas.llm.credentials import ApiKeyStore
from persona_atlas.paths import resolve_app_paths
from persona_atlas.storage.conversations import ConversationStore
from persona_atlas.storage.database import initialize_user_database
from persona_atlas.ui.settings_dialog import SettingsDialog


class FakeBackend:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.values.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.values[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self.values.pop((service, username), None)


def make_dialog(tmp_path: Path, qtbot):
    paths = resolve_app_paths(tmp_path)
    initialize_user_database(paths)
    store = ConversationStore(paths.user_db)
    manager = ModelConnectionManager(store, ApiKeyStore(FakeBackend()))
    dialog = SettingsDialog(store, manager)
    qtbot.addWidget(dialog)
    return dialog, store, manager


def test_settings_dialog_saves_only_approved_connection_fields(tmp_path: Path, qtbot) -> None:
    dialog, store, manager = make_dialog(tmp_path, qtbot)
    dialog.api_key_edit.setText("secret-key")
    dialog.reasoning_combo.setCurrentIndex(dialog.reasoning_combo.findData("low"))
    dialog.max_iterations_spin.setValue(12)
    dialog.enabled_checkbox.setChecked(True)

    dialog.save_button.click()

    saved = store.load_model_settings().settings
    assert saved.api_format == "openai"
    assert saved.base_url == "https://api.deepseek.com"
    assert saved.model == "deepseek-flash"
    assert saved.reasoning_effort == "low"
    assert saved.max_agent_iterations == 12
    assert saved.enabled
    assert manager.load_api_key() == "secret-key"
    assert "已保存" in dialog.key_status.text()
    assert dialog.api_key_edit.text() == ""
    assert "重新测试" not in dialog.feedback_label.text()
    assert not hasattr(dialog, "temperature_edit")
    dialog.close()


def test_settings_dialog_preserves_file_only_runtime_options(tmp_path, qtbot):
    dialog, store, manager = make_dialog(tmp_path, qtbot)
    customized = replace(store.load_model_settings().settings, max_auto_retries=2,
                         max_output_tokens=1234, run_timeout_seconds=321)
    manager.save_settings(customized)
    dialog.reasoning_combo.setCurrentIndex(dialog.reasoning_combo.findData("low"))
    assert dialog._save()
    assert store.load_model_settings().settings == replace(customized, reasoning_effort="low")
    dialog.close()


def test_delete_key_does_not_overwrite_runtime_file_edits(tmp_path, qtbot):
    dialog, store, manager = make_dialog(tmp_path, qtbot)
    changed = replace(store.load_model_settings().settings, max_auto_retries=1, max_output_tokens=2048)
    manager.save_key(changed, "fake-key")
    dialog._delete_key()
    assert store.load_model_settings().settings == changed
    assert manager.load_api_key() is None
    dialog.close()


def test_settings_dialog_uses_the_approved_visual_structure(tmp_path: Path, qtbot) -> None:
    dialog, _store, _manager = make_dialog(tmp_path, qtbot)

    assert dialog.objectName() == "settingsDialog"
    assert dialog.findChild(QLabel, "dialogTitle").text() == "模型设置"
    assert dialog.findChild(QFrame, "settingsCard") is not None
    assert dialog.findChild(QCheckBox, "enabledCheckbox") is dialog.enabled_checkbox
    assert dialog.save_button.objectName() == "primaryButton"
    assert dialog.test_button.objectName() == "secondaryButton"
    assert dialog.delete_key_button.objectName() == "dangerButton"

    dialog.close()


def test_invalid_non_https_address_is_shown_as_plain_error(tmp_path: Path, qtbot) -> None:
    dialog, store, _manager = make_dialog(tmp_path, qtbot)
    dialog.base_url_edit.setText("http://example.com")

    dialog.save_button.click()

    assert "HTTPS" in dialog.feedback_label.text()
    assert store.load_model_settings().settings.base_url == "https://api.deepseek.com"
    dialog.close()


class SuccessfulClient:
    def test_connection(self) -> bool:
        return True


def test_format_and_reasoning_use_dropdown_values(tmp_path, qtbot):
    dialog, store, _manager = make_dialog(tmp_path, qtbot)
    assert dialog.api_format_combo.currentData() == "openai"
    disabled = dialog.api_format_combo.findData("anthropic")
    assert disabled >= 0
    assert not dialog.api_format_combo.model().item(disabled).isEnabled()
    assert not dialog.api_format_combo.isEditable()
    assert not dialog.reasoning_combo.isEditable()
    for label, value in [("关闭思考", "none"), ("低", "low"), ("高", "high"), ("最高", "max")]:
        dialog.reasoning_combo.setCurrentText(label)
        assert dialog._save()
        assert store.load_model_settings().settings.reasoning_effort == value
    dialog.close()


@pytest.mark.parametrize("key", [Qt.Key.Key_Return, Qt.Key.Key_Enter])
@pytest.mark.parametrize("field", ["base_url_edit", "api_key_edit"])
def test_enter_in_input_saves_and_never_deletes_or_tests(tmp_path, qtbot, key, field):
    dialog, store, manager = make_dialog(tmp_path, qtbot)
    original = store.load_model_settings().settings
    manager.save_key(original, "fake-original")
    actions = []
    dialog.delete_key_button.clicked.connect(lambda: actions.append("delete"))
    dialog.test_button.clicked.connect(lambda: actions.append("test"))
    dialog.save_button.clicked.connect(lambda: actions.append("save"))
    dialog.show()
    dialog.base_url_edit.setText("https://other.example/v1")
    if field == "api_key_edit":
        dialog.api_key_edit.setText("fake-other")
    widget = getattr(dialog, field)
    widget.setFocus()
    qtbot.keyClick(widget, key)
    assert store.load_model_settings().settings.base_url == "https://other.example/v1"
    assert manager.load_api_key() == ("fake-other" if field == "api_key_edit" else None)
    dialog.base_url_edit.setText(original.base_url)
    dialog.base_url_edit.setFocus()
    qtbot.keyClick(dialog.base_url_edit, key)
    assert manager.load_api_key() == "fake-original"
    assert actions == ["save", "save"]
    dialog.close()


def test_unsaved_address_blocks_deletion_but_normalized_same_address_allows_it(tmp_path, qtbot):
    dialog, store, manager = make_dialog(tmp_path, qtbot)
    manager.save_key(store.load_model_settings().settings, "fake-original")
    dialog._refresh_key_status()
    for address in ["https://other.example", "http://invalid.example"]:
        dialog.base_url_edit.setText(address)
        assert not dialog.delete_key_button.isEnabled()
        assert "先保存 API 地址" in dialog.key_status.text()
        dialog._delete_key()
        assert manager.load_api_key() == "fake-original"
    dialog.base_url_edit.setText("HTTPS://API.DeepSeek.com/")
    assert dialog.delete_key_button.isEnabled()
    assert dialog.key_status.text() == "已保存"
    dialog.delete_key_button.click()
    assert manager.load_api_key() is None
    dialog.close()


def test_enter_after_connection_test_still_saves(tmp_path, qtbot):
    dialog, store, manager = make_dialog(tmp_path, qtbot)
    calls = []
    def factory(*args):
        calls.append("request")
        return SuccessfulClient()
    dialog._client_factory = factory
    manager.save_key(store.load_model_settings().settings, "fake-original")
    dialog.show()
    qtbot.mouseClick(dialog.test_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog._thread is None)
    dialog.base_url_edit.setFocus()
    qtbot.keyClick(dialog.base_url_edit, Qt.Key.Key_Return)
    assert calls == ["request"]
    assert manager.load_api_key() == "fake-original"
    assert dialog.save_button.isDefault()
    dialog.close()


def test_enter_while_test_running_cannot_trigger_other_buttons(tmp_path, qtbot):
    dialog, store, manager = make_dialog(tmp_path, qtbot)
    manager.save_key(store.load_model_settings().settings, "fake-original")
    started, release = Event(), Event()
    calls = []
    class WaitingClient:
        def test_connection(self):
            calls.append("request")
            started.set()
            return release.wait(5)
        def cancel(self):
            release.set()
    dialog._client_factory = lambda *_: WaitingClient()
    dialog.show()
    try:
        qtbot.mouseClick(dialog.test_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(started.is_set)
        assert not dialog.api_format_combo.isEnabled()
        qtbot.keyClick(dialog, Qt.Key.Key_Return)
        qtbot.keyClick(dialog, Qt.Key.Key_Enter)
        assert manager.load_api_key() == "fake-original"
        assert calls == ["request"]
    finally:
        release.set()
        qtbot.waitUntil(lambda: dialog._thread is None)
        dialog.close()


def test_connection_test_records_visible_diagnostic_result_on_ui_thread(
    tmp_path: Path,
    qtbot,
) -> None:
    dialog, store, manager = make_dialog(tmp_path, qtbot)
    dialog._client_factory = lambda _settings, _key: SuccessfulClient()
    dialog.api_key_edit.setText("secret-key")
    dialog.enabled_checkbox.setChecked(True)

    dialog.test_button.click()
    qtbot.waitUntil(lambda: dialog._thread is None)

    assert store.load_model_settings().connection_tested
    assert "设置已保存" in dialog.feedback_label.text()
    dialog.close()


def test_connection_fields_are_locked_until_test_finishes(tmp_path: Path, qtbot) -> None:
    dialog, _store, _manager = make_dialog(tmp_path, qtbot)
    entered = Event()
    released = Event()

    class BlockingClient:
        def test_connection(self) -> bool:
            entered.set()
            released.wait(5)
            return True

    dialog._client_factory = lambda _settings, _key: BlockingClient()
    dialog.api_key_edit.setText("secret-key")
    dialog.enabled_checkbox.setChecked(True)
    dialog.test_button.click()
    qtbot.waitUntil(entered.is_set)

    assert not dialog.base_url_edit.isEnabled()
    assert not dialog.api_key_edit.isEnabled()
    assert not dialog.reasoning_combo.isEnabled()
    assert not dialog.max_iterations_spin.isEnabled()
    assert not dialog.enabled_checkbox.isEnabled()
    assert not dialog.save_button.isEnabled()
    assert not dialog.delete_key_button.isEnabled()

    released.set()
    qtbot.waitUntil(lambda: dialog._thread is None)
    assert dialog.base_url_edit.isEnabled()
    assert dialog.save_button.isEnabled()
    dialog.close()


def test_closing_dialog_cancels_running_connection_test(tmp_path: Path, qtbot) -> None:
    dialog, _store, _manager = make_dialog(tmp_path, qtbot)
    entered = Event()
    cancelled = Event()

    class BlockingClient:
        def test_connection(self) -> bool:
            entered.set()
            cancelled.wait(5)
            return False

        def cancel(self) -> None:
            cancelled.set()

    dialog._client_factory = lambda _settings, _key: BlockingClient()
    dialog.api_key_edit.setText("secret-key")
    dialog.enabled_checkbox.setChecked(True)
    dialog.show()
    dialog.test_button.click()
    qtbot.waitUntil(entered.is_set)

    dialog.close()

    assert cancelled.is_set()
    assert not dialog.isVisible()
