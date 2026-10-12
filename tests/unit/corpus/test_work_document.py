from hashlib import sha256
from pathlib import Path

import pytest

from persona_atlas.corpus.work_document import WorkDocumentError, load_work_document


def create_work(
    corpus_root: Path,
    body: str,
    *,
    extra_metadata: str = "",
    source_bytes: bytes = b"source material",
    declared_hash: str | None = None,
) -> Path:
    source_hash = sha256(source_bytes).hexdigest()
    source_path = corpus_root / "originals" / "sample" / f"{source_hash}.txt"
    source_path.parent.mkdir(parents=True)
    source_path.write_bytes(source_bytes)
    work_path = corpus_root / "works" / "sample.md"
    work_path.parent.mkdir(parents=True)
    work_path.write_text(
        f"""---
title: 测试作品
authors: [卡尔·马克思, 弗里德里希·恩格斯]
edition: 测试版
dates:
  written: 1848
text_status: 合著正文
source: 测试来源
source_file: originals/sample/{source_hash}.txt
source_sha256: "{declared_hash or source_hash}"
checked_on: 2026-10-12
{extra_metadata}---
{body}
""",
        encoding="utf-8",
    )
    return work_path


def test_section_override_changes_only_its_heading_scope(tmp_path: Path) -> None:
    work_path = create_work(
        tmp_path,
        """# 正文

<!-- page: 1 -->

合著正文第一段。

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

序言第一段。

### 序言附注

序言附注段落。

## 第二部分

恢复合著正文。
""",
    )

    document = load_work_document(work_path, tmp_path)

    assert [paragraph.text for paragraph in document.paragraphs] == [
        "合著正文第一段。",
        "序言第一段。",
        "序言附注段落。",
        "恢复合著正文。",
    ]
    assert document.paragraphs[0].metadata.authors == (
        "卡尔·马克思",
        "弗里德里希·恩格斯",
    )
    assert document.paragraphs[0].page == 1
    assert document.paragraphs[1].heading_path == ("正文", "1891 年版序言")
    assert document.paragraphs[1].metadata.authors == ("弗里德里希·恩格斯",)
    assert document.paragraphs[1].metadata.contributors == ()
    assert document.paragraphs[1].metadata.dates == {"written": "1891"}
    assert document.paragraphs[2].metadata.authors == ("弗里德里希·恩格斯",)
    assert document.paragraphs[3].metadata.authors == (
        "卡尔·马克思",
        "弗里德里希·恩格斯",
    )


def test_optional_metadata_is_not_invented(tmp_path: Path) -> None:
    work_path = create_work(tmp_path, "# 正文\n\n一段正文。")

    document = load_work_document(work_path, tmp_path)

    assert document.metadata.publisher is None
    assert document.metadata.translator is None
    assert document.metadata.contributors == ()
    assert document.metadata.check_notes is None


def test_unquoted_yaml_date_is_normalized(tmp_path: Path) -> None:
    work_path = create_work(
        tmp_path,
        "# 正文\n\n一段正文。",
    )
    work_path.write_text(
        work_path.read_text(encoding="utf-8").replace(
            "written: 1848",
            "written: 1848-02-21",
        ),
        encoding="utf-8",
    )

    document = load_work_document(work_path, tmp_path)

    assert document.metadata.dates == {"written": "1848-02-21"}


def test_source_hash_mismatch_is_rejected(tmp_path: Path) -> None:
    work_path = create_work(
        tmp_path,
        "# 正文\n\n一段正文。",
        declared_hash="0" * 64,
    )

    with pytest.raises(WorkDocumentError, match="SHA-256"):
        load_work_document(work_path, tmp_path)


def test_page_markers_must_move_forward(tmp_path: Path) -> None:
    work_path = create_work(
        tmp_path,
        """# 正文

<!-- page: 2 -->

第二页。

<!-- page: 1 -->

第一页。
""",
    )

    with pytest.raises(WorkDocumentError, match="page markers"):
        load_work_document(work_path, tmp_path)


def test_section_override_cannot_change_source_identity(tmp_path: Path) -> None:
    work_path = create_work(
        tmp_path,
        """# 正文

<!-- material
source: 另一个来源
-->

一段正文。
""",
    )

    with pytest.raises(WorkDocumentError, match="override"):
        load_work_document(work_path, tmp_path)
