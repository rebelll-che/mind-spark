from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3

import pytest

from mind_spark.corpus import indexing


def create_work(corpus_root: Path, body: str, *, name: str = "sample") -> Path:
    source_bytes = f"source for {name}".encode()
    source_hash = sha256(source_bytes).hexdigest()
    source_path = corpus_root / "originals" / name / f"{source_hash}.txt"
    source_path.parent.mkdir(parents=True, exist_ok=True)
    source_path.write_bytes(source_bytes)
    work_path = corpus_root / "works" / f"{name}.md"
    work_path.parent.mkdir(parents=True, exist_ok=True)
    work_path.write_text(
        f"""---
title: 测试作品{name}
authors: [卡尔·马克思, 弗里德里希·恩格斯]
contributors:
  - name: 测试编者
    role: 编者
edition: 测试版
dates:
  written: 1848
text_status: 合著正文
source: 测试来源
source_file: originals/{name}/{source_hash}.txt
source_sha256: "{source_hash}"
checked_on: 2026-10-12
---
{body}
""",
        encoding="utf-8",
    )
    return work_path


def fragment_rows(index_path: Path) -> list[sqlite3.Row]:
    connection = sqlite3.connect(index_path)
    connection.row_factory = sqlite3.Row
    try:
        return connection.execute(
            """SELECT * FROM fragments
            ORDER BY work_path, paragraph_start, character_start"""
        ).fetchall()
    finally:
        connection.close()


def test_index_rebuild_is_deterministic_and_keeps_effective_metadata(
    tmp_path: Path,
) -> None:
    work_path = create_work(
        tmp_path,
        """# 正文

<!-- page: 1 -->

劳动创造价值。

资本组织生产。

## 1891 年版序言

<!-- material
authors: [弗里德里希·恩格斯]
contributors: []
edition: 1891 年版序言
dates:
  written: 1891
text_status: 恩格斯撰写的序言
-->

<!-- page: 2 -->

这是一段序言。
""",
    )
    first_index = tmp_path / "first.db"
    second_index = tmp_path / "second.db"

    indexing.build_index(tmp_path / "works", first_index, tmp_path)
    indexing.build_index(tmp_path / "works", second_index, tmp_path)

    first_rows = fragment_rows(first_index)
    second_rows = fragment_rows(second_index)
    assert len(first_rows) == 2
    assert [row["fragment_id"] for row in first_rows] == [
        row["fragment_id"] for row in second_rows
    ]
    assert all(
        re.fullmatch(r"frag_[0-9a-f]{16}", row["fragment_id"])
        for row in first_rows
    )
    assert first_rows[0]["text"] == "劳动创造价值。\n\n资本组织生产。"
    assert json.loads(first_rows[0]["authors_json"]) == [
        "卡尔·马克思",
        "弗里德里希·恩格斯",
    ]
    assert json.loads(first_rows[0]["contributors_json"]) == [
        {"name": "测试编者", "role": "编者"}
    ]
    assert json.loads(first_rows[1]["authors_json"]) == ["弗里德里希·恩格斯"]
    assert json.loads(first_rows[1]["contributors_json"]) == []
    assert json.loads(first_rows[1]["dates_json"]) == {"written": "1891"}
    assert first_rows[1]["page_start"] == 2

    with sqlite3.connect(first_index) as connection:
        search_text = connection.execute(
            "SELECT search_text FROM fragments_fts WHERE fragment_id = ?",
            (first_rows[0]["fragment_id"],),
        ).fetchone()[0]
    assert "劳动" in search_text
    assert "page:" not in search_text
    assert "material" not in search_text

    work_path.write_text(
        work_path.read_text(encoding="utf-8").replace("劳动创造价值。", "劳动形成价值。"),
        encoding="utf-8",
    )
    changed_index = tmp_path / "changed.db"
    indexing.build_index(tmp_path / "works", changed_index, tmp_path)
    assert fragment_rows(changed_index)[0]["fragment_id"] != first_rows[0]["fragment_id"]

    work_path.write_text(
        work_path.read_text(encoding="utf-8")
        .replace("劳动形成价值。", "劳动创造价值。")
        .replace("# 正文", "# 新的正文位置"),
        encoding="utf-8",
    )
    moved_index = tmp_path / "moved.db"
    indexing.build_index(tmp_path / "works", moved_index, tmp_path)
    assert fragment_rows(moved_index)[0]["fragment_id"] != first_rows[0]["fragment_id"]


def test_long_paragraph_is_split_at_complete_sentences(tmp_path: Path) -> None:
    first_sentence = f"{'甲' * 1100}。"
    second_sentence = f"{'乙' * 1100}。"
    create_work(tmp_path, f"# 正文\n\n{first_sentence}{second_sentence}")
    index_path = tmp_path / "index.db"

    indexing.build_index(tmp_path / "works", index_path, tmp_path)

    rows = fragment_rows(index_path)
    assert [row["text"] for row in rows] == [first_sentence, second_sentence]


def test_long_paragraph_fragments_keep_exact_source_text(tmp_path: Path) -> None:
    paragraph = "".join(f"{'甲' * 100}{number}。" for number in range(23))
    create_work(tmp_path, f"# 正文\n\n{paragraph}")
    index_path = tmp_path / "index.db"

    indexing.build_index(tmp_path / "works", index_path, tmp_path)

    texts = [row["text"] for row in fragment_rows(index_path)]
    assert len(texts) == 2
    assert all(text in paragraph for text in texts)
    assert "".join(texts) == paragraph


def test_repeated_sentence_fragments_use_their_position_in_the_id(tmp_path: Path) -> None:
    sentence = f"{'重复内容' * 350}。"
    create_work(tmp_path, f"# 正文\n\n{sentence}{sentence}{sentence}")
    index_path = tmp_path / "index.db"

    indexing.build_index(tmp_path / "works", index_path, tmp_path)

    rows = fragment_rows(index_path)
    assert [row["text"] for row in rows] == [sentence, sentence, sentence]
    assert len({row["fragment_id"] for row in rows}) == 3
    assert [(row["character_start"], row["character_end"]) for row in rows] == [
        (0, len(sentence)),
        (len(sentence), len(sentence) * 2),
        (len(sentence) * 2, len(sentence) * 3),
    ]


def test_failed_rebuild_leaves_existing_index_usable(tmp_path: Path) -> None:
    work_path = create_work(tmp_path, "# 正文\n\n原来的正文。")
    index_path = tmp_path / "index.db"
    indexing.build_index(tmp_path / "works", index_path, tmp_path)
    original_fragment = fragment_rows(index_path)[0]

    work_text = work_path.read_text(encoding="utf-8")
    declared_hash = re.search(r'source_sha256: "([0-9a-f]{64})"', work_text).group(1)
    invalid_hash = "0" * 64
    work_path.write_text(
        work_text.replace(
            f'source_sha256: "{declared_hash}"',
            f'source_sha256: "{invalid_hash}"',
        ),
        encoding="utf-8",
    )

    with pytest.raises(indexing.IndexBuildError, match="SHA-256"):
        indexing.build_index(tmp_path / "works", index_path, tmp_path)

    assert fragment_rows(index_path)[0]["fragment_id"] == original_fragment["fragment_id"]
    assert fragment_rows(index_path)[0]["text"] == "原来的正文。"
    assert not (tmp_path / "index.db.build").exists()


def test_index_current_state_tracks_markdown_and_active_source(tmp_path: Path) -> None:
    work_path = create_work(tmp_path, "# 正文\n\n原来的正文。")
    index_path = tmp_path / "index.db"
    indexing.build_index(tmp_path / "works", index_path, tmp_path)
    original_work = work_path.read_text(encoding="utf-8")

    assert indexing.is_index_current(tmp_path / "works", index_path, tmp_path)

    work_path.write_text(
        work_path.read_text(encoding="utf-8").replace("原来的正文。", "改变后的正文。"),
        encoding="utf-8",
    )
    assert not indexing.is_index_current(tmp_path / "works", index_path, tmp_path)

    work_path.write_text(original_work, encoding="utf-8")
    assert indexing.is_index_current(tmp_path / "works", index_path, tmp_path)
    source_file = re.search(r"source_file: (.+)", original_work).group(1)
    (tmp_path / source_file).write_bytes(b"changed source material")
    assert not indexing.is_index_current(tmp_path / "works", index_path, tmp_path)


def test_index_schema_change_requires_rebuild(tmp_path: Path) -> None:
    create_work(tmp_path, "# 正文\n\n原来的正文。")
    index_path = tmp_path / "index.db"
    indexing.build_index(tmp_path / "works", index_path, tmp_path)

    with sqlite3.connect(index_path) as connection:
        schema_version = connection.execute(
            "SELECT value FROM index_metadata WHERE key = 'schema_version'"
        ).fetchone()[0]
        connection.execute(
            "UPDATE index_metadata SET value = '1' WHERE key = 'schema_version'"
        )

    assert schema_version == "4"
    assert not indexing.is_index_current(tmp_path / "works", index_path, tmp_path)


def test_fragment_id_collision_stops_the_build(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_work(tmp_path, "# 第一部分\n\n第一段。\n\n# 第二部分\n\n第二段。")
    monkeypatch.setattr(indexing, "_fragment_id", lambda _fragment: "frag_0000000000000000")

    with pytest.raises(indexing.IndexBuildError, match="collision"):
        indexing.build_index(tmp_path / "works", tmp_path / "index.db", tmp_path)


@pytest.mark.parametrize("repeats", [1, 350])
@pytest.mark.parametrize("heading", ["## 文集卷末注 310", "# 文集卷末注释\n\n## 〔310〕"])
def test_shared_note_is_indexed_once_before_splitting_without_changing_sources(
    tmp_path: Path, repeats: int, heading: str,
) -> None:
    note = "俄国公社的发展取决于历史环境。" * repeats
    paths = []
    for name, marker in (("a", 16), ("b", 3)):
        paths.append(create_work(
            tmp_path,
            f"# 正文\n\n{name}作品独立正文。\n\n{heading}\n\n"
            f"来源：https://example.org/notes.htm\n\n"
            f"<!-- source-segment-start: {marker} -->\n{note}\n"
            f"<!-- source-segment-end: {marker} -->",
            name=name,
        ))
    originals = {path: path.read_bytes() for path in paths}
    index_path = tmp_path / "index.db"

    indexing.build_index(tmp_path / "works", index_path, tmp_path)

    rows = fragment_rows(index_path)
    note_rows = [row for row in rows if "文集卷末注" in row["heading_path_json"]]
    assert {row["work_path"] for row in note_rows} == {"a.md"}
    assert sum(row["text"].count("俄国公社的发展取决于历史环境。") for row in note_rows) == repeats
    assert {row["work_path"] for row in rows} == {"a.md", "b.md"}
    assert note_rows[0]["paragraph_start"] == 2
    assert all(path.read_bytes() == content for path, content in originals.items())


@pytest.mark.parametrize("difference", ["text", "source", "note_number"])
def test_notes_with_distinct_content_or_provenance_are_kept(
    tmp_path: Path, difference: str,
) -> None:
    for name in ("a", "b"):
        changed = name == "b"
        number = 311 if changed and difference == "note_number" else 310
        source = "other" if changed and difference == "source" else "notes"
        text = "不同的历史条件。" if changed and difference == "text" else "相同的历史条件。"
        create_work(
            tmp_path,
            f"# 文集卷末注 {number}\n\n来源：https://example.org/{source}.htm\n\n{text}",
            name=name,
        )
    index_path = tmp_path / "index.db"

    indexing.build_index(tmp_path / "works", index_path, tmp_path)

    assert {row["work_path"] for row in fragment_rows(index_path)} == {"a.md", "b.md"}


@pytest.mark.parametrize("notice", [
    "> 整理候选，尚未进入应用知识库；当前检查结论见收集清单。",
    "> 整理候选；选版与独立复核完成前不进入应用知识库。",
    "> 整理候选，尚未入库。",
])
def test_collection_work_note_is_excluded_but_real_body_and_quotation_remain(
    tmp_path: Path, notice: str,
) -> None:
    create_work(
        tmp_path,
        "# 正文\n\n"
        f"{notice}\n"
        "> 选版与转换检查说明。\n\n"
        "<!-- source-body-start: https://example.org/body -->\n\n"
        "这是需要保留的作品正文。\n\n"
        "> 这是作者引用的他人观点，不是项目维护说明。",
    )
    index_path = tmp_path / "index.db"

    indexing.build_index(tmp_path / "works", index_path, tmp_path)

    rows = fragment_rows(index_path)
    content = "\n".join(row["text"] for row in rows)
    assert "整理候选" not in content
    assert "选版与转换检查说明" not in content
    assert "source-body-start" not in content
    assert "这是需要保留的作品正文" in content
    assert "这是作者引用的他人观点" in content
    assert rows[0]["paragraph_start"] == 3
