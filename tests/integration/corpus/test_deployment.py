from hashlib import sha256
from pathlib import Path

import pytest

from mind_spark.corpus.deployment import (
    CorpusDeploymentError,
    ensure_corpus_installed,
    is_corpus_ready,
    prepare_corpus,
    recover_interrupted_corpus_switch,
)
from mind_spark.corpus.indexing import is_index_current


REQUIRED_TITLES = (
    "1844年经济学哲学手稿",
    "关于费尔巴哈的提纲",
    "共产党宣言",
    "雇佣劳动与资本",
    "〈政治经济学批判〉序言",
    "工资、价格和利润",
    "路易·波拿巴的雾月十八日",
    "法兰西内战",
    "哥达纲领批判",
)


def create_formal_work(corpus_root: Path, title: str, number: int) -> None:
    source_bytes = f"source {number}".encode()
    source_hash = sha256(source_bytes).hexdigest()
    relative_source = f"originals/work-{number}/{source_hash}.txt"
    source_path = corpus_root / relative_source
    source_path.parent.mkdir(parents=True, exist_ok=True)
    source_path.write_bytes(source_bytes)
    works = corpus_root / "works"
    works.mkdir(parents=True, exist_ok=True)
    (works / f"work-{number}.md").write_text(
        f"""---
title: {title}
authors: [卡尔·马克思]
edition: 测试版
dates:
  written: 1848
text_status: 测试正文
source: 测试来源
source_file: {relative_source}
source_sha256: "{source_hash}"
checked_on: 2026-10-12
---
# 正文

{title}的测试正文。
""",
        encoding="utf-8",
    )


def create_complete_package(package: Path) -> None:
    for number, title in enumerate(REQUIRED_TITLES, start=1):
        create_formal_work(package, title, number)


def test_prepare_command_migrates_data_before_corpus_write(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from mind_spark.corpus import cli
    from mind_spark.paths import resolve_app_paths

    old = tmp_path / "PersonaAtlas"
    old.mkdir()
    (old / "user.db").write_bytes(b"old history")
    monkeypatch.setattr(cli, "resolve_app_paths", lambda: resolve_app_paths(tmp_path))

    def prepare(_package, target):
        assert target == tmp_path / "MindSpark" / "corpus"
        assert not old.exists()
        assert (target.parent / "user.db").read_bytes() == b"old history"
        return SimpleNamespace(fragment_count=9)

    monkeypatch.setattr(cli, "prepare_corpus", prepare)
    assert cli.main(["prepare", str(tmp_path / "package")]) == 0


def test_cli_help_and_convert_do_not_resolve_app_data(monkeypatch, tmp_path):
    from mind_spark.corpus import cli

    def forbidden():
        raise AssertionError("CLI help/convert must not touch user data")

    monkeypatch.setattr(cli, "resolve_app_paths", forbidden)
    with pytest.raises(SystemExit) as caught:
        cli.main(["--help"])
    assert caught.value.code == 0
    source, output = tmp_path / "source.txt", tmp_path / "draft.md"
    source.write_text("原文", encoding="utf-8")
    assert cli.main(["convert", str(source), str(output)]) == 0
    assert "原文" in output.read_text(encoding="utf-8")


def test_prepare_corpus_switches_complete_package_and_preserves_old_originals(
    tmp_path: Path,
) -> None:
    package = tmp_path / "package"
    target = tmp_path / "MindSpark" / "corpus"
    create_complete_package(package)
    old_bytes = b"source retained for an old answer"
    old_hash = sha256(old_bytes).hexdigest()
    old_source = target / "originals" / "legacy" / f"{old_hash}.pdf"
    old_source.parent.mkdir(parents=True)
    old_source.write_bytes(old_bytes)
    (target / "old-state.txt").write_text("old corpus", encoding="utf-8")

    result = prepare_corpus(package, target)

    assert result.fragment_count == 9
    assert len(list((target / "works").glob("*.md"))) == 9
    assert (target / "index.db").is_file()
    assert is_index_current(target / "works", target / "index.db", target)
    assert is_corpus_ready(target)
    assert (target / "originals" / "legacy" / f"{old_hash}.pdf").read_bytes() == old_bytes
    assert not (target / "old-state.txt").exists()
    assert not target.with_name("corpus.prepare").exists()
    assert not target.with_name("corpus.previous").exists()


def test_incomplete_or_unindexed_corpus_is_not_ready(tmp_path: Path) -> None:
    corpus = tmp_path / "corpus"
    create_formal_work(corpus, REQUIRED_TITLES[0], 1)

    assert not is_corpus_ready(corpus)


def test_missing_required_work_leaves_existing_corpus_untouched(
    tmp_path: Path,
) -> None:
    package = tmp_path / "package"
    target = tmp_path / "MindSpark" / "corpus"
    for number, title in enumerate(REQUIRED_TITLES[:-1], start=1):
        create_formal_work(package, title, number)
    target.mkdir(parents=True)
    marker = target / "old-state.txt"
    marker.write_text("old corpus", encoding="utf-8")

    with pytest.raises(CorpusDeploymentError, match="missing required works"):
        prepare_corpus(package, target)

    assert marker.read_text(encoding="utf-8") == "old corpus"
    assert not target.with_name("corpus.prepare").exists()
    assert not target.with_name("corpus.previous").exists()


def test_switch_failure_restores_existing_corpus(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mind_spark.corpus import deployment

    package = tmp_path / "package"
    target = tmp_path / "MindSpark" / "corpus"
    create_complete_package(package)
    target.mkdir(parents=True)
    marker = target / "old-state.txt"
    marker.write_text("old corpus", encoding="utf-8")
    real_replace = deployment._replace_directory
    calls = 0

    def fail_new_directory(source: Path, destination: Path) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("deliberate directory switch failure")
        real_replace(source, destination)

    monkeypatch.setattr(deployment, "_replace_directory", fail_new_directory)

    with pytest.raises(CorpusDeploymentError, match="switch failed"):
        prepare_corpus(package, target)

    assert marker.read_text(encoding="utf-8") == "old corpus"
    assert not target.with_name("corpus.previous").exists()
    assert not target.with_name("corpus.prepare").exists()


def test_failure_before_old_corpus_moves_leaves_it_untouched(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mind_spark.corpus import deployment

    package = tmp_path / "package"
    target = tmp_path / "MindSpark" / "corpus"
    create_complete_package(package)
    target.mkdir(parents=True)
    marker = target / "old-state.txt"
    marker.write_text("old corpus", encoding="utf-8")

    def fail_first_move(_source: Path, _destination: Path) -> None:
        raise OSError("deliberate first move failure")

    monkeypatch.setattr(deployment, "_replace_directory", fail_first_move)

    with pytest.raises(CorpusDeploymentError, match="switch failed"):
        prepare_corpus(package, target)

    assert marker.read_text(encoding="utf-8") == "old corpus"
    assert not target.with_name("corpus.previous").exists()
    assert not target.with_name("corpus.prepare").exists()


def test_recovery_keeps_ready_target_and_removes_stale_directories(
    tmp_path: Path,
) -> None:
    package = tmp_path / "package"
    target = tmp_path / "MindSpark" / "corpus"
    create_complete_package(package)
    prepare_corpus(package, target)
    prepare_directory = target.with_name("corpus.prepare")
    previous_directory = target.with_name("corpus.previous")
    prepare_directory.mkdir()
    previous_directory.mkdir()

    assert recover_interrupted_corpus_switch(target)

    assert is_corpus_ready(target)
    assert not prepare_directory.exists()
    assert not previous_directory.exists()


def test_recovery_prefers_ready_previous_over_ready_candidate(
    tmp_path: Path,
) -> None:
    package = tmp_path / "package"
    target = tmp_path / "MindSpark" / "corpus"
    create_complete_package(package)
    prepare_corpus(package, target)
    previous_directory = target.with_name("corpus.previous")
    target.rename(previous_directory)
    prepare_directory = target.with_name("corpus.prepare")
    prepare_corpus(package, prepare_directory)
    (previous_directory / "selected.txt").write_text("previous", encoding="utf-8")

    assert recover_interrupted_corpus_switch(target)

    assert (target / "selected.txt").read_text(encoding="utf-8") == "previous"
    assert is_corpus_ready(target)
    assert not prepare_directory.exists()
    assert not previous_directory.exists()


def test_recovery_promotes_ready_candidate_when_no_ready_previous(
    tmp_path: Path,
) -> None:
    package = tmp_path / "package"
    target = tmp_path / "MindSpark" / "corpus"
    create_complete_package(package)
    prepare_directory = target.with_name("corpus.prepare")
    prepare_corpus(package, prepare_directory)
    target.mkdir(parents=True)
    (target / "broken.txt").write_text("broken", encoding="utf-8")
    previous_directory = target.with_name("corpus.previous")
    previous_directory.mkdir()
    (prepare_directory / "selected.txt").write_text("candidate", encoding="utf-8")

    assert recover_interrupted_corpus_switch(target)

    assert (target / "selected.txt").read_text(encoding="utf-8") == "candidate"
    assert is_corpus_ready(target)
    assert not prepare_directory.exists()
    assert not previous_directory.exists()


def test_ensure_corpus_rebuilds_when_all_directories_are_incomplete(
    tmp_path: Path,
) -> None:
    package = tmp_path / "package"
    target = tmp_path / "MindSpark" / "corpus"
    create_complete_package(package)
    for directory in (
        target,
        target.with_name("corpus.prepare"),
        target.with_name("corpus.previous"),
    ):
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "broken.txt").write_text("broken", encoding="utf-8")

    result = ensure_corpus_installed(package, target)

    assert result is not None
    assert is_corpus_ready(target)
    assert not target.with_name("corpus.prepare").exists()
    assert not target.with_name("corpus.previous").exists()


def test_ensure_corpus_does_not_rebuild_a_ready_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mind_spark.corpus import deployment

    package = tmp_path / "package"
    target = tmp_path / "MindSpark" / "corpus"
    create_complete_package(package)
    prepare_corpus(package, target)

    def unexpected_prepare(_package: Path, _target: Path):
        raise AssertionError("ready corpus must not be rebuilt")

    monkeypatch.setattr(deployment, "prepare_corpus", unexpected_prepare)

    assert ensure_corpus_installed(package, target) is None


def test_recovery_preserves_corpus_when_index_cannot_be_read(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mind_spark.corpus import indexing

    package = tmp_path / "package"
    target = tmp_path / "MindSpark" / "corpus"
    create_complete_package(package)
    prepare_corpus(package, target)
    marker = target / "unique-retained-original.txt"
    marker.write_text("must survive", encoding="utf-8")

    class LockedIndexError(indexing.sqlite3.OperationalError):
        sqlite_errorcode = indexing.sqlite3.SQLITE_BUSY

    def locked_index(*_args, **_kwargs):
        raise LockedIndexError("index is temporarily locked")

    monkeypatch.setattr(indexing.sqlite3, "connect", locked_index)

    with pytest.raises(CorpusDeploymentError, match="could not be verified"):
        ensure_corpus_installed(package, target)

    assert marker.read_text(encoding="utf-8") == "must survive"
    assert target.is_dir()


def test_ensure_corpus_rebuilds_a_corrupt_index(tmp_path: Path) -> None:
    package = tmp_path / "package"
    target = tmp_path / "MindSpark" / "corpus"
    create_complete_package(package)
    prepare_corpus(package, target)
    (target / "index.db").write_bytes(b"this is not a SQLite database")

    result = ensure_corpus_installed(package, target)

    assert result is not None
    assert is_corpus_ready(target)


def test_failed_rebuild_keeps_existing_corpus_files(tmp_path: Path) -> None:
    package = tmp_path / "package"
    target = tmp_path / "MindSpark" / "corpus"
    create_complete_package(package)
    prepare_corpus(package, target)
    retained = target / "works" / "retained.md"
    retained.write_text("existing normalized text", encoding="utf-8")
    (target / "index.db").write_bytes(b"this is not a SQLite database")
    (package / "works").rename(package / "missing-works")

    with pytest.raises(CorpusDeploymentError):
        ensure_corpus_installed(package, target)

    assert retained.read_text(encoding="utf-8") == "existing normalized text"
    assert (target / "originals").is_dir()
