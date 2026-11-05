"""Parse Markdown citations and previously supported JSON responses."""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Any, Mapping

from mind_spark.retrieval.search import CorpusFragment


_FRAGMENT_ID = re.compile(r"frag_[0-9a-f]{16}")
CITATION_MARKER = re.compile(r"\[\^(frag_[0-9a-f]{16})\]")
_EVIDENCE_KINDS = {"direct", "synthesis", "inference"}


class FinalResponseError(ValueError):
    """Raised when a final model response is unsafe to save or display."""


class ResponseFormatError(FinalResponseError):
    """An invalid response format can be retried without changing facts."""


@dataclass(frozen=True, slots=True)
class EvidenceClaim:
    claim_text: str
    kind: str
    fragments: tuple[CorpusFragment, ...]


@dataclass(frozen=True, slots=True)
class FinalResponse:
    answer: str
    evidence: tuple[EvidenceClaim, ...]


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ResponseFormatError(f"final JSON contains duplicate field: {key}")
        result[key] = value
    return result


def _decode(raw: str) -> dict[str, Any]:
    try:
        # Some model responses contain literal newlines inside JSON strings.
        value = json.loads(raw, strict=False, object_pairs_hook=_unique_object)
    except json.JSONDecodeError as error:
        raise ResponseFormatError("final content is not valid JSON") from error
    if not isinstance(value, dict):
        raise ResponseFormatError("final JSON must be an object")
    if not {"answer", "evidence"}.issubset(value):
        raise ResponseFormatError(
            "final JSON must contain answer and evidence"
        )
    return value


def _parse_claim(
    value: Any,
    *,
    visible_fragments: Mapping[str, CorpusFragment],
    forbidden_identifiers: set[str],
) -> EvidenceClaim | None:
    if not isinstance(value, dict):
        raise ResponseFormatError("each evidence item must be an object")
    if not {"claim_text", "type", "fragment_ids"}.issubset(value):
        raise ResponseFormatError("evidence item fields are invalid")

    claim_text = value["claim_text"]
    kind = value["type"]
    fragment_ids = value["fragment_ids"]
    if not isinstance(claim_text, str) or not claim_text.strip():
        raise ResponseFormatError("claim_text must be non-empty text")
    _check_display_identifiers(claim_text, "claim_text", forbidden_identifiers)
    if not isinstance(kind, str) or kind not in _EVIDENCE_KINDS:
        raise ResponseFormatError("evidence type is invalid")
    if (
        not isinstance(fragment_ids, list)
        or any(not isinstance(identifier, str) for identifier in fragment_ids)
    ):
        raise ResponseFormatError("fragment_ids must be a text array")
    if not fragment_ids:
        return None
    fragment_ids = list(dict.fromkeys(fragment_ids))

    fragments: list[CorpusFragment] = []
    for identifier in fragment_ids:
        if _FRAGMENT_ID.fullmatch(identifier) is None:
            raise FinalResponseError("fragment_id has an invalid format")
        fragment = visible_fragments.get(identifier)
        if fragment is None:
            raise FinalResponseError("fragment_id was not visible to the model")
        fragments.append(fragment)

    return EvidenceClaim(
        claim_text=claim_text,
        kind=kind,
        fragments=tuple(fragments),
    )


def _check_display_identifiers(text: str, field: str, identifiers: set[str]) -> None:
    if _FRAGMENT_ID.search(text) or any(value and value in text for value in identifiers):
        raise FinalResponseError(f"{field} contains an internal identifier")


def parse_final_response(
    raw: str,
    visible_fragments: Mapping[str, CorpusFragment],
    *,
    forbidden_identifiers: set[str] | None = None,
) -> FinalResponse:
    """Return a saveable answer after all deterministic checks pass."""

    if raw.strip() and not raw.lstrip().startswith("{"):
        return _parse_markdown(raw, visible_fragments, forbidden_identifiers or set())

    value = _decode(raw)
    answer = value["answer"]
    evidence = value["evidence"]
    if not isinstance(answer, str) or not answer.strip():
        raise ResponseFormatError("answer must be non-empty text")
    _check_display_identifiers(answer, "answer", forbidden_identifiers or set())
    if not isinstance(evidence, list):
        raise ResponseFormatError("evidence must be an array")
    claims = []
    for item in evidence:
        claim = _parse_claim(
            item,
            visible_fragments=visible_fragments,
            forbidden_identifiers=forbidden_identifiers or set(),
        )
        if claim is not None:
            claims.append(claim)
    return FinalResponse(answer=answer, evidence=tuple(claims))


def _parse_markdown(
    raw: str,
    visible_fragments: Mapping[str, CorpusFragment],
    forbidden_identifiers: set[str],
) -> FinalResponse:
    plain = CITATION_MARKER.sub("", raw)
    if "[^frag_" in plain:
        raise ResponseFormatError("citation marker is malformed")
    if not plain.strip():
        raise ResponseFormatError("answer must be non-empty text")
    _check_display_identifiers(plain, "answer", forbidden_identifiers)
    claims: dict[str, EvidenceClaim] = {}
    for match in CITATION_MARKER.finditer(raw):
        identifier = match.group(1)
        fragment = visible_fragments.get(identifier)
        if fragment is None:
            raise FinalResponseError("fragment_id was not visible to the model")
        claims.setdefault(identifier, EvidenceClaim("", "citation", (fragment,)))
    return FinalResponse(answer=raw, evidence=tuple(claims.values()))
