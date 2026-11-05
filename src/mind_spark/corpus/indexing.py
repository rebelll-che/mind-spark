"""Build the generated SQLite search index from formal Markdown works."""

from __future__ import annotations

from dataclasses import dataclass, replace
from hashlib import sha256
from itertools import groupby
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import stat

import jieba

from mind_spark.corpus.work_document import (
    MaterialMetadata,
    WorkDocument,
    WorkDocumentError,
    WorkParagraph,
    load_work_document,
)


class IndexBuildError(RuntimeError):
    """Raised when a complete replacement index cannot be built."""


@dataclass(frozen=True, slots=True)
class IndexBuildResult:
    fragment_count: int
    corpus_digest: str


@dataclass(frozen=True, slots=True)
class _ParagraphPiece:
    text: str
    character_start: int
    character_end: int


@dataclass(frozen=True, slots=True)
class _Fragment:
    work_path: str
    text: str
    heading_path: tuple[str, ...]
    paragraph_start: int
    paragraph_end: int
    character_start: int
    character_end: int
    page_start: int | None
    page_end: int | None
    metadata: MaterialMetadata


_TARGET_FRAGMENT_LENGTH = 800
_READING_BLOCK_LENGTH = 2000
_INDEX_SCHEMA_VERSION = 4
_SENTENCE_PATTERN = re.compile(r".+?(?:[。！？!?]+|$)", re.DOTALL)
_SEGMENT_MARKER = re.compile(r"<!--\s*source-segment-(?:start|end):\s*\d+\s*-->")
_SOURCE_BODY_MARKER = re.compile(r"<!--\s*source-body-(?:start|end):\s*https?://\S+\s*-->")
_WORK_NOTE_PREFIX = "> 整理候选"

jieba.setLogLevel(logging.WARNING)


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _split_long_paragraph(paragraph: WorkParagraph) -> list[_ParagraphPiece]:
    if len(paragraph.text) <= _READING_BLOCK_LENGTH:
        return [_ParagraphPiece(paragraph.text, 0, len(paragraph.text))]
    pieces = [
        _ParagraphPiece(
            paragraph.text[start:min(start + _READING_BLOCK_LENGTH, match.end())],
            start, min(start + _READING_BLOCK_LENGTH, match.end()),
        )
        for match in _SENTENCE_PATTERN.finditer(paragraph.text)
        for start in range(match.start(), match.end(), _READING_BLOCK_LENGTH)
        if match.group(0)
    ]
    return pieces or [_ParagraphPiece(paragraph.text, 0, len(paragraph.text))]


def _same_fragment_group(fragment: _Fragment, paragraph: WorkParagraph) -> bool:
    return (
        fragment.heading_path == paragraph.heading_path
        and fragment.metadata == paragraph.metadata
    )


def _fragments_for_document(
    document: WorkDocument,
    works_directory: Path,
    *,
    target_length: int = _READING_BLOCK_LENGTH,
) -> list[_Fragment]:
    work_path = document.path.relative_to(works_directory).as_posix()
    fragments: list[_Fragment] = []
    current: _Fragment | None = None

    for paragraph in document.paragraphs:
        for piece in _split_long_paragraph(paragraph):
            if (
                current is not None
                and _same_fragment_group(current, paragraph)
                and len(current.text)
                + (0 if current.paragraph_end == paragraph.paragraph_number else 2)
                + len(piece.text)
                <= target_length
            ):
                separator = (
                    "" if current.paragraph_end == paragraph.paragraph_number else "\n\n"
                )
                current = _Fragment(
                    work_path=current.work_path,
                    text=f"{current.text}{separator}{piece.text}",
                    heading_path=current.heading_path,
                    paragraph_start=current.paragraph_start,
                    paragraph_end=paragraph.paragraph_number,
                    character_start=current.character_start,
                    character_end=piece.character_end,
                    page_start=current.page_start,
                    page_end=paragraph.page,
                    metadata=current.metadata,
                )
                fragments[-1] = current
                continue

            current = _Fragment(
                work_path=work_path,
                text=piece.text,
                heading_path=paragraph.heading_path,
                paragraph_start=paragraph.paragraph_number,
                paragraph_end=paragraph.paragraph_number,
                character_start=piece.character_start,
                character_end=piece.character_end,
                page_start=paragraph.page,
                page_end=paragraph.page,
                metadata=paragraph.metadata,
            )
            fragments.append(current)
    return fragments


def _fragment_id(fragment: _Fragment) -> str:
    identity = _json(
        {
            "heading_path": fragment.heading_path,
            "page_end": fragment.page_end,
            "page_start": fragment.page_start,
            "paragraph_end": fragment.paragraph_end,
            "paragraph_start": fragment.paragraph_start,
            "character_start": fragment.character_start,
            "character_end": fragment.character_end,
            "text": fragment.text,
            "title": fragment.metadata.title,
            "work_path": fragment.work_path,
        }
    )
    return f"frag_{sha256(identity.encode('utf-8')).hexdigest()[:16]}"


def _search_text(text: str) -> str:
    return " ".join(token.strip() for token in jieba.cut(text) if token.strip())


def _load_documents(
    works_directory: Path,
    corpus_root: Path,
) -> list[WorkDocument]:
    work_paths = sorted(works_directory.rglob("*.md"))
    if not work_paths:
        raise IndexBuildError("works directory contains no formal Markdown")
    try:
        return [load_work_document(path, corpus_root) for path in work_paths]
    except WorkDocumentError as error:
        raise IndexBuildError(str(error)) from error


def _prepare_search_documents(documents: list[WorkDocument]) -> list[WorkDocument]:
    """Keep one copy of shared notes while preserving original paragraph locations."""

    prepared = []
    seen_notes: set[tuple[int, str]] = set()
    for document in documents:
        retained = []
        for headings, group in groupby(document.paragraphs, key=lambda p: p.heading_path):
            paragraphs = []
            for paragraph in group:
                if _SOURCE_BODY_MARKER.fullmatch(paragraph.text):
                    continue
                lines = paragraph.text.splitlines()
                if paragraph.text.startswith(_WORK_NOTE_PREFIX) and all(
                    not line.strip() or line.lstrip().startswith(">") for line in lines
                ):
                    continue
                paragraphs.append(paragraph)

            note = re.fullmatch(r"文集卷末注(?:释)?\s*(\d+)", headings[-1]) if headings else None
            if note is None and len(headings) >= 2 and headings[-2] == "文集卷末注释":
                note = re.fullmatch(r"〔(\d+)〕", headings[-1])
            if note is not None:
                text = "\n\n".join(paragraph.text for paragraph in paragraphs)
                identity = (int(note.group(1)), _SEGMENT_MARKER.sub("", text).strip())
                if identity in seen_notes:
                    continue
                seen_notes.add(identity)
            retained.extend(paragraphs)
        prepared.append(replace(document, paragraphs=tuple(retained)))
    return prepared


def _corpus_digest(
    documents: list[WorkDocument],
    works_directory: Path,
    corpus_root: Path,
) -> str:
    digest = sha256(f"index-schema:{_INDEX_SCHEMA_VERSION}\n".encode("ascii"))
    seen_sources: set[str] = set()
    for document in documents:
        relative_work = document.path.relative_to(works_directory).as_posix()
        digest.update(relative_work.encode("utf-8"))
        digest.update(document.path.read_bytes())
        source_file = document.metadata.source_file
        if source_file not in seen_sources:
            digest.update(source_file.encode("utf-8"))
            digest.update((corpus_root / source_file).read_bytes())
            seen_sources.add(source_file)
    return digest.hexdigest()


def _create_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE index_metadata (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE fragments (
            fragment_id TEXT PRIMARY KEY,
            work_path TEXT NOT NULL,
            text TEXT NOT NULL,
            title TEXT NOT NULL,
            authors_json TEXT NOT NULL,
            contributors_json TEXT NOT NULL,
            edition TEXT NOT NULL,
            dates_json TEXT NOT NULL,
            text_status TEXT NOT NULL,
            heading_path_json TEXT NOT NULL,
            paragraph_start INTEGER NOT NULL,
            paragraph_end INTEGER NOT NULL,
            character_start INTEGER NOT NULL,
            character_end INTEGER NOT NULL,
            page_start INTEGER,
            page_end INTEGER,
            source_file TEXT NOT NULL,
            source_sha256 TEXT NOT NULL
        );
        CREATE VIRTUAL TABLE fragments_fts USING fts5(
            index_piece_id UNINDEXED,
            fragment_id UNINDEXED,
            search_text
        );
        """
    )


def _insert_fragment(
    connection: sqlite3.Connection,
    fragment_id: str,
    fragment: _Fragment,
) -> None:
    metadata = fragment.metadata
    connection.execute(
        """
        INSERT INTO fragments (
            fragment_id, work_path, text, title, authors_json,
            contributors_json, edition, dates_json, text_status,
            heading_path_json, paragraph_start, paragraph_end,
            character_start, character_end, page_start, page_end,
            source_file, source_sha256
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            fragment_id,
            fragment.work_path,
            fragment.text,
            metadata.title,
            _json(metadata.authors),
            _json(
                [
                    {"name": contributor.name, "role": contributor.role}
                    for contributor in metadata.contributors
                ]
            ),
            metadata.edition,
            _json(metadata.dates),
            metadata.text_status,
            _json(fragment.heading_path),
            fragment.paragraph_start,
            fragment.paragraph_end,
            fragment.character_start,
            fragment.character_end,
            fragment.page_start,
            fragment.page_end,
            metadata.source_file,
            metadata.source_sha256,
        ),
    )
    # Cut index-only text inside this source block, never across its boundary.
    piece_start = 0
    piece_number = 0
    while piece_start < len(fragment.text):
        end = min(piece_start + _TARGET_FRAGMENT_LENGTH, len(fragment.text))
        if end < len(fragment.text):
            boundary = fragment.text.rfind("\n\n", piece_start + _TARGET_FRAGMENT_LENGTH // 2, end)
            if boundary != -1:
                end = boundary + 2
        connection.execute(
            "INSERT INTO fragments_fts (index_piece_id, fragment_id, search_text) VALUES (?, ?, ?)",
            (f"{fragment_id}:{piece_number}", fragment_id, _search_text(fragment.text[piece_start:end])),
        )
        piece_number += 1
        piece_start = end


def build_index(
    works_directory: Path,
    index_path: Path,
    corpus_root: Path | None = None,
) -> IndexBuildResult:
    """Build a complete index beside the old one, then replace it atomically."""

    resolved_root = corpus_root or works_directory.parent
    documents = _load_documents(works_directory, resolved_root)
    fragments = [
        fragment
        for document in _prepare_search_documents(documents)
        for fragment in _fragments_for_document(document, works_directory)
    ]
    fragment_ids: set[str] = set()
    identified_fragments: list[tuple[str, _Fragment]] = []
    for fragment in fragments:
        identifier = _fragment_id(fragment)
        if identifier in fragment_ids:
            raise IndexBuildError(f"fragment_id collision: {identifier}")
        fragment_ids.add(identifier)
        identified_fragments.append((identifier, fragment))

    corpus_digest = _corpus_digest(documents, works_directory, resolved_root)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    build_path = index_path.with_name(f"{index_path.name}.build")
    build_path.unlink(missing_ok=True)
    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(build_path)
        _create_schema(connection)
        connection.executemany(
            "INSERT INTO index_metadata VALUES (?, ?)",
            (
                ("schema_version", str(_INDEX_SCHEMA_VERSION)),
                ("corpus_digest", corpus_digest),
            ),
        )
        for identifier, fragment in identified_fragments:
            _insert_fragment(connection, identifier, fragment)
        connection.execute(f"PRAGMA user_version = {_INDEX_SCHEMA_VERSION}")
        connection.commit()
        connection.close()
        connection = None
        os.replace(build_path, index_path)
    except Exception as error:
        if connection is not None:
            connection.close()
        build_path.unlink(missing_ok=True)
        if isinstance(error, IndexBuildError):
            raise
        raise IndexBuildError(f"index build failed: {error}") from error

    return IndexBuildResult(
        fragment_count=len(identified_fragments),
        corpus_digest=corpus_digest,
    )


def check_index_current(
    works_directory: Path,
    index_path: Path,
    corpus_root: Path | None = None,
) -> bool:
    """Check the index without hiding file or SQLite access failures."""

    try:
        index_mode = index_path.stat().st_mode
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(index_mode):
        return False
    resolved_root = corpus_root or works_directory.parent
    documents = _load_documents(works_directory, resolved_root)
    current_digest = _corpus_digest(documents, works_directory, resolved_root)
    connection = sqlite3.connect(index_path)
    try:
        stored = dict(connection.execute("SELECT key, value FROM index_metadata"))
    finally:
        connection.close()
    return (
        stored.get("schema_version") == str(_INDEX_SCHEMA_VERSION)
        and stored.get("corpus_digest") == current_digest
    )


def is_index_current(
    works_directory: Path,
    index_path: Path,
    corpus_root: Path | None = None,
) -> bool:
    """Return whether the index matches, treating unreadable data as unavailable."""

    try:
        return check_index_current(works_directory, index_path, corpus_root)
    except (IndexBuildError, OSError, sqlite3.DatabaseError):
        return False
