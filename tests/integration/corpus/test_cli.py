from pathlib import Path

import pytest

from persona_atlas.corpus import cli
from persona_atlas.paths import DataDirectoryUnavailableError


def test_convert_command_writes_draft_without_overwriting_existing_file(
    tmp_path: Path,
    capsys,
) -> None:
    source = tmp_path / "source.txt"
    output = tmp_path / "draft.md"
    source.write_text("# 标题\n\n第一段。", encoding="utf-8")

    assert cli.main(["convert", str(source), str(output)]) == 0
    assert output.read_text(encoding="utf-8") == "# 标题\n\n第一段。\n"

    source.write_text("已经改变。", encoding="utf-8")
    assert cli.main(["convert", str(source), str(output)]) == 1
    assert output.read_text(encoding="utf-8") == "# 标题\n\n第一段。\n"
    assert "already exists" in capsys.readouterr().err


def test_convert_does_not_resolve_the_application_data_directory(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.txt"
    output = tmp_path / "draft.md"
    source.write_text("正文。", encoding="utf-8")
    monkeypatch.setattr(
        cli,
        "resolve_app_paths",
        lambda: (_ for _ in ()).throw(AssertionError("must not resolve app paths")),
    )

    assert cli.main(["convert", str(source), str(output)]) == 0
    assert output.is_file()


def test_prepare_reports_a_canonical_data_directory_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys,
) -> None:
    prepare_was_called = False

    def fail_path_resolution():
        raise DataDirectoryUnavailableError("统一数据目录不可用")

    def record_prepare(*_args, **_kwargs):
        nonlocal prepare_was_called
        prepare_was_called = True

    monkeypatch.setattr(cli, "resolve_app_paths", fail_path_resolution)
    monkeypatch.setattr(cli, "prepare_corpus", record_prepare)

    assert cli.main(["prepare", str(tmp_path)]) == 1
    assert not prepare_was_called
    assert "统一数据目录不可用" in capsys.readouterr().err
