"""Build a standalone original-source Skill; no model or retrieval dependency."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from html import unescape
from pathlib import Path
import re
import shutil
import tempfile
from urllib.parse import quote
import zipfile

import yaml

if __package__:
    from .corpus_assets import collect_assets, local_links
else:
    from corpus_assets import collect_assets, local_links

REPO = Path(__file__).resolve().parents[1]
NAME = "marxism-sources"
TEMPLATE = REPO / "skills" / NAME / "SKILL.md"
GUIDE = REPO / "skills" / NAME / "references/reading-guide.md"
CATALOG_HEADER = "# 原著材料目录"
FRONTMATTER = re.compile(r"\A---\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)", re.S)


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


def _validate_guide(references: Path, body: str):
    for path, fragment, link in local_links(Path("reading-guide.md"), body):
        target = (references / path).resolve()
        if not target.is_relative_to(references.resolve()) or not target.is_file():
            raise ValueError(f"Guide link is missing or outside the export selection: {link}")
        if fragment:
            text = target.read_text(encoding="utf-8-sig")
            anchors = set(re.findall(r"\b(?:id|name)=[\"']([^\"']+)[\"']", text))
            for heading in re.findall(r"^#{1,6} +(.+?) *#* *$", text, re.M):
                heading = re.sub(r"<[^>]+>", "", heading)
                anchors.add(re.sub(r"[^\w -]", "", heading.lower()).replace(" ", "-"))
            if fragment not in anchors:
                raise ValueError(f"Guide chapter heading does not exist: {link}")


def _chapter_ranges(raw: bytes):
    """Use original LF positions, including frontmatter; never normalize source bytes."""
    text = raw.decode("utf-8-sig")
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    frontmatter = FRONTMATTER.match(text)
    start = text.count("\n", 0, frontmatter.end()) if frontmatter else 0
    headings, stack = [], []
    fence = None
    index = start
    while index < len(lines):
        line = lines[index].rstrip("\r")
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if fence:
            if re.fullmatch(r" {0,3}" + re.escape(fence[0]) + "{" + str(len(fence)) + r",}\s*", line):
                fence = None
            index += 1
            continue
        if marker:
            fence = marker[1]
            index += 1
            continue
        markdown = re.match(r"^ {0,3}(#{1,6})[ \t]+(.+?)\s*#*\s*$", line)
        html = re.match(r"^\s*<h([1-6])\b[^>]*>", line, re.I)
        heading_line = index + 1
        if markdown:
            level, title = len(markdown[1]), markdown[2]
        elif html:
            closing = re.compile(r"</h" + html[1] + r">", re.I)
            end = index
            while end < len(lines) and not closing.search(lines[end]):
                end += 1
            if end == len(lines):
                index += 1
                continue
            title = "\n".join(lines[index:end + 1])
            title = closing.split(title, maxsplit=1)[0][html.end():]
            level, index = int(html[1]), end
        else:
            index += 1
            continue
        title = re.sub(r"<br\s*/?>", " ", title, flags=re.I)
        title = re.sub(r"<[^>]+>", "", title)
        title = re.sub(r"!?\[(.*?)\]\([^)]+\)", r"\1", title)
        title = " ".join(unescape(title).split())
        while stack and stack[-1]["level"] >= level:
            stack.pop()["end"] = heading_line - 1
        path = " > ".join([item["title"] for item in stack] + [title])
        row = {"level": level, "title": title, "path": path, "start": heading_line, "end": len(lines)}
        headings.append(row)
        stack.append(row)
        index += 1
    return headings or [{"path": "全文（无原文章名）", "start": start + 1, "end": len(lines)}]


def _chapter_anchor(relative: Path):
    return quote(relative.as_posix(), safe="/._-")


def _chapter_directory(selected):
    lines = ["# 原文章目与文件行号", "", "自动从本包最终原文件生成；只用于定位，不是理论依据。先按作品路径或章名查找，勿整份加载。", "", "行号从文件第一行起按LF（与rg -n一致）计数，包含YAML头。范围截至下一同级或更高标题之前，父级包含子节；它用于缩小搜索，不要求整章通读。保留原有标题级别，未替作者重排结构。", ""]
    for relative, raw, meta, _body in selected:
        lines += [f'<a id="{_chapter_anchor(relative)}"></a>', f"## {_cell(meta['title'])}", "", f"文件：`{relative.as_posix()}` · [原文]({quote(relative.as_posix(), safe='/')})", "", "| 原有标题路径 | 文件行号范围 |", "| --- | --- |"]
        lines += [f"| {_cell(row['path'])} | {row['start']}–{row['end']} |" for row in _chapter_ranges(raw)]
        lines.append("")
    return "\n".join(lines)


def export_skill(corpus_package: Path, output_directory: Path, *, asset_roots=(), reading_guide: Path | None = None) -> ExportResult:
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
    roots = (corpus, *(Path(root).resolve() for root in asset_roots))
    assets = collect_assets([(relative, body) for relative, _raw, _meta, body in selected], roots)
    guide_raw = Path(reading_guide if reading_guide is not None else GUIDE).read_bytes()
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".knowledge-skill-", dir=output) as staging:
        stage = Path(staging)
        bundle = stage / NAME
        works = bundle / "references/works"
        works.mkdir(parents=True)
        (bundle / "SKILL.md").write_bytes(TEMPLATE.read_bytes())
        (bundle / "references/reading-guide.md").write_bytes(guide_raw)
        lines = [CATALOG_HEADER, "", "自动生成自当前选定的Markdown材料；请修改材料标准源后重新导出，不手工维护本目录。", "", f"本包包含 {len(selected)} 份马克思、恩格斯原著及相关文献，不代表完整收录马克思主义。", "", "原著正文、原有章节及元信息按原文件保留。来源、版本、原稿/修订等说明见各文件开头；整理检查记录不作为理论依据。用当前Agent自己的工具读取需要的章节，不必一次加载全库。正文和目录内链接均相对各自文件解析。头部source_file记录转换原件的位置，原件不随本包打包；需要对照来源时使用source字段已有的公共来源。", "", "| 作品 | 作者 | 采用版本 | 正文 | 章目 |", "| --- | --- | --- | --- | --- |"]
        for relative, raw, meta, _body in selected:
            target = bundle / "references" / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
            link = quote(relative.as_posix(), safe="/")
            chapter_link = "chapters.md#" + quote(_chapter_anchor(relative), safe="/._-")
            lines.append(f"| {_cell(meta['title'])} | {_cell(meta['authors'])} | {_cell(meta['edition'])} | [读取]({link}) | [章目]({chapter_link}) |")
        for relative, source in assets.items():
            target = bundle / "references" / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        (bundle / "references/catalog.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        chapter_text = _chapter_directory(selected)
        (bundle / "references/chapters.md").write_text(chapter_text, encoding="utf-8")
        _validate_guide(bundle / "references", guide_raw.decode("utf-8-sig"))
        _validate_guide(bundle / "references", "\n".join(lines))
        _validate_guide(bundle / "references", chapter_text)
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
