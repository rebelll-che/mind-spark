"""Read and validate the normalized Markdown used as the formal corpus."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from hashlib import sha256
from pathlib import Path
import re
from typing import Any

import yaml


class WorkDocumentError(ValueError):
    """Raised when a formal work is incomplete, inconsistent, or unreadable."""


@dataclass(frozen=True, slots=True)
class Contributor:
    name: str
    role: str


@dataclass(frozen=True, slots=True)
class MaterialMetadata:
    title: str
    authors: tuple[str, ...]
    contributors: tuple[Contributor, ...]
    edition: str
    dates: dict[str, str]
    text_status: str
    source: str
    source_file: str
    source_sha256: str
    checked_on: str
    publisher: str | None = None
    translator: str | None = None
    check_notes: str | None = None


@dataclass(frozen=True, slots=True)
class WorkParagraph:
    text: str
    heading_path: tuple[str, ...]
    paragraph_number: int
    page: int | None
    metadata: MaterialMetadata


@dataclass(frozen=True, slots=True)
class WorkDocument:
    path: Path
    metadata: MaterialMetadata
    paragraphs: tuple[WorkParagraph, ...]


_REQUIRED_FIELDS = {
    "title",
    "authors",
    "edition",
    "dates",
    "text_status",
    "source",
    "source_file",
    "source_sha256",
    "checked_on",
}
_OVERRIDE_FIELDS = {"authors", "contributors", "edition", "dates", "text_status"}
_HEADING_PATTERN = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_PAGE_PATTERN = re.compile(r"^<!--\s*page:\s*(\d+)\s*-->$")
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")


def _required_text(data: dict[str, Any], field: str) -> str:
    value = data.get(field)
    if not isinstance(value, str) or not value.strip():
        raise WorkDocumentError(f"metadata field '{field}' must be non-empty text")
    return value.strip()


def _optional_text(data: dict[str, Any], field: str) -> str | None:
    value = data.get(field)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise WorkDocumentError(f"metadata field '{field}' must be non-empty text")
    return value.strip()


def _authors(data: dict[str, Any]) -> tuple[str, ...]:
    value = data.get("authors")
    if not isinstance(value, list) or not value:
        raise WorkDocumentError("metadata field 'authors' must be a non-empty list")
    if any(not isinstance(author, str) or not author.strip() for author in value):
        raise WorkDocumentError("every author must be non-empty text")
    return tuple(author.strip() for author in value)


def _contributors(data: dict[str, Any]) -> tuple[Contributor, ...]:
    value = data.get("contributors", [])
    if not isinstance(value, list):
        raise WorkDocumentError("metadata field 'contributors' must be a list")
    contributors: list[Contributor] = []
    for item in value:
        if not isinstance(item, dict):
            raise WorkDocumentError("each contributor must contain a name and role")
        contributors.append(
            Contributor(
                name=_required_text(item, "name"),
                role=_required_text(item, "role"),
            )
        )
    return tuple(contributors)


def _dates(data: dict[str, Any]) -> dict[str, str]:
    value = data.get("dates")
    if not isinstance(value, dict) or not value:
        raise WorkDocumentError("metadata field 'dates' must be a non-empty mapping")
    dates: dict[str, str] = {}
    for name, raw_date in value.items():
        if not isinstance(name, str) or not name.strip():
            raise WorkDocumentError("date names must be non-empty text")
        if isinstance(raw_date, date):
            dates[name.strip()] = raw_date.isoformat()
            continue
        if not isinstance(raw_date, (str, int)) or not str(raw_date).strip():
            raise WorkDocumentError("date values must be text or a year")
        dates[name.strip()] = str(raw_date).strip()
    return dates


def _checked_on(data: dict[str, Any]) -> str:
    value = data.get("checked_on")
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str):
        raise WorkDocumentError("metadata field 'checked_on' must be an ISO date")
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as error:
        raise WorkDocumentError(
            "metadata field 'checked_on' must be an ISO date"
        ) from error


def _metadata(data: Any) -> MaterialMetadata:
    if not isinstance(data, dict):
        raise WorkDocumentError("Markdown front matter must be a YAML mapping")
    missing = sorted(_REQUIRED_FIELDS - data.keys())
    if missing:
        raise WorkDocumentError(f"missing metadata fields: {', '.join(missing)}")
    source_hash = _required_text(data, "source_sha256")
    if not _SHA256_PATTERN.fullmatch(source_hash):
        raise WorkDocumentError("source_sha256 must be a 64 character SHA-256")
    return MaterialMetadata(
        title=_required_text(data, "title"),
        authors=_authors(data),
        contributors=_contributors(data),
        edition=_required_text(data, "edition"),
        publisher=_optional_text(data, "publisher"),
        translator=_optional_text(data, "translator"),
        dates=_dates(data),
        text_status=_required_text(data, "text_status"),
        source=_required_text(data, "source"),
        source_file=_required_text(data, "source_file"),
        source_sha256=source_hash,
        checked_on=_checked_on(data),
        check_notes=_optional_text(data, "check_notes"),
    )


def _split_front_matter(text: str) -> tuple[dict[str, Any], str]:
    if not text.startswith("---\n"):
        raise WorkDocumentError("formal Markdown must start with YAML front matter")
    closing = text.find("\n---\n", 4)
    if closing == -1:
        raise WorkDocumentError("YAML front matter is not closed")
    try:
        loaded = yaml.safe_load(text[4:closing])
    except yaml.YAMLError as error:
        raise WorkDocumentError("YAML front matter could not be parsed") from error
    if not isinstance(loaded, dict):
        raise WorkDocumentError("Markdown front matter must be a YAML mapping")
    return loaded, text[closing + 5 :]


def _file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _verify_source(metadata: MaterialMetadata, corpus_root: Path) -> None:
    originals_root = (corpus_root / "originals").resolve()
    source_path = (corpus_root / metadata.source_file).resolve()
    if not source_path.is_relative_to(originals_root):
        raise WorkDocumentError("source_file must point inside the originals directory")
    if source_path.stem != metadata.source_sha256:
        raise WorkDocumentError("source filename does not match its SHA-256")
    if not source_path.is_file():
        raise WorkDocumentError("source_file does not exist")
    if _file_sha256(source_path) != metadata.source_sha256:
        raise WorkDocumentError("source file content does not match its SHA-256")


def _parse_override(lines: list[str]) -> dict[str, Any]:
    try:
        override = yaml.safe_load("\n".join(lines))
    except yaml.YAMLError as error:
        raise WorkDocumentError("material override could not be parsed") from error
    if not isinstance(override, dict) or not override:
        raise WorkDocumentError("material override must be a non-empty YAML mapping")
    unsupported = sorted(set(override) - _OVERRIDE_FIELDS)
    if unsupported:
        raise WorkDocumentError(
            f"material override cannot change: {', '.join(unsupported)}"
        )
    return override


def _apply_override(
    metadata: MaterialMetadata,
    override: dict[str, Any],
) -> MaterialMetadata:
    changes: dict[str, Any] = {}
    if "authors" in override:
        changes["authors"] = _authors(override)
    if "contributors" in override:
        changes["contributors"] = _contributors(override)
    if "edition" in override:
        changes["edition"] = _required_text(override, "edition")
    if "dates" in override:
        changes["dates"] = _dates(override)
    if "text_status" in override:
        changes["text_status"] = _required_text(override, "text_status")
    return replace(metadata, **changes)


def _effective_metadata(
    base: MaterialMetadata,
    overrides: dict[int, dict[str, Any]],
) -> MaterialMetadata:
    current = base
    for level in sorted(overrides):
        current = _apply_override(current, overrides[level])
    return current


def _parse_paragraphs(
    body: str,
    base_metadata: MaterialMetadata,
) -> tuple[WorkParagraph, ...]:
    if "\x00" in body or body.count("\ufffd") > max(3, len(body) // 100):
        raise WorkDocumentError("Markdown body contains unreadable text")

    lines = body.splitlines()
    headings: dict[int, str] = {}
    overrides: dict[int, dict[str, Any]] = {}
    paragraphs: list[WorkParagraph] = []
    current_page: int | None = None
    last_page_marker = 0
    index = 0
    while index < len(lines):
        stripped = lines[index].strip()
        if not stripped:
            index += 1
            continue

        heading_match = _HEADING_PATTERN.match(stripped)
        if heading_match:
            level = len(heading_match.group(1))
            for old_level in [value for value in headings if value >= level]:
                del headings[old_level]
            for old_level in [value for value in overrides if value >= level]:
                del overrides[old_level]
            headings[level] = heading_match.group(2).strip()
            index += 1
            continue

        page_match = _PAGE_PATTERN.match(stripped)
        if page_match:
            page = int(page_match.group(1))
            if page <= last_page_marker:
                raise WorkDocumentError("page markers must move forward")
            current_page = page
            last_page_marker = page
            index += 1
            continue

        if stripped == "<!-- material":
            if not headings:
                raise WorkDocumentError("material override must follow a heading")
            override_lines: list[str] = []
            index += 1
            while index < len(lines) and lines[index].strip() != "-->":
                override_lines.append(lines[index])
                index += 1
            if index == len(lines):
                raise WorkDocumentError("material override is not closed")
            overrides[max(headings)] = _parse_override(override_lines)
            index += 1
            continue

        paragraph_lines = [lines[index].rstrip()]
        index += 1
        while index < len(lines) and lines[index].strip():
            next_line = lines[index].strip()
            if (
                _HEADING_PATTERN.match(next_line)
                or _PAGE_PATTERN.match(next_line)
                or next_line == "<!-- material"
            ):
                break
            paragraph_lines.append(lines[index].rstrip())
            index += 1
        text = "\n".join(paragraph_lines).strip()
        if text:
            paragraphs.append(
                WorkParagraph(
                    text=text,
                    heading_path=tuple(headings[level] for level in sorted(headings)),
                    paragraph_number=len(paragraphs) + 1,
                    page=current_page,
                    metadata=_effective_metadata(base_metadata, overrides),
                )
            )

    if not paragraphs:
        raise WorkDocumentError("formal Markdown body is empty")
    return tuple(paragraphs)


def load_work_document(
    work_path: Path,
    corpus_root: Path | None = None,
) -> WorkDocument:
    """Load one formal Markdown work and verify its source relationship."""

    try:
        text = work_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as error:
        raise WorkDocumentError(f"cannot read work: {work_path.name}") from error
    metadata_data, body = _split_front_matter(text)
    metadata = _metadata(metadata_data)
    resolved_root = corpus_root or work_path.parent.parent
    _verify_source(metadata, resolved_root)
    paragraphs = _parse_paragraphs(body, metadata)
    return WorkDocument(path=work_path, metadata=metadata, paragraphs=paragraphs)
