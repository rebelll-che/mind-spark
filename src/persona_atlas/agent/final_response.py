"""Parse and validate the Agent's final JSON response."""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Any, Mapping

from persona_atlas.retrieval.search import CorpusFragment


_FRAGMENT_ID = re.compile(r"frag_[0-9a-f]{16}")
_QUOTED_TEXT = re.compile(r'“([^”]+)”|"([^"]+)"|‘([^’]+)’')
_EVIDENCE_KINDS = {"direct", "synthesis", "inference"}


class FinalResponseError(ValueError):
    """Raised when a final model response is unsafe to save or display."""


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
            raise FinalResponseError(f"final JSON contains duplicate field: {key}")
        result[key] = value
    return result


def _decode(raw: str) -> dict[str, Any]:
    try:
        value = json.loads(raw, object_pairs_hook=_unique_object)
    except json.JSONDecodeError as error:
        raise FinalResponseError("final content is not valid JSON") from error
    if not isinstance(value, dict):
        raise FinalResponseError("final JSON must be an object")
    if set(value) != {"answer", "evidence"}:
        raise FinalResponseError(
            "final JSON top-level fields must be answer and evidence"
        )
    return value


def _quotes_covering_claim(answer: str, claim: str) -> tuple[str, ...]:
    claim_start = answer.find(claim)
    claim_end = claim_start + len(claim)
    quotes: list[str] = []
    for match in _QUOTED_TEXT.finditer(answer):
        quoted = next(group for group in match.groups() if group is not None)
        if (
            match.start() <= claim_start < match.end()
            or match.start() < claim_end <= match.end()
            or (claim_start <= match.start() and match.end() <= claim_end)
        ):
            quotes.append(quoted)
    return tuple(quotes)


def _claim_overlaps_range(
    answer: str,
    claim: str,
    start: int,
    end: int,
) -> bool:
    search_from = 0
    while True:
        claim_start = answer.find(claim, search_from)
        if claim_start < 0:
            return False
        claim_end = claim_start + len(claim)
        if claim_start < end and start < claim_end:
            return True
        search_from = claim_start + 1


def _parse_claim(
    value: Any,
    *,
    answer: str,
    visible_fragments: Mapping[str, CorpusFragment],
) -> EvidenceClaim:
    if not isinstance(value, dict):
        raise FinalResponseError("each evidence item must be an object")
    if set(value) != {"claim_text", "type", "fragment_ids"}:
        raise FinalResponseError("evidence item fields are invalid")

    claim_text = value["claim_text"]
    kind = value["type"]
    fragment_ids = value["fragment_ids"]
    if not isinstance(claim_text, str) or not claim_text.strip():
        raise FinalResponseError("claim_text must be non-empty text")
    if claim_text not in answer:
        raise FinalResponseError("claim_text must occur verbatim in answer")
    if kind not in _EVIDENCE_KINDS:
        raise FinalResponseError("evidence type is invalid")
    if (
        not isinstance(fragment_ids, list)
        or not fragment_ids
        or any(not isinstance(identifier, str) for identifier in fragment_ids)
    ):
        raise FinalResponseError("fragment_ids must be a non-empty text array")
    if len(set(fragment_ids)) != len(fragment_ids):
        raise FinalResponseError("fragment_ids must not contain duplicates")

    fragments: list[CorpusFragment] = []
    for identifier in fragment_ids:
        if _FRAGMENT_ID.fullmatch(identifier) is None:
            raise FinalResponseError("fragment_id has an invalid format")
        fragment = visible_fragments.get(identifier)
        if fragment is None:
            raise FinalResponseError("fragment_id was not visible to the model")
        fragments.append(fragment)

    if kind == "direct":
        for quotation in _quotes_covering_claim(answer, claim_text):
            if not any(quotation in fragment.text for fragment in fragments):
                raise FinalResponseError(
                    "direct quotation does not occur in its evidence"
                )
    return EvidenceClaim(
        claim_text=claim_text,
        kind=kind,
        fragments=tuple(fragments),
    )


def parse_final_response(
    raw: str,
    visible_fragments: Mapping[str, CorpusFragment],
    *,
    forbidden_identifiers: set[str] | None = None,
) -> FinalResponse:
    """Return a saveable answer after all deterministic checks pass."""

    value = _decode(raw)
    answer = value["answer"]
    evidence = value["evidence"]
    if not isinstance(answer, str) or not answer.strip():
        raise FinalResponseError("answer must be non-empty text")
    if _FRAGMENT_ID.search(answer) or any(
        value and value in answer for value in (forbidden_identifiers or set())
    ):
        raise FinalResponseError("answer contains an internal identifier")
    if not isinstance(evidence, list):
        raise FinalResponseError("evidence must be an array")
    claims = tuple(
        _parse_claim(
            item,
            answer=answer,
            visible_fragments=visible_fragments,
        )
        for item in evidence
    )
    if claims:
        for match in _QUOTED_TEXT.finditer(answer):
            quotation = next(group for group in match.groups() if group is not None)
            supporting = [
                claim
                for claim in claims
                if _claim_overlaps_range(
                    answer,
                    claim.claim_text,
                    match.start(),
                    match.end(),
                )
            ]
            if not supporting or not any(
                quotation in fragment.text
                for claim in supporting
                for fragment in claim.fragments
            ):
                raise FinalResponseError(
                    "quotation must be covered by evidence and occur in its source"
                )
    return FinalResponse(answer=answer, evidence=claims)
