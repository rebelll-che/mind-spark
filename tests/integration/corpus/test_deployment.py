from hashlib import sha256
from pathlib import Path

import pytest

from persona_atlas.corpus.deployment import (
    CorpusDeploymentError,
    is_corpus_ready,
    prepare_corpus,
)
from persona_atlas.corpus.indexing import is_index_current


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


def test_prepare_corpus_switches_complete_package_and_preserves_old_originals(
    tmp_path: Path,
) -> None:
    package = tmp_path / "package"
    target = tmp_path / "PersonaAtlas" / "corpus"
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
    target = tmp_path / "PersonaAtlas" / "corpus"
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
    from persona_atlas.corpus import deployment

    package = tmp_path / "package"
    target = tmp_path / "PersonaAtlas" / "corpus"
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
    from persona_atlas.corpus import deployment

    package = tmp_path / "package"
    target = tmp_path / "PersonaAtlas" / "corpus"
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
