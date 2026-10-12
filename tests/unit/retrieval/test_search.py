from hashlib import sha256
from pathlib import Path

import pytest

from persona_atlas.corpus.indexing import build_index
from persona_atlas.retrieval.search import (
    RetrievalError,
    SearchClosedError,
    SearchSession,
    load_fragments,
    read_corpus_digest,
    search_index,
)


def create_work(
    corpus_root: Path,
    *,
    name: str,
    title: str,
    body: str,
) -> None:
    source_bytes = f"source for {name}".encode()
    source_hash = sha256(source_bytes).hexdigest()
    source_file = f"originals/{name}/{source_hash}.txt"
    source_path = corpus_root / source_file
    source_path.parent.mkdir(parents=True, exist_ok=True)
    source_path.write_bytes(source_bytes)
    works = corpus_root / "works"
    works.mkdir(parents=True, exist_ok=True)
    (works / f"{name}.md").write_text(
        f"""---
title: {title}
authors: [卡尔·马克思]
contributors:
  - name: 弗里德里希·恩格斯
    role: 修订者
edition: 测试版
dates:
  written: 1844
text_status: 测试正文
source: 测试来源
source_file: {source_file}
source_sha256: "{source_hash}"
checked_on: 2026-10-12
---
# 正文

{body}
""",
        encoding="utf-8",
    )


def build_small_index(tmp_path: Path) -> Path:
    create_work(
        tmp_path,
        name="both",
        title="异化劳动研究",
        body="异化劳动表现为劳动者同自己的劳动产品相分离。",
    )
    create_work(
        tmp_path,
        name="alienation",
        title="异化研究",
        body="异化涉及人与自身活动的关系。",
    )
    create_work(
        tmp_path,
        name="labour",
        title="劳动研究",
        body="劳动是人的现实活动。",
    )
    index_path = tmp_path / "index.db"
    build_index(tmp_path / "works", index_path, tmp_path)
    return index_path


def test_search_uses_or_candidates_bm25_and_returns_source_details(
    tmp_path: Path,
) -> None:
    index_path = build_small_index(tmp_path)

    results = search_index(index_path, "异化 劳动 不存在的次要词")

    assert len(results) == 3
    assert "异化" in results[0].text and "劳动" in results[0].text
    assert results[0].fragment_id.startswith("frag_")
    assert results[0].title == "异化劳动研究"
    assert results[0].authors == ("卡尔·马克思",)
    assert results[0].contributors == (
        {"name": "弗里德里希·恩格斯", "role": "修订者"},
    )
    assert results[0].heading_path == ("正文",)
    assert results[0].paragraph_start == 1
    assert results[0].work_path == "both.md"


def test_search_snapshot_keeps_adjacent_context_without_sending_it_to_model(
    tmp_path: Path,
) -> None:
    create_work(
        tmp_path,
        name="context",
        title="上下文测试",
        body=(
            f"{'前文。' * 170}\n\n"
            f"{'需要引用的中间段。' * 90}\n\n"
            f"{'后文。' * 170}"
        ),
    )
    index_path = tmp_path / "index.db"
    build_index(tmp_path / "works", index_path, tmp_path)

    result = search_index(index_path, "需要引用的中间段")[0]

    assert "前文" in result.context_before
    assert "后文" in result.context_after
    assert "context_before" not in result.to_tool_dict()
    assert result.to_snapshot_dict()["context_before"] == result.context_before
    assert result.to_snapshot_dict()["context_after"] == result.context_after


def test_search_quotes_fts_control_characters(tmp_path: Path) -> None:
    index_path = build_small_index(tmp_path)

    results = search_index(index_path, '异化") OR source_sha256:* --')

    assert results
    assert all(result.fragment_id.startswith("frag_") for result in results)


def test_search_session_closes_after_no_new_fragment(tmp_path: Path) -> None:
    index_path = build_small_index(tmp_path)
    session = SearchSession(index_path)

    first = session.search("异化")
    second = session.search("异化")
    digest = read_corpus_digest(index_path)
    index_path.unlink()

    assert first.fragments
    assert first.corpus_digest == digest
    assert "corpus_digest" not in first.to_tool_dict()
    assert first.corpus_digest == digest
    assert first.searches_remaining == 2
    assert not first.search_closed
    assert second.fragments == ()
    assert second.search_closed
    assert second.searches_remaining == 1
    with pytest.raises(SearchClosedError, match="closed"):
        session.search("劳动")


def test_search_session_limits_each_search_total_fragments_and_calls(
    tmp_path: Path,
) -> None:
    for group in ("alpha", "beta", "gamma"):
        for number in range(7):
            create_work(
                tmp_path,
                name=f"{group}-{number}",
                title=f"{group}-{number}",
                body=f"{group} 独有材料 {number}",
            )
    index_path = tmp_path / "index.db"
    build_index(tmp_path / "works", index_path, tmp_path)
    session = SearchSession(index_path)

    responses = [session.search(group) for group in ("alpha", "beta", "gamma")]

    assert [len(response.fragments) for response in responses] == [6, 6, 6]
    all_ids = [
        fragment.fragment_id
        for response in responses
        for fragment in response.fragments
    ]
    assert len(all_ids) == 18
    assert len(set(all_ids)) == 18
    assert responses[-1].search_closed
    assert responses[-1].searches_remaining == 0
    with pytest.raises(SearchClosedError, match="closed"):
        session.search("delta")


def test_search_session_opens_lazily_when_no_corpus_is_prepared(tmp_path: Path) -> None:
    session = SearchSession(tmp_path / "missing-index.db")

    with pytest.raises(RetrievalError, match="corpus"):
        session.search("异化劳动")


def test_load_fragments_returns_current_records_by_public_fragment_id(
    tmp_path: Path,
) -> None:
    index_path = build_small_index(tmp_path)
    result = search_index(index_path, "异化")
    wanted = [result[0].fragment_id]

    loaded = load_fragments(index_path, wanted)

    assert list(loaded) == wanted
    assert loaded[wanted[0]] == result[0]
