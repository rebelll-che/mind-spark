"""Build a standalone original-source Skill; no model or retrieval dependency."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import posixpath
import re
import shutil
import tempfile
from urllib.parse import quote, unquote, urlsplit
import zipfile

import yaml

REPO = Path(__file__).resolve().parents[1]
NAME = "marxism-sources"
TEMPLATE = REPO / "skills" / NAME / "SKILL.md"
CATALOG_HEADER = "# 原著材料目录"
FRONTMATTER = re.compile(r"\A---\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)", re.S)
LINK = re.compile(r"!?\[[^\]\r\n]*\]\(([^)\r\n]+)\)")


@dataclass(frozen=True)
class ExportResult:
    folder: Path
    archive: Path
    work_count: int
    asset_count: int


def _read_metadata(raw: bytes, path: Path):
    text = raw.decode("utf-8-sig")
    match = FRONTMATTER.match(text)
    if match is None:
        raise ValueError(f"Material has no YAML header: {path}")
    metadata = yaml.safe_load(match[1])
    if not isinstance(metadata, dict) or not all(metadata.get(key) for key in ("title", "authors", "edition")):
        raise ValueError(f"Material needs title, authors and edition: {path}")
    return metadata, text[match.end():]


def _cell(value):
    if isinstance(value, list):
        value = "、".join(str(item) for item in value)
    return str(value).replace("|", "\\|").replace("\n", " ")


def export_skill(corpus_package: Path, output_directory: Path, *, asset_roots=()) -> ExportResult:
    corpus = Path(corpus_package).resolve()
    output = Path(output_directory).resolve()
    destination = output / NAME
    archive_path = output / (NAME + ".zip")
    # A maintainer export must never replace the material source or its template.
    if output.is_relative_to(corpus) or corpus.is_relative_to(destination) or TEMPLATE.is_relative_to(destination):
        raise ValueError("Export output overlaps the source materials or Skill template")
    if destination.is_symlink():
        raise ValueError("The generated Skill directory cannot be a symbolic link")
    if destination.exists():
        catalog = destination / "references/catalog.md"
        if not catalog.is_file() or not catalog.read_text(encoding="utf-8").startswith(CATALOG_HEADER + "\n\n自动生成"):
            raise FileExistsError(f"Not a recognized generated Skill: {destination}")
    elif archive_path.exists():
        raise FileExistsError(f"Archive already exists without its generated Skill directory: {archive_path}")
    entries = json.loads((corpus / "manifest.json").read_text(encoding="utf-8"))["works"]
    if not entries:
        raise ValueError("There are no selected materials to export")
    selected = []
    seen = set()
    for entry in entries:
        work_name = Path(entry["work"])
        if work_name.is_absolute() or ".." in work_name.parts:
            raise ValueError(f"Material path must stay relative to works/: {entry['work']}")
        relative = Path("works") / work_name
        source = (corpus / relative).resolve()
        if not source.is_relative_to(corpus / "works") or source.suffix.lower() != ".md" or source in seen:
            raise ValueError(f"Invalid or duplicate selected material: {entry['work']}")
        seen.add(source)
        raw = source.read_bytes()
        metadata, body = _read_metadata(raw, source)
        selected.append((relative, raw, metadata, body))
    selected_paths = {relative.as_posix() for relative, *_ in selected}
    roots = (corpus, *(Path(root).resolve() for root in asset_roots))
    assets = {}
    for relative, _raw, _meta, body in selected:
        for link in LINK.findall(body):
            parsed = urlsplit(link.strip().strip("<>"))
            if parsed.scheme or parsed.netloc or not parsed.path:
                continue
            path = Path(posixpath.normpath((relative.parent / unquote(parsed.path).replace("\\", "/")).as_posix()))
            # Bare expressions such as [x](b) in mathematical text are not files.
            if not path.suffix:
                continue
            if path.is_absolute() or ".." in path.parts:
                raise ValueError(f"Attachment escapes material directory: {link}")
            if path.parts[0] == "works":
                if path.as_posix() not in selected_paths:
                    raise ValueError(f"Link points to a work outside the selection: {link}")
                continue
            found = next((root / path for root in roots if (root / path).is_file() and (root / path).resolve().is_relative_to(root)), None)
            if found is None:
                raise FileNotFoundError(f"Missing attachment in {relative}: {link}")
            assets[path] = found
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".knowledge-skill-", dir=output) as staging:
        stage = Path(staging)
        bundle = stage / NAME
        works = bundle / "references/works"
        works.mkdir(parents=True)
        (bundle / "SKILL.md").write_bytes(TEMPLATE.read_bytes())
        lines = [CATALOG_HEADER, "", "自动生成自当前选定的Markdown材料；请修改材料标准源后重新导出，不手工维护本目录。", "", f"本包包含 {len(selected)} 份马克思相关文献或选编，不代表完整收录马克思主义。", "", "原著正文、原有章节及元信息按原文件保留。来源、版本、原稿/修订等说明见各文件开头；整理检查记录不作为理论依据。用当前Agent自己的工具读取需要的章节，不必一次加载全库。正文和目录内链接均相对各自文件解析。头部source_file记录转换原件的位置，原件不随本包打包；需要对照来源时使用source字段已有的公共来源。", "", "| 作品 | 作者 | 采用版本 | 正文 |", "| --- | --- | --- | --- |"]
        for relative, raw, meta, _body in selected:
            target = bundle / "references" / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
            link = quote(relative.as_posix(), safe="/")
            lines.append(f"| {_cell(meta['title'])} | {_cell(meta['authors'])} | {_cell(meta['edition'])} | [读取]({link}) |")
        for relative, source in assets.items():
            target = bundle / "references" / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        (bundle / "references/catalog.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        built_archive = stage / (NAME + ".zip")
        with zipfile.ZipFile(built_archive, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(bundle.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(stage).as_posix())
        # Validate everything before replacing the previous generated output.
        previous = stage / "previous"
        if destination.exists():
            destination.rename(previous)
        try:
            bundle.rename(destination)
            built_archive.replace(archive_path)
        except OSError:
            if destination.exists():
                destination.rename(bundle)
            if previous.exists():
                previous.rename(destination)
            raise
    return ExportResult(destination, archive_path, len(selected), len(assets))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus-package", type=Path, default=REPO / "corpus-package")
    parser.add_argument("--output-directory", type=Path, default=REPO / "dist/skills")
    parser.add_argument("--asset-root", type=Path, action="append", default=None)
    args = parser.parse_args(argv)
    try:
        result = export_skill(args.corpus_package, args.output_directory,
                              asset_roots=args.asset_root if args.asset_root is not None else (REPO / "corpus-collection",))
    except (OSError, ValueError, KeyError, yaml.YAMLError) as error:
        parser.exit(1, f"Export failed: {error}\n")
    print(f"SKILL {result.folder}\nARCHIVE {result.archive}\nWORKS {result.work_count} ASSETS {result.asset_count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
