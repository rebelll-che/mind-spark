from pathlib import Path

from mind_spark.corpus import cli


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
