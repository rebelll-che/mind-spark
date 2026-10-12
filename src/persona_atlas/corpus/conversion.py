"""Convert supported source files into reviewable Markdown drafts."""

from __future__ import annotations

from pathlib import Path
import re
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile

from bs4 import BeautifulSoup, Comment, NavigableString, Tag
from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph
from ebooklib import ITEM_DOCUMENT, epub
from pypdf import PdfReader


class CorpusConversionError(ValueError):
    """Raised when a source cannot produce a trustworthy Markdown draft."""


_WORD_NAMESPACE = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_WORD_ID = f"{{{_WORD_NAMESPACE}}}id"


def _read_text(source: Path) -> str:
    try:
        return source.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as error:
        raise CorpusConversionError(f"cannot read source: {source.name}") from error


def _finish_markdown(parts: list[str] | str) -> str:
    text = parts if isinstance(parts, str) else "\n\n".join(parts)
    text = text.strip()
    if not text:
        raise CorpusConversionError("source is empty")
    replacement_count = text.count("\ufffd")
    if replacement_count > max(3, len(text) // 100):
        raise CorpusConversionError("source contains too much unreadable text")
    if "\x00" in text:
        raise CorpusConversionError("source contains invalid control characters")
    return f"{text}\n"


def _html_parts(html: str | bytes) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    for unwanted in soup.find_all(["script", "style", "noscript"]):
        unwanted.decompose()

    heading_names = {"h1", "h2", "h3", "h4", "h5", "h6"}
    block_names = heading_names | {
        "address",
        "article",
        "aside",
        "blockquote",
        "dd",
        "div",
        "dl",
        "dt",
        "figcaption",
        "figure",
        "footer",
        "header",
        "main",
        "nav",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "tbody",
        "td",
        "tfoot",
        "th",
        "thead",
        "tr",
        "ul",
        "li",
    }

    def node_text(node: NavigableString | Tag) -> str:
        if isinstance(node, Comment):
            return ""
        if isinstance(node, NavigableString):
            return re.sub(r"\s+", " ", str(node))
        if node.name == "br":
            return "\n"
        return "".join(node_text(child) for child in node.children)

    def readable_text(element: Tag) -> str:
        text = node_text(element)
        text = re.sub(r"[^\S\n]+", " ", text)
        return re.sub(r" *\n *", "\n", text).strip()

    parts: list[str] = []

    def append_text(text: str, *, quoted: bool = False) -> None:
        if not text:
            return
        if quoted:
            text = "\n".join(f"> {line}" for line in text.splitlines())
        parts.append(text)

    def render_children(element: Tag, *, quoted: bool = False) -> None:
        inline_nodes: list[NavigableString | Tag] = []

        def flush_inline() -> None:
            if not inline_nodes:
                return
            raw = "".join(node_text(node) for node in inline_nodes)
            raw = re.sub(r"[^\S\n]+", " ", raw)
            append_text(re.sub(r" *\n *", "\n", raw).strip(), quoted=quoted)
            inline_nodes.clear()

        for child in element.children:
            if isinstance(child, Comment):
                continue
            if isinstance(child, NavigableString):
                inline_nodes.append(child)
                continue
            if not isinstance(child, Tag):
                continue
            if child.name in {"head", "meta", "link", "title"}:
                continue
            if child.name in block_names:
                flush_inline()
                render(child, quoted=quoted)
            else:
                inline_nodes.append(child)
        flush_inline()

    def render(element: Tag, *, quoted: bool = False) -> None:
        name = element.name.lower()
        if name in heading_names:
            text = readable_text(element)
            if text:
                parts.append(f"{'#' * int(name[1])} {text}")
            return
        if name in {"p", "pre", "dt", "dd", "figcaption", "address"}:
            append_text(readable_text(element), quoted=quoted)
            return
        if name == "li":
            nested = element.find(["ul", "ol"], recursive=False)
            if nested is None:
                append_text(f"- {readable_text(element)}", quoted=quoted)
                return
            own_text = "".join(
                node_text(child)
                for child in element.children
                if not isinstance(child, Tag) or child.name not in {"ul", "ol"}
            )
            own_text = re.sub(r"[^\S\n]+", " ", own_text)
            own_text = re.sub(r" *\n *", "\n", own_text).strip()
            append_text(f"- {own_text}", quoted=quoted)
            render(nested, quoted=quoted)
            return
        if name == "tr":
            cells = [
                readable_text(cell)
                for cell in element.find_all(["td", "th"], recursive=False)
            ]
            append_text(" | ".join(cell for cell in cells if cell), quoted=quoted)
            return
        if name == "blockquote":
            render_children(element, quoted=True)
            return
        render_children(element, quoted=quoted)

    root = soup.body or soup
    render(root)

    if not any(part.startswith("#") for part in parts) and soup.title:
        title = readable_text(soup.title)
        if title:
            parts.insert(0, f"# {title}")
    return parts


def _convert_html(source: Path) -> str:
    try:
        html = source.read_bytes()
    except OSError as error:
        raise CorpusConversionError(f"cannot read source: {source.name}") from error
    return _finish_markdown(_html_parts(html))


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _convert_fb2(source: Path) -> str:
    try:
        root = ET.fromstring(_read_text(source))
    except ET.ParseError as error:
        raise CorpusConversionError("FB2 source is not valid XML") from error

    parts: list[str] = []

    def walk(element: ET.Element, section_depth: int = 0) -> None:
        name = _local_name(element.tag)
        if name == "section":
            section_depth += 1
        if name == "title":
            title = " ".join(
                "".join(paragraph.itertext()).strip()
                for paragraph in element
                if _local_name(paragraph.tag) == "p"
            ).strip()
            if title:
                parts.append(f"{'#' * max(1, min(section_depth, 6))} {title}")
            return
        if name == "subtitle":
            text = "".join(element.itertext()).strip()
            if text:
                parts.append(f"{'#' * max(1, min(section_depth + 1, 6))} {text}")
            return
        if name in {"p", "v", "text-author"}:
            text = "".join(element.itertext()).strip()
            if text:
                parts.append(text)
            return
        for child in element:
            walk(child, section_depth)

    for body in (element for element in root.iter() if _local_name(element.tag) == "body"):
        walk(body)
    return _finish_markdown(parts)


def _convert_epub(source: Path) -> str:
    try:
        book = epub.read_epub(str(source), options={"ignore_ncx": True})
    except Exception as error:
        raise CorpusConversionError("EPUB source could not be parsed") from error

    parts: list[str] = []
    for item_id, _linear in book.spine:
        item = book.get_item_with_id(item_id)
        if item is None or item.get_type() != ITEM_DOCUMENT:
            continue
        if item.get_name().lower().endswith("nav.xhtml"):
            continue
        parts.extend(_html_parts(item.get_content()))
    return _finish_markdown(parts)


def _docx_text(
    element: object,
    note_references: list[tuple[str, str]],
) -> str:
    text: list[str] = []
    for node in element.iter():
        name = node.tag.rsplit("}", 1)[-1]
        if name == "t" and node.text:
            text.append(node.text)
        elif name == "tab":
            text.append("\t")
        elif name in {"br", "cr"}:
            text.append("\n")
        elif name in {"footnoteReference", "endnoteReference"}:
            note_id = node.get(_WORD_ID)
            if note_id is None:
                raise CorpusConversionError("DOCX note reference has no id")
            kind = "footnote" if name == "footnoteReference" else "endnote"
            note_references.append((kind, note_id))
            label = "脚注" if kind == "footnote" else "尾注"
            text.append(f"[{label} {note_id}]")
    return "".join(text).strip()


def _read_docx_notes(source: Path) -> dict[str, dict[str, str]]:
    notes: dict[str, dict[str, str]] = {"footnote": {}, "endnote": {}}
    try:
        with ZipFile(source) as archive:
            for kind, filename in (
                ("footnote", "word/footnotes.xml"),
                ("endnote", "word/endnotes.xml"),
            ):
                if filename not in archive.namelist():
                    continue
                root = ET.fromstring(archive.read(filename))
                for note in root.findall(f"{{{_WORD_NAMESPACE}}}{kind}"):
                    note_id = note.get(_WORD_ID)
                    if note_id is None or note_id in {"-1", "0"}:
                        continue
                    paragraphs: list[str] = []
                    for paragraph in note.findall(
                        f".//{{{_WORD_NAMESPACE}}}p"
                    ):
                        paragraph_text = _docx_text(paragraph, [])
                        if paragraph_text:
                            paragraphs.append(paragraph_text)
                    notes[kind][note_id] = "\n".join(paragraphs)
    except (BadZipFile, KeyError, ET.ParseError, OSError) as error:
        raise CorpusConversionError("DOCX notes could not be parsed") from error
    return notes


def _docx_paragraph(
    paragraph: Paragraph,
    note_references: list[tuple[str, str]],
) -> str | None:
    text = _docx_text(paragraph._p, note_references)
    if not text:
        return None
    style_name = paragraph.style.name if paragraph.style is not None else ""
    if style_name.lower().startswith("heading"):
        try:
            level = int(style_name.rsplit(" ", 1)[-1])
        except ValueError:
            level = 1
        return f"{'#' * max(1, min(level, 6))} {text}"
    return text


def _docx_table(
    table: Table,
    note_references: list[tuple[str, str]],
) -> list[str]:
    rows: list[str] = []
    for row in table.rows:
        cells: list[str] = []
        for cell in row.cells:
            paragraphs = [
                text
                for paragraph in cell.paragraphs
                if (text := _docx_text(paragraph._p, note_references))
            ]
            cells.append(" ".join(paragraphs))
        if any(cells):
            rows.append(" | ".join(cells))
    return rows


def _convert_docx(source: Path) -> str:
    try:
        document = Document(source)
    except Exception as error:
        raise CorpusConversionError("DOCX source could not be parsed") from error

    notes = _read_docx_notes(source)
    parts: list[str] = []
    note_references: list[tuple[str, str]] = []
    for item in document.iter_inner_content():
        if isinstance(item, Paragraph):
            paragraph = _docx_paragraph(item, note_references)
            if paragraph:
                parts.append(paragraph)
        elif isinstance(item, Table):
            parts.extend(_docx_table(item, note_references))

    for kind, note_id in dict.fromkeys(note_references):
        note_text = notes[kind].get(note_id)
        if not note_text:
            label = "footnote" if kind == "footnote" else "endnote"
            raise CorpusConversionError(f"DOCX {label} {note_id} is missing")
        label = "脚注" if kind == "footnote" else "尾注"
        parts.append(f"[{label} {note_id}] {note_text}")
    return _finish_markdown(parts)


def _convert_pdf(source: Path) -> str:
    try:
        document = PdfReader(source)
    except Exception as error:
        raise CorpusConversionError("PDF source could not be parsed") from error

    parts: list[str] = []
    has_text = False
    if document.is_encrypted:
        raise CorpusConversionError("PDF source is password protected")
    for page_number, page in enumerate(document.pages, start=1):
        text = (page.extract_text() or "").strip()
        parts.append(f"<!-- page: {page_number} -->")
        if text:
            parts.append(text)
            has_text = True
    if not has_text:
        raise CorpusConversionError("PDF source has no extractable text")
    return _finish_markdown(parts)


def convert_source(source: Path) -> str:
    """Convert one supported source into a Markdown draft without guessing metadata."""

    suffix = source.suffix.lower()
    if suffix in {".md", ".markdown", ".txt"}:
        return _finish_markdown(_read_text(source))
    if suffix in {".html", ".htm", ".xhtml"}:
        return _convert_html(source)
    if suffix == ".fb2":
        return _convert_fb2(source)
    if suffix == ".epub":
        return _convert_epub(source)
    if suffix == ".docx":
        return _convert_docx(source)
    if suffix == ".pdf":
        return _convert_pdf(source)
    raise CorpusConversionError(f"unsupported source format: {suffix or '(none)'}")
