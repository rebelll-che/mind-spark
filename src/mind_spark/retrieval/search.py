"""Search the generated corpus index for one Agent run."""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
from pathlib import Path
import sqlite3
from typing import Any, Sequence
from unicodedata import normalize

import jieba


class RetrievalError(RuntimeError):
    """Raised when the prepared corpus cannot be searched safely."""


class SearchQueryError(ValueError):
    """Raised when the tool query contains no searchable text."""


@dataclass(frozen=True, slots=True)
class CorpusFragment:
    fragment_id: str
    text: str
    title: str
    authors: tuple[str, ...]
    contributors: tuple[dict[str, str], ...]
    edition: str
    dates: dict[str, str]
    text_status: str
    heading_path: tuple[str, ...]
    paragraph_start: int
    paragraph_end: int
    character_start: int
    character_end: int
    page_start: int | None
    page_end: int | None
    work_path: str
    source_file: str
    source_sha256: str = ""
    context_before: str = ""
    context_after: str = ""

    def to_tool_dict(self) -> dict[str, Any]:
        """Return the material fields the model is allowed to receive."""

        return {
            "fragment_id": self.fragment_id,
            "text": self.text,
            "title": self.title,
            "authors": list(self.authors),
            "contributors": [dict(value) for value in self.contributors],
            "edition": self.edition,
            "dates": dict(self.dates),
            "text_status": self.text_status,
            "heading_path": list(self.heading_path),
            "paragraph_start": self.paragraph_start,
            "paragraph_end": self.paragraph_end,
            "character_start": self.character_start,
            "character_end": self.character_end,
            "page_start": self.page_start,
            "page_end": self.page_end,
        }

    def to_snapshot_dict(self) -> dict[str, Any]:
        """Return the visible fields plus local source identity for saved evidence."""

        return {
            **self.to_tool_dict(),
            "work_path": self.work_path,
            "source_file": self.source_file,
            "source_sha256": self.source_sha256,
            "context_before": self.context_before,
            "context_after": self.context_after,
        }


@dataclass(frozen=True, slots=True)
class SearchResponse:
    query: str
    fragments: tuple[CorpusFragment, ...]
    corpus_digest: str | None = None

    def to_tool_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "fragments": [fragment.to_tool_dict() for fragment in self.fragments],
        }


_DEFAULT_CANDIDATE_LIMIT = 6
_PER_SEARCH_LIMIT = 3
_HEADING_NUMBER = re.compile(r"^(?:[0-9]+[.、]|第[一二三四五六七八九十百零〇0-9]+[章节篇])\s*")


def _source_name(value: str) -> str:
    return normalize("NFKC", value).strip(" 《》[]【】").casefold()


def _query_terms(query: str) -> tuple[str, ...]:
    stripped = query.strip()
    if not stripped:
        raise SearchQueryError("search query must be non-empty text")
    terms: list[str] = []
    seen: set[str] = set()
    for raw_term in jieba.cut(stripped):
        term = raw_term.strip()
        if not term or not any(character.isalnum() for character in term):
            continue
        key = term.casefold()
        if key in seen:
            continue
        seen.add(key)
        terms.append(term)
    if not terms:
        raise SearchQueryError("search query contains no searchable text")
    return tuple(terms)


def _fts_query(query: str) -> str:
    return " OR ".join(f'"{term.replace(chr(34), chr(34) * 2)}"' for term in _query_terms(query))


def _read_json(value: str, expected_type: type, field: str) -> Any:
    try:
        decoded = json.loads(value)
    except json.JSONDecodeError as error:
        raise RetrievalError(f"corpus index has invalid {field}") from error
    if not isinstance(decoded, expected_type):
        raise RetrievalError(f"corpus index has invalid {field}")
    return decoded


def _row_to_fragment(row: sqlite3.Row) -> CorpusFragment:
    authors = _read_json(row["authors_json"], list, "authors")
    contributors = _read_json(row["contributors_json"], list, "contributors")
    dates = _read_json(row["dates_json"], dict, "dates")
    heading_path = _read_json(row["heading_path_json"], list, "heading path")
    if any(not isinstance(author, str) for author in authors):
        raise RetrievalError("corpus index has invalid authors")
    if any(
        not isinstance(contributor, dict)
        or not isinstance(contributor.get("name"), str)
        or not isinstance(contributor.get("role"), str)
        for contributor in contributors
    ):
        raise RetrievalError("corpus index has invalid contributors")
    if any(not isinstance(value, str) for value in dates.values()):
        raise RetrievalError("corpus index has invalid dates")
    if any(not isinstance(heading, str) for heading in heading_path):
        raise RetrievalError("corpus index has invalid heading path")
    return CorpusFragment(
        fragment_id=row["fragment_id"],
        text=row["text"],
        title=row["title"],
        authors=tuple(authors),
        contributors=tuple(
            {"name": value["name"], "role": value["role"]}
            for value in contributors
        ),
        edition=row["edition"],
        dates={str(name): value for name, value in dates.items()},
        text_status=row["text_status"],
        heading_path=tuple(heading_path),
        paragraph_start=row["paragraph_start"],
        paragraph_end=row["paragraph_end"],
        character_start=row["character_start"],
        character_end=row["character_end"],
        page_start=row["page_start"],
        page_end=row["page_end"],
        work_path=row["work_path"],
        source_file=row["source_file"],
        source_sha256=row["source_sha256"],
    )


def search_index(
    index_path: Path,
    query: str,
    *,
    limit: int = _DEFAULT_CANDIDATE_LIMIT,
) -> tuple[CorpusFragment, ...]:
    """Rank exact work and heading matches before BM25 body matches."""

    if limit < 1:
        return ()
    fts_query = _fts_query(query)
    source_query = _source_name(query)
    has_heading_number = _HEADING_NUMBER.match(source_query) is not None

    def heading_name(value: str) -> str:
        name = _source_name(value)
        if not has_heading_number:
            name = _source_name(_HEADING_NUMBER.sub("", name))
        return name

    try:
        connection = sqlite3.connect(
            f"{index_path.resolve().as_uri()}?mode=ro",
            uri=True,
        )
        connection.row_factory = sqlite3.Row
        connection.create_function("source_name", 1, _source_name, deterministic=True)
        connection.create_function("heading_name", 1, heading_name, deterministic=True)
        try:
            rows = connection.execute(
                """
                WITH ranked AS (
                    SELECT fragment_id, MIN(rank) AS relevance
                    FROM fragments_fts
                    WHERE fragments_fts MATCH ?
                    GROUP BY fragment_id
                ), candidates AS (
                    SELECT fragments.*, ranked.relevance,
                        CASE
                            WHEN EXISTS (
                                SELECT 1 FROM json_each(fragments.heading_path_json) AS heading
                                WHERE heading_name(heading.value) = ?
                            ) THEN 2
                            WHEN source_name(fragments.title) = ? THEN 1
                            ELSE 0
                        END AS location_match
                    FROM fragments
                    LEFT JOIN ranked USING (fragment_id)
                )
                SELECT * FROM candidates
                WHERE location_match > 0 OR relevance IS NOT NULL
                ORDER BY location_match DESC, relevance IS NULL, relevance,
                         CASE WHEN location_match > 0 THEN character_start END, fragment_id
                LIMIT ?
                """,
                (fts_query, heading_name(query), source_query, limit),
            ).fetchall()
            fragments = tuple(_row_to_fragment(row) for row in rows)
        finally:
            connection.close()
    except sqlite3.Error as error:
        raise RetrievalError(f"corpus search failed: {error}") from error
    return fragments


def read_corpus_digest(index_path: Path) -> str:
    """Return the content digest recorded by the current search index."""

    try:
        connection = sqlite3.connect(
            f"{index_path.resolve().as_uri()}?mode=ro",
            uri=True,
        )
        try:
            row = connection.execute(
                "SELECT value FROM index_metadata WHERE key = 'corpus_digest'"
            ).fetchone()
        finally:
            connection.close()
    except sqlite3.Error as error:
        raise RetrievalError(f"corpus metadata could not be read: {error}") from error
    if row is None or not isinstance(row[0], str) or not row[0]:
        raise RetrievalError("corpus index has no valid content digest")
    return row[0]


def load_fragments(
    index_path: Path,
    fragment_ids: Sequence[str],
) -> dict[str, CorpusFragment]:
    """Load current fragments by their one public internal identifier."""

    unique_ids = tuple(dict.fromkeys(fragment_ids))
    if not unique_ids:
        return {}
    placeholders = ",".join("?" for _ in unique_ids)
    try:
        connection = sqlite3.connect(
            f"{index_path.resolve().as_uri()}?mode=ro",
            uri=True,
        )
        connection.row_factory = sqlite3.Row
        try:
            rows = connection.execute(
                f"SELECT * FROM fragments WHERE fragment_id IN ({placeholders})",
                unique_ids,
            ).fetchall()
            fragments = tuple(_row_to_fragment(row) for row in rows)
        finally:
            connection.close()
    except sqlite3.Error as error:
        raise RetrievalError(f"corpus fragments could not be read: {error}") from error
    found = {fragment.fragment_id: fragment for fragment in fragments}
    return {
        identifier: found[identifier]
        for identifier in unique_ids
        if identifier in found
    }


class SearchSession:
    """Track search calls and unique material for one user message."""

    def __init__(self, index_path: Path) -> None:
        self._index_path = index_path
        self._corpus_digest: str | None = None
        self._seen_fragment_ids: set[str] = set()

    def search(self, query: str) -> SearchResponse:
        if self._corpus_digest is None:
            self._corpus_digest = read_corpus_digest(self._index_path)

        candidate_limit = _DEFAULT_CANDIDATE_LIMIT + len(self._seen_fragment_ids)
        candidates = search_index(self._index_path, query, limit=candidate_limit)
        new_fragments = tuple(
            fragment
            for fragment in candidates
            if fragment.fragment_id not in self._seen_fragment_ids
        )[:_PER_SEARCH_LIMIT]
        self._seen_fragment_ids.update(
            fragment.fragment_id for fragment in new_fragments
        )
        return SearchResponse(
            query=query.strip(),
            fragments=new_fragments,
            corpus_digest=self._corpus_digest,
        )
