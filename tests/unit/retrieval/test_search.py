from hashlib import sha256
from pathlib import Path
import sqlite3

import pytest

from mind_spark.corpus.indexing import build_index
from mind_spark.retrieval.search import (
    RetrievalError,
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


def test_search_returns_one_complete_source_block_for_multiple_index_hits(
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

    results = search_index(index_path, "需要引用的中间段")
    assert len(results) == 1
    assert "前文" in result.text
    assert "后文" in result.text
    assert result.to_tool_dict()["text"] == result.text
    assert "index_piece_id" not in result.to_tool_dict()
    with sqlite3.connect(index_path) as connection:
        pieces = connection.execute(
            "SELECT index_piece_id FROM fragments_fts WHERE fragment_id = ?",
            (result.fragment_id,),
        ).fetchall()
    assert len(pieces) > 1
    assert all(piece_id != result.fragment_id for (piece_id,) in pieces)


def test_search_quotes_fts_control_characters(tmp_path: Path) -> None:
    index_path = build_small_index(tmp_path)

    results = search_index(index_path, '异化") OR source_sha256:* --')

    assert results
    assert all(result.fragment_id.startswith("frag_") for result in results)


def test_search_session_can_continue_after_no_new_fragment(tmp_path: Path) -> None:
    index_path = build_small_index(tmp_path)
    session = SearchSession(index_path)

    first = session.search("异化")
    second = session.search("异化")
    digest = read_corpus_digest(index_path)
    assert first.fragments
    assert first.corpus_digest == digest
    assert "corpus_digest" not in first.to_tool_dict()
    assert "searches_remaining" not in first.to_tool_dict()
    assert "search_closed" not in first.to_tool_dict()
    assert second.fragments == ()
    third = session.search("劳动")
    assert third.query == "劳动"


def test_search_session_limits_each_call_but_not_total_fragments_or_calls(
    tmp_path: Path,
) -> None:
    for group in ("alpha", "beta", "gamma", "delta"):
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

    responses = [
        session.search(group)
        for group in ("alpha", "beta", "gamma", "delta")
    ]

    assert [len(response.fragments) for response in responses] == [3, 3, 3, 3]
    all_ids = [
        fragment.fragment_id
        for response in responses
        for fragment in response.fragments
    ]
    assert len(all_ids) == 12
    assert len(set(all_ids)) == 12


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


@pytest.mark.parametrize("query", [
    "论证的适用范围",
    "12．论证的适用范围",
    "《示例作品》",
])
def test_exact_title_or_heading_precedes_body_only_matches(tmp_path, query):
    create_work(tmp_path, name="unrelated", title="另一作品",
                body="这里讨论论证的适用范围，也顺带提到示例作品。")
    create_work(tmp_path, name="target", title="示例作品",
                body="## 12．论证的适用范围\n\n在既定条件下，观察结果保持稳定。")
    index_path = tmp_path / "index.db"
    build_index(tmp_path / "works", index_path, tmp_path)
    result = search_index(index_path, query, limit=1)[0]
    assert result.title == "示例作品"
    assert result.heading_path[-1] == "12．论证的适用范围"
