"""Export only selected original sources, with usable local references."""
import hashlib
import json
from pathlib import Path
import zipfile

import pytest

from tools.export_knowledge_skill import export_skill


@pytest.fixture
def materials(tmp_path, monkeypatch):
    guide = tmp_path / "reading-guide.md"
    guide.write_text("# 原著导读\n\n按原始章节阅读。\n", encoding="utf-8")
    monkeypatch.setattr("tools.export_knowledge_skill.GUIDE", guide, raising=False)
    corpus = tmp_path / "corpus"
    works = corpus / "works"
    works.mkdir(parents=True)
    extra = tmp_path / "collection"
    (extra / "sources").mkdir(parents=True)
    (extra / "sources/formula.png").write_bytes(b"existing-formula-bytes")
    (extra / "checks/first").mkdir(parents=True)
    (extra / "checks/first/page.png").write_bytes(b"original-page-image")
    first = "---\ntitle: 测试原著甲\nauthors: [原作者]\nedition: 采用版本\npublisher: 已知出版社\n---\n# 原著甲\n\n## 原始章节\n\n原著的完整自然段。\n\n![原公式](../sources/formula.png)\n\n[对照原件](../checks/first/page.png)\n"
    (works / "first.md").write_bytes(first.replace("\n", "\r\n").encode("utf-8-sig"))
    (works / "second.md").write_text("---\ntitle: 测试原著乙\nauthors: [合著者]\nedition: 另一版本\n---\n# 原著乙\n\n第二份原文。\n", encoding="utf-8")
    (works / "not-selected.md").write_text("不应导出的材料", encoding="utf-8")
    (corpus / "index.db").write_bytes(b"do not export app index")
    (corpus / "user.db").write_bytes(b"do not export user data")
    (corpus / "manifest.json").write_text(json.dumps({"works": [{"work": "first.md"}, {"work": "second.md"}]}), encoding="utf-8")
    return corpus, extra, tmp_path / "out"


def test_export_is_standalone_and_keeps_selected_original_bytes(materials):
    corpus, extra, out = materials
    result = export_skill(corpus, out, asset_roots=(extra,))
    assert result.work_count == 2 and result.asset_count == 2
    assert result.folder.name == "marxism-sources"
    for name in ("first.md", "second.md"):
        assert (result.folder / "references/works" / name).read_bytes() == (corpus / "works" / name).read_bytes()
    assert (result.folder / "references/sources/formula.png").read_bytes() == b"existing-formula-bytes"
    catalog = (result.folder / "references/catalog.md").read_text(encoding="utf-8")
    assert "测试原著甲" in catalog and "原作者" in catalog and "采用版本" in catalog
    assert "works/first.md" in catalog and "works/second.md" in catalog
    assert "not-selected" not in catalog
    expected = {"SKILL.md", "references/catalog.md", "references/reading-guide.md", "references/chapters.md", "references/works/first.md", "references/works/second.md", "references/sources/formula.png", "references/checks/first/page.png"}
    assert {p.relative_to(result.folder).as_posix() for p in result.folder.rglob("*") if p.is_file()} == expected
    with zipfile.ZipFile(result.archive) as archive:
        assert set(archive.namelist()) == {"marxism-sources/" + name for name in expected}
        for name in expected:
            assert archive.read("marxism-sources/" + name) == (result.folder / name).read_bytes()


def test_update_removes_old_works_and_unreferenced_attachments(materials):
    corpus, extra, out = materials
    first = export_skill(corpus, out, asset_roots=(extra,))
    (corpus / "manifest.json").write_text(json.dumps({"works": [{"work": "second.md"}]}), encoding="utf-8")
    updated = export_skill(corpus, out, asset_roots=(extra,))
    assert updated.folder == first.folder and updated.work_count == 1
    assert not (updated.folder / "references/works/first.md").exists()
    assert not (updated.folder / "references/sources/formula.png").exists()
    assert not (updated.folder / "references/checks/first/page.png").exists()
    assert "测试原著甲" not in (updated.folder / "references/catalog.md").read_text(encoding="utf-8")
    with zipfile.ZipFile(updated.archive) as archive:
        assert not any(name.endswith("first.md") or name.endswith("formula.png") for name in archive.namelist())


def test_missing_attachment_does_not_replace_previous_export(materials):
    corpus, extra, out = materials
    result = export_skill(corpus, out, asset_roots=(extra,))
    old_zip = hashlib.sha256(result.archive.read_bytes()).hexdigest()
    old_text = (result.folder / "references/works/first.md").read_bytes()
    (extra / "sources/formula.png").unlink()
    with pytest.raises(FileNotFoundError):
        export_skill(corpus, out, asset_roots=(extra,))
    assert hashlib.sha256(result.archive.read_bytes()).hexdigest() == old_zip
    assert (result.folder / "references/works/first.md").read_bytes() == old_text


def test_manifest_cannot_select_files_outside_materials(materials):
    corpus, extra, out = materials
    (corpus.parent / "private.md").write_text("not a selected source", encoding="utf-8")
    (corpus / "manifest.json").write_text(json.dumps({"works": [{"work": "../../private.md"}]}), encoding="utf-8")
    with pytest.raises(ValueError):
        export_skill(corpus, out, asset_roots=(extra,))
    assert not (out / "marxism-sources.zip").exists()


def test_export_cannot_write_inside_its_material_source(materials):
    corpus, extra, _out = materials
    before = (corpus / "works/first.md").read_bytes()
    with pytest.raises(ValueError):
        export_skill(corpus, corpus, asset_roots=(extra,))
    assert (corpus / "works/first.md").read_bytes() == before


def test_does_not_overwrite_an_unrecognized_skill_folder(materials):
    corpus, extra, out = materials
    target = out / "marxism-sources"
    target.mkdir(parents=True)
    (target / "personal.md").write_text("keep this", encoding="utf-8")
    with pytest.raises(FileExistsError):
        export_skill(corpus, out, asset_roots=(extra,))
    assert (target / "personal.md").read_text(encoding="utf-8") == "keep this"


def test_manifest_does_not_accept_absolute_material_paths(materials):
    corpus, extra, out = materials
    absolute = str((corpus / "works/second.md").resolve())
    (corpus / "manifest.json").write_text(json.dumps({"works": [{"work": absolute}]}), encoding="utf-8")
    with pytest.raises(ValueError):
        export_skill(corpus, out, asset_roots=(extra,))


def test_catalog_links_work_for_names_with_spaces(materials):
    from urllib.parse import unquote
    corpus, extra, out = materials
    named = corpus / "works/书 名.md"
    (corpus / "works/second.md").rename(named)
    (corpus / "manifest.json").write_text(json.dumps({"works": [{"work": named.name}]}), encoding="utf-8")
    result = export_skill(corpus, out, asset_roots=(extra,))
    catalog = (result.folder / "references/catalog.md").read_text(encoding="utf-8")
    import re
    link = re.search(r"\[读取\]\(([^)]+)\)", catalog)[1]
    assert " " not in link
    assert (result.folder / "references" / unquote(link)).is_file()


@pytest.fixture
def nested_materials(materials, tmp_path):
    corpus, extra, out = materials
    for author, old_name in (("marx", "first.md"), ("engels", "second.md")):
        author_dir = corpus / "works" / author
        author_dir.mkdir()
        old = corpus / "works" / old_name
        text = old.read_text(encoding="utf-8-sig")
        text = text.replace("../sources/formula.png", "../../sources/公式 图.png")
        text = text.replace("../checks/first/page.png", "../../checks/first/校对 页.png")
        (author_dir / "same.md").write_text(text, encoding="utf-8")
    (extra / "sources/formula.png").rename(extra / "sources/公式 图.png")
    (extra / "checks/first/page.png").rename(extra / "checks/first/校对 页.png")
    (corpus / "manifest.json").write_text(json.dumps({"works": [
        {"work": "marx/same.md"}, {"work": "engels/same.md"}
    ]}), encoding="utf-8")
    return corpus, extra, out


def test_nested_authors_keep_distinct_names_and_readable_chinese_attachments(nested_materials):
    corpus, extra, out = nested_materials
    result = export_skill(corpus, out, asset_roots=(extra,))
    assert (result.folder / "references/works/marx/same.md").read_bytes() == (corpus / "works/marx/same.md").read_bytes()
    assert (result.folder / "references/works/engels/same.md").read_bytes() == (corpus / "works/engels/same.md").read_bytes()
    assert not (result.folder / "references/works/same.md").exists()
    author = result.folder / "references/works/marx"
    assert (author / "../../sources/公式 图.png").read_bytes() == b"existing-formula-bytes"
    assert (author / "../../checks/first/校对 页.png").read_bytes() == b"original-page-image"


def test_export_includes_guide_with_links_to_selected_author_and_chapter(nested_materials, tmp_path):
    corpus, extra, out = nested_materials
    guide = tmp_path / "chapter-guide.md"
    guide.write_text("# 导读\n\n[章节](works/marx/same.md#原始章节)\n[合著](works/engels/same.md#原著乙)\n", encoding="utf-8")
    result = export_skill(corpus, out, asset_roots=(extra,), reading_guide=guide)
    assert (result.folder / "references/reading-guide.md").read_bytes() == guide.read_bytes()
    with zipfile.ZipFile(result.archive) as archive:
        assert archive.read("marxism-sources/references/reading-guide.md") == guide.read_bytes()
    assert not (result.folder / "references/works/not-selected.md").exists()


@pytest.mark.parametrize("link", [
    "works/not-selected.md", "works/marx/missing.md", "works/marx/same.md#不存在的章节"
])
def test_invalid_guide_keeps_previous_export_without_copying_unselected_work(nested_materials, tmp_path, link):
    corpus, extra, out = nested_materials
    previous = export_skill(corpus, out, asset_roots=(extra,))
    old_zip = previous.archive.read_bytes()
    old_guide = (previous.folder / "references/reading-guide.md").read_bytes()
    guide = tmp_path / "invalid-guide.md"
    guide.write_text(f"# 导读\n\n[原著]({link})\n", encoding="utf-8")
    with pytest.raises(ValueError, match="(?i)(guide|chapter|heading|selection)"):
        export_skill(corpus, out, asset_roots=(extra,), reading_guide=guide)
    assert previous.archive.read_bytes() == old_zip
    assert (previous.folder / "references/reading-guide.md").read_bytes() == old_guide
    assert not (previous.folder / "references/works/not-selected.md").exists()


def test_export_includes_html_images_in_original_tables(materials):
    corpus, extra, out = materials
    image = extra / "sources/brace.png"
    image.write_bytes(b"original-brace-image")
    work = corpus / "works/first.md"
    with work.open("a", encoding="utf-8") as stream:
        stream.write('\n<table><tr><td><img src="../sources/brace.png" alt="value-form brace" /></td></tr></table>\n')
    result = export_skill(corpus, out, asset_roots=(extra,))
    assert (result.folder / "references/sources/brace.png").read_bytes() == image.read_bytes()
    assert (result.folder / "references/works/first.md").read_bytes() == work.read_bytes()


def test_missing_html_image_does_not_replace_previous_export(materials):
    corpus, extra, out = materials
    result = export_skill(corpus, out, asset_roots=(extra,))
    previous = (result.folder / "references/works/first.md").read_bytes()
    with (corpus / "works/first.md").open("a", encoding="utf-8") as stream:
        stream.write('\n<details><summary>source page</summary><img src="../sources/missing.png" /></details>\n')
    with pytest.raises(FileNotFoundError):
        export_skill(corpus, out, asset_roots=(extra,))
    assert (result.folder / "references/works/first.md").read_bytes() == previous


def test_chapter_navigation_uses_original_lf_lines_and_keeps_full_ancestry(materials):
    corpus, extra, out = materials
    work = corpus / "works/first.md"
    header = work.read_bytes().decode("utf-8-sig").split("# 原著甲")[0]
    # CRCRLF occurs in real sources: line numbers must agree with rg, not splitlines().
    body = "# 原著甲\n## 正文\n### 第一章\n正文。\n```md\n## 不是章名\n```\n<h3>第二章\n<em>补充</em>[<sup>[1]</sup>](https://example.org/note)</h3>\n第二章正文。\n## 卷末注释\n### 第一章\n注释。\n"
    raw = (header + body.replace("\n", "\r\r\n")).encode("utf-8-sig")
    work.write_bytes(raw)
    result = export_skill(corpus, out, asset_roots=(extra,))
    chapters = (result.folder / "references/chapters.md").read_text(encoding="utf-8")
    assert "原著甲 > 正文 > 第一章 | 9–13" in chapters
    assert "原著甲 > 正文 > 第二章 补充[1] | 14–16" in chapters
    assert "原著甲 > 卷末注释 > 第一章 | 18–19" in chapters
    assert "不是章名" not in chapters
    assert "https://example.org/note" not in chapters
    assert (result.folder / "references/works/first.md").read_bytes() == raw
    # A new export derives ranges again rather than maintaining a stale manual directory.
    work.write_bytes(raw.replace("正文。".encode(), "新增。\n正文。".encode(), 1))
    updated = export_skill(corpus, out, asset_roots=(extra,))
    assert "原著甲 > 正文 > 第二章 补充[1] | 15–17" in (updated.folder / "references/chapters.md").read_text(encoding="utf-8")


def test_chapter_navigation_links_distinguish_authors_and_encoded_paths(nested_materials):
    from tools.export_knowledge_skill import _validate_guide
    corpus, extra, out = nested_materials
    named = corpus / "works/engels/书 名.md"
    (corpus / "works/engels/same.md").rename(named)
    (corpus / "manifest.json").write_text(json.dumps({"works": [
        {"work": "marx/same.md"}, {"work": "engels/书 名.md"}
    ]}), encoding="utf-8")
    result = export_skill(corpus, out, asset_roots=(extra,))
    refs = result.folder / "references"
    catalog = (refs / "catalog.md").read_text(encoding="utf-8")
    assert catalog.count("[章目](chapters.md#") == 2
    _validate_guide(refs, catalog)
    chapters = (refs / "chapters.md").read_text(encoding="utf-8")
    assert "works/marx/same.md" in chapters and "works/engels/书 名.md" in chapters
    _validate_guide(refs, chapters)


def test_work_without_headings_has_a_generated_full_text_range(materials):
    corpus, extra, out = materials
    work = corpus / "works/second.md"
    work.write_bytes(work.read_bytes().replace(b"# " + "原著乙".encode(), "没有原文章名的短篇".encode()))
    result = export_skill(corpus, out, asset_roots=(extra,))
    chapters = (result.folder / "references/chapters.md").read_text(encoding="utf-8")
    assert "全文（无原文章名） | 6–8" in chapters
