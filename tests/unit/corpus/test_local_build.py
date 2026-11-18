"""Compile a pinned original-source Skill without a private collection."""
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess

import pytest
import yaml

from mind_spark.corpus.work_document import load_work_document
from mind_spark.retrieval.search import SearchSession


def _git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


@pytest.fixture
def source_skill(tmp_path):
    repo = tmp_path / "app"
    repo.mkdir()
    source = tmp_path / "marxism-skill"
    refs = source / "marxism-skill/references"
    for author, body in (("marx", "剩余价值来自剩余劳动。"), ("engels", "自然辩证法讨论自然和运动。")):
        path = refs / "works" / author / "same.md"
        path.parent.mkdir(parents=True)
        metadata = dict(title=f"{author}原著", authors=[author], edition="测试版", publisher="出版社",
                        dates={"written": "1848"}, text_status="已复核", source="https://example.test/original",
                        source_file="originals/" + "a" * 64 + ".pdf", source_sha256="a" * 64, checked_on="2026-11-10")
        path.write_bytes(("---\r\n" + yaml.safe_dump(metadata, allow_unicode=True).replace("\n", "\r\n") +
                          "---\r\n# 正文\r\n\r\n" + body +
                          "\r\n\r\n![公式](../../sources/公式 图.png)\r\n\r\n<img src=\"../../checks/校对 页.png\">\r\n").encode("utf-8-sig"))
    for name, content in (("sources/公式 图.png", b"formula"), ("checks/校对 页.png", b"checked page")):
        path = refs / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    (refs / "expression-guide.md").write_bytes("共同表达，指导独有词。\r\n".encode("utf-8"))
    (refs / "overview.md").write_bytes("马克思主义介绍，导航独有词。\n".encode("utf-8"))
    _git(source, "init", "-b", "main")
    _git(source, "config", "core.autocrlf", "false")
    _git(source, "add", ".")
    _git(source, "-c", "user.name=Test", "-c", "user.email=test@example.test", "commit", "-qm", "source")
    return repo, source / "marxism-skill", _git(source, "rev-parse", "HEAD")


def _build(source_skill):
    from tools.build_local_corpus import build_local_corpus
    repo, source, revision = source_skill
    return build_local_corpus(repo, skill_directory=source, source_revision=revision)


def test_pinned_skill_builds_without_collection_and_preserves_authors_and_search(source_skill):
    repo, source, revision = source_skill
    target = _build(source_skill)
    assert target.is_relative_to(repo / ".tmp/corpus-builds")
    assert not (repo / "corpus-collection").exists()
    manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["source"]["revision"] == revision
    assert {row["work"] for row in manifest["works"]} == {"marx/same.md", "engels/same.md"}
    with sqlite3.connect(target / "index.db") as db:
        assert db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        assert db.execute("SELECT COUNT(DISTINCT work_path) FROM fragments").fetchone()[0] == 2
    response = SearchSession(target / "index.db").search("剩余价值")
    assert response.fragments and response.fragments[0].title == "marx原著"
    assert "剩余劳动" in response.fragments[0].text


def test_compilation_preserves_body_and_metadata_except_local_snapshot_references(source_skill):
    _repo, source, _revision = source_skill
    raw = (source / "references/works/marx/same.md").read_bytes()
    target = _build(source_skill)
    compiled = (target / "works/marx/same.md").read_bytes()
    before = yaml.safe_load(raw.decode("utf-8-sig").split("---", 2)[1])
    after = yaml.safe_load(compiled.decode("utf-8-sig").split("---", 2)[1])
    assert {k: v for k, v in before.items() if k not in {"source_file", "source_sha256"}} == {
        k: v for k, v in after.items() if k not in {"source_file", "source_sha256"}}
    assert raw.split(b"---", 2)[2] == compiled.split(b"---", 2)[2]
    assert compiled.startswith(b"\xef\xbb\xbf")
    doc = load_work_document(target / "works/marx/same.md", target)
    assert doc.metadata.source_sha256 == sha256(raw).hexdigest()
    assert (target / doc.metadata.source_file).read_bytes() == raw
    assert (source / "references/works/marx/same.md").read_bytes() == raw


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("bom", [b"", b"\xef\xbb\xbf"])
@pytest.mark.parametrize("retain_description", [False, True])
def test_slim_header_compiles_to_valid_local_document_without_changing_body(
    tmp_path, newline, bom, retain_description,
):
    from tools.build_local_corpus import _compile_metadata

    metadata = dict(title="手稿", authors=["马克思"], edition="测试版", dates={"written": "1844"},
                    source="https://example.test/manuscript")
    if retain_description:
        metadata.update(text_status="未完成手稿", checked_on="2026-11-10", check_notes="沿用来源记录")
    body = ("# 正文" + newline + newline + "原著段落。  " + newline + "第二行。末尾无换行").encode("utf-8")
    raw = bom + ("---" + newline + yaml.safe_dump(metadata, allow_unicode=True).replace("\n", newline) +
                 "---" + newline).encode("utf-8") + body
    digest = sha256(raw).hexdigest()
    before_import = date.today().isoformat()

    compiled, returned_body, returned_metadata = _compile_metadata(raw, digest)

    assert compiled.split(b"---", 2)[2] == raw.split(b"---", 2)[2]
    assert compiled.startswith(b"\xef\xbb\xbf") == bool(bom)
    assert returned_body.encode("utf-8") == body
    assert returned_metadata["source"] == metadata["source"]
    (tmp_path / "originals").mkdir()
    (tmp_path / "originals" / f"{digest}.md").write_bytes(raw)
    work = tmp_path / "works/manuscript.md"
    work.parent.mkdir()
    work.write_bytes(compiled)
    document = load_work_document(work, tmp_path)
    assert document.metadata.source_file == f"originals/{digest}.md"
    assert document.metadata.source_sha256 == digest
    assert document.metadata.source == metadata["source"]
    if retain_description:
        assert document.metadata.text_status == "未完成手稿"
        assert document.metadata.checked_on == "2026-11-10"
        assert document.metadata.check_notes == "沿用来源记录"
    else:
        assert document.metadata.text_status == "原著文本"
        assert before_import <= document.metadata.checked_on <= date.today().isoformat()
        assert document.metadata.check_notes is None


def test_pinned_skill_build_accepts_slim_and_legacy_headers_together(source_skill):
    repo, source, _revision = source_skill
    work = source / "references/works/marx/same.md"
    raw = work.read_bytes()
    for field in ("source_file", "source_sha256", "checked_on", "check_notes", "text_status"):
        raw = b"".join(line for line in raw.splitlines(keepends=True) if not line.startswith(field.encode() + b":"))
    work.write_bytes(raw)
    _git(source.parent, "add", ".")
    _git(source.parent, "-c", "user.name=Test", "-c", "user.email=test@example.test", "commit", "-qm", "slim header")
    target = _build((repo, source, _git(source.parent, "rev-parse", "HEAD")))

    assert (target / "originals" / f"{sha256(raw).hexdigest()}.md").read_bytes() == raw
    assert load_work_document(target / "works/marx/same.md", target).metadata.text_status == "原著文本"
    assert load_work_document(target / "works/engels/same.md", target).metadata.text_status == "已复核"
    manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
    assert all(row["sources"] == ["https://example.test/original"] for row in manifest["works"])
    response = SearchSession(target / "index.db").search("剩余价值")
    assert response.fragments and "剩余劳动" in response.fragments[0].text


def test_build_keeps_chinese_and_html_attachments_at_original_relative_paths(source_skill):
    target = _build(source_skill)
    author = target / "works/marx"
    assert (author / "../../sources/公式 图.png").read_bytes() == b"formula"
    assert (author / "../../checks/校对 页.png").read_bytes() == b"checked page"


def test_wrong_pinned_revision_is_rejected_before_any_build(source_skill):
    from tools.build_local_corpus import build_local_corpus
    repo, source, _revision = source_skill
    with pytest.raises(ValueError, match="revision"):
        build_local_corpus(repo, skill_directory=source, source_revision="0" * 40)
    assert not (repo / ".tmp/corpus-builds").exists()


def test_uncommitted_material_change_is_rejected(source_skill):
    repo, source, _revision = source_skill
    (source / "references/works/marx/same.md").write_bytes(b"changed")
    with pytest.raises(ValueError, match="uncommitted"):
        _build(source_skill)
    assert not (repo / ".tmp/corpus-builds").exists()


def test_missing_attachment_does_not_fall_back_to_previous_app_package(source_skill):
    repo, source, _revision = source_skill
    missing = source / "references/sources/公式 图.png"
    missing.unlink()
    old = repo / "corpus-package/sources/公式 图.png"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"unrelated old asset")
    git_root = source.parent
    _git(git_root, "add", ".")
    _git(git_root, "-c", "user.name=Test", "-c", "user.email=test@example.test", "commit", "-qm", "missing")
    new_revision = _git(git_root, "rev-parse", "HEAD")
    with pytest.raises(FileNotFoundError, match="Missing attachment"):
        from tools.build_local_corpus import build_local_corpus
        build_local_corpus(repo, skill_directory=source, source_revision=new_revision)


def test_untracked_material_is_rejected_as_not_part_of_pinned_snapshot(source_skill):
    _repo, source, _revision = source_skill
    (source / "references/works/marx/new.md").write_text("not committed", encoding="utf-8")
    with pytest.raises(ValueError, match="uncommitted"):
        _build(source_skill)


def test_configured_revision_is_used_when_caller_does_not_override_it(source_skill):
    from tools.build_local_corpus import build_local_corpus
    repo, source, revision = source_skill
    (repo / "pyproject.toml").write_text('[tool.mind-spark.corpus]\nrevision = "' + revision + '"\n', encoding="utf-8")
    target = build_local_corpus(repo, skill_directory=source)
    assert json.loads((target / "manifest.json").read_text(encoding="utf-8"))["source"]["revision"] == revision


def test_ignored_extra_markdown_does_not_enter_a_pinned_snapshot(source_skill):
    from tools.build_local_corpus import build_local_corpus
    repo, source, _revision = source_skill
    root = source.parent
    (root / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
    _git(root, "add", ".gitignore")
    _git(root, "-c", "user.name=Test", "-c", "user.email=test@example.test", "commit", "-qm", "ignore cache")
    revision = _git(root, "rev-parse", "HEAD")
    extra = source / "references/works/__pycache__/hidden.md"
    extra.parent.mkdir()
    extra.write_bytes((source / "references/works/marx/same.md").read_bytes())
    assert not _git(root, "status", "--porcelain", "--untracked-files=all")
    target = build_local_corpus(repo, skill_directory=source, source_revision=revision)
    manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
    assert {row["work"] for row in manifest["works"]} == {"engels/same.md", "marx/same.md"}


def test_ignored_attachment_cannot_be_used_as_a_committed_source(source_skill):
    from tools.build_local_corpus import build_local_corpus
    repo, source, _revision = source_skill
    root = source.parent
    (root / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
    extra = source / "references/checks/__pycache__/hidden.png"
    extra.parent.mkdir()
    extra.write_bytes(b"not part of pinned Git revision")
    work = source / "references/works/marx/same.md"
    work.write_bytes(work.read_bytes() + b"\n![extra](../../checks/__pycache__/hidden.png)\n")
    _git(root, "add", ".")
    _git(root, "-c", "user.name=Test", "-c", "user.email=test@example.test", "commit", "-qm", "reference ignored asset")
    revision = _git(root, "rev-parse", "HEAD")
    assert not _git(root, "status", "--porcelain", "--untracked-files=all")
    with pytest.raises(ValueError, match="not in pinned Git snapshot"):
        build_local_corpus(repo, skill_directory=source, source_revision=revision)

@pytest.mark.parametrize("layout", ["nested", "root"])
def test_default_skill_directory_supports_both_layouts_with_correct_source_paths(source_skill, layout):
    from tools.build_local_corpus import build_local_corpus
    repo, source, revision = source_skill
    git_root = source.parent
    if layout == "root":
        (source / "references").rename(git_root / "references")
        source.rmdir()
        (git_root / "SKILL.md").write_text("---\nname: marxism-skill\ndescription: Read originals\n---\n", encoding="utf-8")
        _git(git_root, "add", "-A")
        _git(git_root, "-c", "user.name=Test", "-c", "user.email=test@example.test", "commit", "-qm", "root skill")
        revision = _git(git_root, "rev-parse", "HEAD")
    target = build_local_corpus(repo, source_revision=revision)
    manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
    prefix = Path("references") if layout == "root" else Path("marxism-skill/references")
    assert {row["source_path"] for row in manifest["works"]} == {
        (prefix / "works/marx/same.md").as_posix(),
        (prefix / "works/engels/same.md").as_posix(),
    }
    assert manifest["source"]["revision"] == revision
    response = SearchSession(target / "index.db").search("剩余价值")
    assert response.fragments and "剩余劳动" in response.fragments[0].text


def test_guides_are_copied_from_the_same_snapshot_without_becoming_search_material(source_skill):
    _repo, source, revision = source_skill
    target = _build(source_skill)
    assert (target / "guides/expression-guide.md").read_bytes() == (source / "references/expression-guide.md").read_bytes()
    assert (target / "guides/marxism/overview.md").read_bytes() == (source / "references/overview.md").read_bytes()
    assert not SearchSession(target / "index.db").search("指导独有词 导航独有词").fragments
    assert json.loads((target / "manifest.json").read_text(encoding="utf-8"))["source"]["revision"] == revision


@pytest.mark.parametrize("problem", ["missing", "empty", "ignored"])
def test_invalid_guide_cannot_produce_a_candidate_package(source_skill, problem):
    from tools.build_local_corpus import build_local_corpus
    repo, source, _revision = source_skill
    path = source / "references/overview.md"
    git_root = source.parent
    if problem == "missing":
        path.unlink()
    elif problem == "empty":
        path.write_bytes(b" ")
    else:
        relative = path.relative_to(git_root).as_posix()
        _git(git_root, "rm", "--cached", "--", relative)
        (git_root / ".gitignore").write_text(relative + "\n", encoding="utf-8")
    _git(git_root, "add", "-A")
    _git(git_root, "-c", "user.name=Test", "-c", "user.email=test@example.test", "commit", "-qm", "guide fixture")
    revision = _git(git_root, "rev-parse", "HEAD")
    with pytest.raises((ValueError, FileNotFoundError), match="overview.md"):
        build_local_corpus(repo, skill_directory=source, source_revision=revision)
    assert not (repo / ".tmp/corpus-builds").exists()
