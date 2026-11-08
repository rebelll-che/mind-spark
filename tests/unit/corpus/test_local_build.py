"""Author directories survive the collection-to-index build with their attachments."""
from hashlib import sha256
import json
import sqlite3

import pytest
import yaml

from mind_spark.corpus.work_document import load_work_document
from mind_spark.retrieval.search import SearchSession


def _collection(tmp_path):
    repo = tmp_path / "repo"
    collection = repo / "corpus-collection"
    entries = []
    for author, body in (("marx", "剩余价值来自剩余劳动。"), ("engels", "自然辩证法讨论自然和运动。")):
        path = collection / "works" / author / "same.md"
        path.parent.mkdir(parents=True)
        path.write_text(
            f"---\ntitle: {author}原著\nauthors: [{author}]\nedition: 测试版\n---\n"
            f"# 正文\n\n{body}\n\n![公式](../../sources/公式 图.png)\n\n[校对](../../checks/校对 页.png)\n",
            encoding="utf-8",
        )
        entries.append({"path": f"works/{author}/same.md", "title": f"{author}原著", "author": author,
                        "edition": "测试版", "status": "已复核", "writing_date": "1848",
                        "use_for_retrieval": True, "sha256": sha256(path.read_bytes()).hexdigest()})
    for name, content in (("sources/公式 图.png", b"formula"), ("checks/校对 页.png", b"checked page")):
        path = collection / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    (collection / "catalog.json").write_text(json.dumps({"updated_at": "2026-11-08", "works": entries}), encoding="utf-8")
    return repo


def test_build_keeps_same_names_under_authors_and_existing_search_reads_nested_paths(tmp_path):
    from tools import build_local_corpus as builder

    repo = _collection(tmp_path)
    target = builder.build_local_corpus(repo)

    assert target.is_relative_to(repo / ".tmp" / "corpus-builds")
    manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
    assert [entry["work"] for entry in manifest["works"]] == ["marx/same.md", "engels/same.md"]
    assert not (target / "works/same.md").exists()
    with sqlite3.connect(target / "index.db") as db:
        assert {row[0] for row in db.execute("SELECT DISTINCT work_path FROM fragments")} == {"marx/same.md", "engels/same.md"}
        assert db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    document = load_work_document(target / "works/marx/same.md", target)
    assert document.metadata.authors == ("marx",)
    assert (target / document.metadata.source_file).is_file()
    response = SearchSession(target / "index.db").search("剩余价值")
    assert response.fragments and response.fragments[0].title == "marx原著"
    assert "剩余劳动" in response.fragments[0].text


def test_build_carries_chinese_attachments_at_the_locations_in_nested_body(tmp_path):
    from tools import build_local_corpus as builder

    target = builder.build_local_corpus(_collection(tmp_path))
    author = target / "works/marx"
    assert (author / "../../sources/公式 图.png").read_bytes() == b"formula"
    assert (author / "../../checks/校对 页.png").read_bytes() == b"checked page"



def _collection_with_original(tmp_path, relative=None):
    repo = _collection(tmp_path)
    collection = repo / "corpus-collection"
    path = collection / "works/marx/same.md"
    _opening, header, body = path.read_text(encoding="utf-8").split("---", 2)
    metadata = yaml.safe_load(header)
    original = b"canonical original PDF bytes"
    relative = relative or f"originals/volume-1/{sha256(original).hexdigest()}.pdf"
    metadata.update(source_file=relative, source_sha256=sha256(original).hexdigest(),
                    source="https://example.test/original", dates={"written": "1848"},
                    text_status="已复核", checked_on="2026-11-08")
    path.write_text("---\n" + yaml.safe_dump(metadata, allow_unicode=True) + "---" + body, encoding="utf-8")
    catalog = json.loads((collection / "catalog.json").read_text(encoding="utf-8"))
    catalog["works"][0]["sha256"] = sha256(path.read_bytes()).hexdigest()
    (collection / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
    return repo, original, relative


@pytest.mark.parametrize("fallback", ["corpus-package/originals/volume-1", "corpus-collection/other"])
def test_build_requires_exact_collection_original_even_when_old_package_or_same_name_exists(tmp_path, fallback):
    from tools import build_local_corpus as builder

    repo, original, relative = _collection_with_original(tmp_path)
    old = repo / fallback / (sha256(original).hexdigest() + ".pdf")
    old.parent.mkdir(parents=True)
    old.write_bytes(original)
    with pytest.raises(FileNotFoundError, match="Canonical source missing"):
        builder.build_local_corpus(repo)


def test_build_uses_exact_collection_original_without_any_generated_package(tmp_path):
    from tools import build_local_corpus as builder

    repo, original, relative = _collection_with_original(tmp_path)
    source = repo / "corpus-collection" / relative
    source.parent.mkdir(parents=True)
    source.write_bytes(original)
    assert not (repo / "corpus-package").exists()
    target = builder.build_local_corpus(repo)
    document = load_work_document(target / "works/marx/same.md", target)
    assert document.metadata.source_file == relative
    assert (target / document.metadata.source_file).read_bytes() == original
    assert (target / "works/marx/same.md").read_bytes() == (repo / "corpus-collection/works/marx/same.md").read_bytes()


def test_build_rejects_original_paths_outside_collection_originals(tmp_path):
    from tools import build_local_corpus as builder

    repo, original, _relative = _collection_with_original(tmp_path, "../private.pdf")
    (repo / "private.pdf").write_bytes(original)
    with pytest.raises(ValueError, match="Source file must stay inside collection/originals"):
        builder.build_local_corpus(repo)


def test_build_does_not_fill_missing_collection_attachment_from_generated_package(tmp_path):
    from tools import build_local_corpus as builder

    repo = _collection(tmp_path)
    attachment = repo / "corpus-collection/sources/公式 图.png"
    old = repo / "corpus-package/sources/公式 图.png"
    old.parent.mkdir(parents=True)
    old.write_bytes(attachment.read_bytes())
    attachment.unlink()
    with pytest.raises(FileNotFoundError, match="Missing attachment"):
        builder.build_local_corpus(repo)
