"""Export only selected original sources, with usable local references."""
import hashlib
import json
from pathlib import Path
import zipfile

import pytest

from tools.export_knowledge_skill import export_skill


@pytest.fixture
def materials(tmp_path):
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
    expected = {"SKILL.md", "references/catalog.md", "references/works/first.md", "references/works/second.md", "references/sources/formula.png", "references/checks/first/page.png"}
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
