"""Compile a fixed Git revision of the original-source Skill for Mind Spark.

The output is a new directory under .tmp, never an installed corpus replacement.
Originals are complete Markdown compiler-input snapshots, not downloaded PDFs.
"""
from __future__ import annotations

import argparse
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
import tomllib

import yaml

from mind_spark.corpus.indexing import build_index
from mind_spark.retrieval.search import SearchSession

if __package__:
    from .corpus_assets import collect_assets
else:
    from corpus_assets import collect_assets

REPO = Path(__file__).resolve().parents[1]
HEADER = re.compile(br"\A(?:\xef\xbb\xbf)?---\r?\n.*?\r?\n---[ \t]*(?:\r?\n|$)", re.S)


def _git(directory: Path, *arguments: str) -> str:
    result = subprocess.run(["git", "-C", str(directory), *arguments], capture_output=True, text=True, encoding="utf-8")
    if result.returncode:
        raise ValueError("Cannot read Skill Git revision: " + result.stderr.strip())
    return result.stdout.strip()


def _source_revision(repo: Path, skill: Path, expected: str | None) -> str:
    if expected is None:
        config = tomllib.loads((repo / "pyproject.toml").read_text(encoding="utf-8"))
        expected = config.get("tool", {}).get("mind-spark", {}).get("corpus", {}).get("revision")
    actual = _git(skill, "rev-parse", "HEAD")
    if not expected or expected != actual:
        raise ValueError(f"Skill revision differs: expected {expected!r}, checkout is {actual}")
    root = Path(_git(skill, "rev-parse", "--show-toplevel")).resolve()
    relative = skill.relative_to(root).as_posix()
    if _git(root, "status", "--porcelain", "--untracked-files=all", "--", relative):
        raise ValueError("Skill materials have uncommitted changes; commit them before compiling")
    return actual


def _compile_metadata(raw: bytes, digest: str) -> tuple[bytes, str, dict]:
    header = HEADER.match(raw)
    if not header:
        raise ValueError("Skill work is missing its YAML header")
    block = header[0]
    text = block.decode("utf-8-sig")
    metadata = yaml.safe_load(text.split("---", 2)[1])
    if not isinstance(metadata, dict):
        raise ValueError("Skill work YAML header must be a mapping")
    local_fields = {"source_file": f"originals/{digest}.md", "source_sha256": digest}
    if "text_status" not in metadata:
        local_fields["text_status"] = "原著文本"
    if "checked_on" not in metadata:
        # For slim Skill headers this is the local structure-check/import date,
        # not a claim about when the historical source was reviewed.
        local_fields["checked_on"] = date.today().isoformat()
    newline = b"\r\n" if block.split(b"\n", 1)[0].endswith(b"\r") else b"\n"
    additions = []
    for field, value in local_fields.items():
        key = field.encode("ascii")
        line = key + b": " + value.encode("utf-8")
        block, count = re.subn(br"(?m)^" + key + br":[^\r\n]*", line, block)
        if count == 0 and field not in metadata:
            additions.append(line + newline)
        elif count != 1:
            raise ValueError(f"Skill work needs one {field} field")
        metadata[field] = value
    closing = block.rfind(b"\n---") + 1
    block = block[:closing] + b"".join(additions) + block[closing:]
    # Byte edits preserve every other field, BOM, newline and original body.
    return block + raw[header.end():], raw[header.end():].decode("utf-8"), metadata


def _default_skill_directory(repo: Path) -> Path:
    source = Path(repo).parent / "marxism-skill"
    if (source / "SKILL.md").is_file() and (source / "references").is_dir():
        return source
    return source / "marxism-skill"


def build_local_corpus(repo: Path = REPO, *, skill_directory: Path | None = None,
                       source_revision: str | None = None) -> Path:
    repo = Path(repo).resolve()
    skill = Path(skill_directory if skill_directory is not None else _default_skill_directory(repo)).resolve()
    revision = _source_revision(repo, skill, source_revision)
    source_prefix = skill.relative_to(Path(_git(skill, "rev-parse", "--show-toplevel")))
    references = skill / "references"
    tracked = {Path(name) for name in _git(skill, "ls-files", "-z", "--", "references").split("\0") if name}
    selected = sorted(skill / name for name in tracked
                      if name.is_relative_to(Path("references/works")) and name.suffix == ".md")
    if not selected:
        raise ValueError("No original-source Skill works were found")
    guides = []
    for source_name, output_name in (
        ("expression-guide.md", "guides/expression-guide.md"),
        ("overview.md", "guides/marxism/overview.md"),
    ):
        relative = Path("references") / source_name
        if relative not in tracked:
            raise ValueError(f"Guide is not in pinned Git snapshot: {relative}")
        raw = (references / source_name).read_bytes()
        if not raw.decode("utf-8-sig").strip():
            raise ValueError(f"Guide is empty: {relative}")
        guides.append((Path(output_name), raw))
    prepared = []
    digest_builder = sha256()
    for path in selected:
        relative = path.relative_to(references)
        if not path.resolve().is_relative_to((references / "works").resolve()):
            raise ValueError(f"Skill work escapes works/: {relative}")
        raw = path.read_bytes()
        digest = sha256(raw).hexdigest()
        compiled, body, metadata = _compile_metadata(raw, digest)
        prepared.append((relative, raw, compiled, body, metadata, digest))
        digest_builder.update(relative.as_posix().encode("utf-8") + b"\0" + raw)
    assets = collect_assets([(relative, body) for relative, _raw, _out, body, _meta, _digest in prepared], (references,))
    for relative in assets:
        if Path("references") / relative not in tracked:
            raise ValueError(f"Attachment is not in pinned Git snapshot: {relative}")
    build_root = repo / ".tmp/corpus-builds"
    build_root.mkdir(parents=True, exist_ok=True)
    target = Path(tempfile.mkdtemp(prefix="mindspark-corpus-", dir=build_root)) / "corpus-package"
    (target / "works").mkdir(parents=True)
    (target / "originals").mkdir()
    print("LOCAL_PACKAGE", target, flush=True)
    manifest = []
    for relative, raw, compiled, _body, meta, digest in prepared:
        (target / "originals" / f"{digest}.md").write_bytes(raw)
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(compiled)
        manifest.append({"work": relative.relative_to("works").as_posix(), "reviewed_sha256": digest,
                         "source_path": (source_prefix / "references" / relative).as_posix(),
                         "sources": [meta["source"]]})
    for relative, source in assets.items():
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
    for relative, raw in guides:
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(raw)
    result = build_index(target / "works", target / "index.db", target)
    with sqlite3.connect(target / "index.db") as db:
        assert db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        assert db.execute("SELECT COUNT(DISTINCT work_path) FROM fragments").fetchone()[0] == len(manifest)
        counts = [db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in ("fragments", "fragments_fts")]
        assert counts[1] >= counts[0] > 0
    source = {"repository": "https://github.com/rebelll-che/marxism-skill.git", "revision": revision,
              "materials_digest": digest_builder.hexdigest(), "originals": "complete Markdown compiler-input snapshots"}
    (target / "manifest.json").write_text(json.dumps({"works": manifest, "digest": result.corpus_digest, "source": source},
                                                     ensure_ascii=False, indent=2), encoding="utf-8")
    print("WORKS", len(manifest), "BLOCKS", counts[0], "PIECES", counts[1], flush=True)
    return target


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skill-directory", type=Path, default=_default_skill_directory(REPO))
    parser.add_argument("--source-revision", help="Exact committed Skill SHA; defaults to pyproject.toml")
    args = parser.parse_args(argv)
    target = build_local_corpus(skill_directory=args.skill_directory, source_revision=args.source_revision)
    for query in ("异化劳动", "剩余价值", "哥达纲领", "蒲鲁东 贫困"):
        response = SearchSession(target / "index.db").search(query)
        assert response.fragments
        assert len({f.fragment_id for f in response.fragments}) == len(response.fragments) <= 3
        print(query, [(f.title, len(f.text)) for f in response.fragments], flush=True)


if __name__ == "__main__":
    main()
