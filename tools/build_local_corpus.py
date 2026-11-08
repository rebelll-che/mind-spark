"""Build the currently selected reviewed works for local verification.

Run from the repository root with the project Python environment. The output
is staged in a temporary directory and does not replace any installed corpus.
"""
from pathlib import Path
import hashlib, json, shutil, tempfile, sqlite3
import yaml
from mind_spark.corpus.indexing import build_index
from mind_spark.retrieval.search import SearchSession

if __package__:
    from .corpus_assets import collect_assets
else:
    from corpus_assets import collect_assets

REPO = Path(__file__).resolve().parents[1]

def build_local_corpus(repo: Path = REPO) -> Path:
    """Build selected works beneath repo/.tmp, preserving their author paths."""
    repo = Path(repo).resolve()
    collection = repo / "corpus-collection"
    catalog = json.loads((collection / "catalog.json").read_text(encoding="utf-8"))
    selected = [w for w in catalog["works"] if w.get("use_for_retrieval")]
    assert selected, "No reviewed materials selected for retrieval"
    build_root = repo / ".tmp" / "corpus-builds"
    build_root.mkdir(parents=True, exist_ok=True)
    target = Path(tempfile.mkdtemp(prefix="mindspark-v020-corpus-", dir=build_root)) / "corpus-package"
    (target / "works").mkdir(parents=True)
    (target / "originals").mkdir()
    print("LOCAL_PACKAGE", target, flush=True)
    manifest = []
    documents = []
    for work in selected:
        path = (collection / work["path"]).resolve()
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if work.get("sha256") and digest != work["sha256"]:
            raise ValueError(f"Catalog hash differs: {path.name}")
        text = raw.decode("utf-8-sig")
        if text.startswith("---\n") or text.startswith("---\r\n"):
            opening, header, body = text.split("---", 2)
            metadata = yaml.safe_load(header) or {}
        else:
            metadata, body = {}, "\n\n" + text
        if "source_sha256" in metadata:
            relative = Path(metadata["source_file"])
            source = (collection / relative).resolve()
            if (relative.is_absolute() or ".." in relative.parts
                    or not source.is_relative_to(collection.resolve())
                    or not source.is_relative_to((collection / "originals").resolve())):
                raise ValueError(f"Source file must stay inside collection/originals: {relative}")
            if not source.is_file():
                raise FileNotFoundError(f"Canonical source missing: {collection / relative}")
            destination = target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
            output = raw
        else:
            # The reviewed Markdown is the local source artifact for the compiled edition.
            # Its catalog entry retains the original URL and per-component provenance.
            artifact = f"originals/{digest}.md"
            (target / artifact).write_bytes(raw)
            authors = metadata.get("authors") or work.get("authors") or [metadata.get("author") or work["author"]]
            if isinstance(authors, str):
                authors = [authors]
            sources = work.get("selected_sources") or []
            source = next((item for item in sources if isinstance(item, str) and item.startswith("https://")), work["path"])
            data = dict(title=metadata.get("title") or work["title"], authors=authors,
                        edition=metadata.get("edition") or work["edition"],
                        dates=metadata.get("dates") or {k: str(v) for k, v in {"written": work.get("writing_date"), "publication": work.get("publication_year") or metadata.get("publication_year")}.items() if v} or {"written": "未标明"},
                        text_status=metadata.get("text_status") or work["status"], source=source, source_file=artifact,
                        source_sha256=digest, checked_on=str(catalog["updated_at"])[:10])
            data.update({field: metadata[field] for field in ("publisher", "contributors", "translator", "check_notes") if field in metadata})
            output = ("---\n"+yaml.safe_dump(data,allow_unicode=True,sort_keys=False)+"---"+body).encode("utf-8")
        name = path.relative_to((collection / "works").resolve())
        destination = target / "works" / name
        if destination.exists():
            raise ValueError(f"Duplicate path: {name}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(output)
        documents.append((Path("works") / name, body))
        manifest.append({"work": name.as_posix(), "reviewed_sha256": digest, "catalog_path": work["path"],
                         "sources": work.get("selected_sources", [])})
    for relative, source in collect_assets(documents, (collection,)).items():
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
    result = build_index(target / "works", target / "index.db", target)
    with sqlite3.connect(target / "index.db") as db:
        assert db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        assert db.execute("SELECT COUNT(DISTINCT work_path) FROM fragments").fetchone()[0] == len(manifest)
        counts = [db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in ("fragments", "fragments_fts")]
        assert counts[1] >= counts[0] > 0
    (target / "manifest.json").write_text(json.dumps({"works": manifest, "digest": result.corpus_digest}, ensure_ascii=False, indent=2),encoding="utf-8")
    print("WORKS",len(manifest),"BLOCKS",counts[0],"PIECES",counts[1],flush=True)
    return target


def main():
    target = build_local_corpus()
    for query in ("异化劳动", "剩余价值", "哥达纲领", "蒲鲁东 贫困"):
        response = SearchSession(target / "index.db").search(query)
        assert response.fragments
        assert len({f.fragment_id for f in response.fragments}) == len(response.fragments) <= 3
        assert all("index_piece_id" not in f.to_tool_dict() for f in response.fragments)
        print(query, [(f.title, len(f.text)) for f in response.fragments], flush=True)


if __name__ == "__main__":
    main()
