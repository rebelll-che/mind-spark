import json

import pytest

from persona_atlas.agent.answer_stream import AnswerStreamDecoder
from persona_atlas.agent.final_response import FinalResponseError


def decode_one_character_at_a_time(raw: str) -> str:
    decoder = AnswerStreamDecoder()
    visible: list[str] = []
    for character in raw:
        visible.append(decoder.feed(character))
    visible.append(decoder.finish())
    return "".join(visible)


def test_stream_decodes_only_answer_regardless_of_field_order() -> None:
    payload = {
        "evidence": [
            {
                "claim_text": "不会显示",
                "type": "direct",
                "fragment_ids": ["frag_1234567890abcdef"],
            }
        ],
        "answer": '正文里可以写 "evidence"，也可以换行\n继续。',
    }
    raw = json.dumps(payload, ensure_ascii=True)

    assert decode_one_character_at_a_time(raw) == payload["answer"]


def test_stream_handles_escaped_quote_backslash_and_unicode() -> None:
    payload = {
        "answer": "引号：\"；反斜杠：\\；中文：劳动。",
        "evidence": [],
    }
    raw = json.dumps(payload, ensure_ascii=True)

    assert decode_one_character_at_a_time(raw) == payload["answer"]


def test_stream_never_emits_internal_fragment_id_even_across_chunks() -> None:
    identifier = "frag_1234567890abcdef"
    raw = json.dumps(
        {"answer": f"不能展示 {identifier} 给用户", "evidence": []}
    )
    decoder = AnswerStreamDecoder()
    visible = ""

    with pytest.raises(FinalResponseError, match="internal"):
        for character in raw:
            visible += decoder.feed(character)
        visible += decoder.finish()

    assert identifier not in visible


def test_stream_requires_a_complete_answer_string() -> None:
    decoder = AnswerStreamDecoder()
    decoder.feed('{"answer":"没有结束')

    with pytest.raises(FinalResponseError, match="complete answer"):
        decoder.finish()


def test_stream_rejects_a_second_answer_field_before_emitting_it() -> None:
    raw = '{"answer":"第一段","answer":"第二段","evidence":[]}'
    decoder = AnswerStreamDecoder()
    visible = ""

    with pytest.raises(FinalResponseError, match="duplicate answer"):
        for character in raw:
            visible += decoder.feed(character)

    assert "第二段" not in visible


def test_stream_never_emits_a_current_tool_call_identifier() -> None:
    call_id = "call_sensitive_123"
    raw = json.dumps({"answer": f"内部编号 {call_id}", "evidence": []})
    decoder = AnswerStreamDecoder(forbidden_identifiers={call_id})
    visible = ""

    with pytest.raises(FinalResponseError, match="internal"):
        for character in raw:
            visible += decoder.feed(character)

    assert call_id not in visible
