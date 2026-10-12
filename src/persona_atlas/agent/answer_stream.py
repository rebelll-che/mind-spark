"""Incrementally expose only the decoded answer from final JSON content."""

from __future__ import annotations

import re

from persona_atlas.agent.final_response import FinalResponseError


_FRAGMENT_ID = re.compile(r"frag_[0-9a-f]{16}")
_ID_LENGTH = len("frag_") + 16
_ESCAPES = {
    '"': '"',
    "\\": "\\",
    "/": "/",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}


class AnswerStreamDecoder:
    """Read JSON chunks while keeping evidence and internal IDs hidden."""

    def __init__(self, forbidden_identifiers: set[str] | None = None) -> None:
        self._depth = 0
        self._expect_top_key = False
        self._pending_key: str | None = None
        self._awaiting_top_value: str | None = None
        self._in_string = False
        self._string_kind = "other"
        self._string_value: list[str] = []
        self._escaped = False
        self._unicode_digits: str | None = None
        self._high_surrogate: int | None = None
        self._answer_started = False
        self._answer_complete = False
        self._safe_buffer = ""
        self._forbidden_identifiers = {
            value for value in (forbidden_identifiers or set()) if value
        }
        longest = max(
            [_ID_LENGTH, *(len(value) for value in self._forbidden_identifiers)]
        )
        self._safe_suffix_length = longest - 1

    def _start_string(self) -> None:
        self._in_string = True
        self._string_value = []
        self._escaped = False
        self._unicode_digits = None
        self._high_surrogate = None
        if self._depth == 1 and self._expect_top_key:
            self._string_kind = "key"
        elif self._depth == 1 and self._awaiting_top_value == "answer":
            if self._answer_started:
                raise FinalResponseError("final JSON contains a duplicate answer field")
            self._string_kind = "answer"
            self._answer_started = True
            self._awaiting_top_value = None
        else:
            self._string_kind = "other"
            if self._depth == 1:
                self._awaiting_top_value = None

    def _append_decoded(self, character: str) -> str:
        if self._string_kind == "key":
            self._string_value.append(character)
            return ""
        if self._string_kind != "answer":
            return ""
        self._safe_buffer += character
        if _FRAGMENT_ID.search(self._safe_buffer) or any(
            value in self._safe_buffer for value in self._forbidden_identifiers
        ):
            raise FinalResponseError("answer contains an internal identifier")
        safe_count = len(self._safe_buffer) - self._safe_suffix_length
        if safe_count <= 0:
            return ""
        visible = self._safe_buffer[:safe_count]
        self._safe_buffer = self._safe_buffer[safe_count:]
        return visible

    def _append_code_point(self, code_point: int) -> str:
        if 0xD800 <= code_point <= 0xDBFF:
            if self._high_surrogate is not None:
                raise FinalResponseError("answer JSON contains invalid Unicode")
            self._high_surrogate = code_point
            return ""
        if 0xDC00 <= code_point <= 0xDFFF:
            if self._high_surrogate is None:
                raise FinalResponseError("answer JSON contains invalid Unicode")
            high = self._high_surrogate
            self._high_surrogate = None
            combined = 0x10000 + ((high - 0xD800) << 10) + code_point - 0xDC00
            return self._append_decoded(chr(combined))
        if self._high_surrogate is not None:
            raise FinalResponseError("answer JSON contains invalid Unicode")
        return self._append_decoded(chr(code_point))

    def _finish_string(self) -> None:
        if self._high_surrogate is not None:
            raise FinalResponseError("answer JSON contains invalid Unicode")
        self._in_string = False
        if self._string_kind == "key":
            self._pending_key = "".join(self._string_value)
            self._expect_top_key = False
        elif self._string_kind == "answer":
            self._answer_complete = True

    def _feed_string_character(self, character: str) -> str:
        if self._unicode_digits is not None:
            if character not in "0123456789abcdefABCDEF":
                raise FinalResponseError("answer JSON contains an invalid escape")
            self._unicode_digits += character
            if len(self._unicode_digits) < 4:
                return ""
            digits = self._unicode_digits
            self._unicode_digits = None
            return self._append_code_point(int(digits, 16))

        if self._escaped:
            self._escaped = False
            if character == "u":
                self._unicode_digits = ""
                return ""
            decoded = _ESCAPES.get(character)
            if decoded is None:
                raise FinalResponseError("answer JSON contains an invalid escape")
            return self._append_decoded(decoded)
        if character == "\\":
            self._escaped = True
            return ""
        if character == '"':
            self._finish_string()
            return ""
        if ord(character) < 0x20:
            raise FinalResponseError("answer JSON contains a control character")
        return self._append_decoded(character)

    def feed(self, chunk: str) -> str:
        """Consume one raw JSON chunk and return newly safe answer text."""

        visible: list[str] = []
        for character in chunk:
            if self._in_string:
                visible.append(self._feed_string_character(character))
                continue
            if character == '"':
                self._start_string()
            elif character == "{":
                self._depth += 1
                if self._depth == 1:
                    self._expect_top_key = True
            elif character in "[":
                self._depth += 1
                if self._depth == 2:
                    self._awaiting_top_value = None
            elif character in "}]":
                self._depth -= 1
            elif character == ":" and self._depth == 1:
                self._awaiting_top_value = self._pending_key
                self._pending_key = None
            elif character == "," and self._depth == 1:
                self._expect_top_key = True
                self._awaiting_top_value = None
        return "".join(visible)

    def finish(self) -> str:
        """Flush the last safe characters after a complete answer string."""

        if not self._answer_started or not self._answer_complete:
            raise FinalResponseError("stream did not contain a complete answer string")
        if _FRAGMENT_ID.search(self._safe_buffer) or any(
            value in self._safe_buffer for value in self._forbidden_identifiers
        ):
            raise FinalResponseError("answer contains an internal identifier")
        visible = self._safe_buffer
        self._safe_buffer = ""
        return visible
