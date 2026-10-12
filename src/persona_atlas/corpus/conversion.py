"""Convert supported source files into reviewable Markdown drafts."""

from __future__ import annotations

from pathlib import Path
import xml.etree.ElementTree as ET

from bs4 import BeautifulSoup
from docx import Document
from ebooklib import ITEM_DOCUMENT, epub
from pypdf import PdfReader


class CorpusConversionError(ValueError):
    """Raised when a source cannot produce a trustworthy Markdown draft."""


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

    block_names = {
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "p",
        "li",
        "blockquote",
        "aside",
    }
    parts: list[str] = []
    for element in soup.find_all(block_names):
        if any(parent.name in block_names for parent in element.parents):
            continue
        text = element.get_text(" ", strip=True)
        if not text:
            continue
        if element.name.startswith("h"):
            parts.append(f"{'#' * int(element.name[1])} {text}")
        elif element.name == "li":
            parts.append(f"- {text}")
        elif element.name == "blockquote":
            parts.append(f"> {text}")
        else:
            parts.append(text)

    if not any(part.startswith("#") for part in parts) and soup.title:
        title = soup.title.get_text(" ", strip=True)
        if title:
            parts.insert(0, f"# {title}")
    return parts


def _convert_html(source: Path) -> str:
    return _finish_markdown(_html_parts(_read_text(source)))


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


def _convert_docx(source: Path) -> str:
    try:
        document = Document(source)
    except Exception as error:
        raise CorpusConversionError("DOCX source could not be parsed") from error

    parts: list[str] = []
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if not text:
            continue
        style_name = paragraph.style.name if paragraph.style is not None else ""
        if style_name.lower().startswith("heading"):
            try:
                level = int(style_name.rsplit(" ", 1)[-1])
            except ValueError:
                level = 1
            parts.append(f"{'#' * max(1, min(level, 6))} {text}")
        else:
            parts.append(text)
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
