import json

import pytest

from mind_spark.agent.final_response import (
    FinalResponseError,
    parse_final_response,
)
from mind_spark.retrieval.search import CorpusFragment


def fragment(identifier: str, text: str) -> CorpusFragment:
    return CorpusFragment(
        fragment_id=identifier,
        text=text,
        title="测试作品",
        authors=("卡尔·马克思",),
        contributors=(),
        edition="测试版",
        dates={"written": "1844"},
        text_status="complete",
        heading_path=("第一章",),
        paragraph_start=1,
        paragraph_end=1,
        character_start=0,
        character_end=len(text),
        page_start=1,
        page_end=1,
        work_path="works/test.md",
        source_file="originals/test.pdf",
    )


def test_markdown_citations_keep_positions_and_deduplicate_material() -> None:
    identifier = "frag_1234567890abcdef"
    item = fragment(identifier, "原文")
    raw = f"第一句话。[^{identifier}]\n\n第二句话。[^{identifier}]"

    response = parse_final_response(raw, {identifier: item})

    assert response.answer == raw
    assert len(response.evidence) == 1
    assert response.evidence[0].claim_text == ""
    assert response.evidence[0].kind == "citation"
    assert response.evidence[0].fragments == (item,)


def test_markdown_citations_preserve_first_source_order() -> None:
    first = fragment("frag_1111111111111111", "第一段")
    second = fragment("frag_2222222222222222", "第二段")
    raw = (
        f"观点。[^{second.fragment_id}][^{first.fragment_id}]\n\n"
        f"继续。[^{second.fragment_id}]"
    )

    response = parse_final_response(raw, {first.fragment_id: first, second.fragment_id: second})

    assert [claim.fragments[0].fragment_id for claim in response.evidence] == [
        second.fragment_id, first.fragment_id,
    ]


def test_plain_markdown_without_citations_has_empty_evidence() -> None:
    response = parse_final_response("你好，今天想聊些什么？", {})

    assert response.answer == "你好，今天想聊些什么？"
    assert response.evidence == ()


@pytest.mark.parametrize("raw", [
    "观点。[^frag_bad]",
    "观点。[^frag_1234567890abcdef",
    "观点。[^f1234567890abcdef]",
    "观点。[^f_1234567890abcdef]",
    "观点。[^f1234567890abcdef]随后。[^frag_1234567890abcdef]",
])
def test_markdown_rejects_malformed_material_marker(raw: str) -> None:
    from mind_spark.agent.final_response import ResponseFormatError

    with pytest.raises(ResponseFormatError, match="citation"):
        parse_final_response(raw, {})


def test_markdown_rejects_unseen_source_and_unmarked_internal_ids() -> None:
    with pytest.raises(FinalResponseError, match="visible"):
        parse_final_response("观点。[^frag_1234567890abcdef]", {})
    with pytest.raises(FinalResponseError, match="internal identifier"):
        parse_final_response("请看 frag_1234567890abcdef。", {})


def test_parse_final_response_accepts_answer_and_visible_evidence() -> None:
    item = fragment("frag_1234567890abcdef", "劳动的对象是人的类生活的对象化。")
    raw = json.dumps(
        {
            "answer": "马克思写道：“劳动的对象是人的类生活的对象化。”",
            "evidence": [
                {
                    "claim_text": "劳动的对象是人的类生活的对象化",
                    "type": "direct",
                    "fragment_ids": [item.fragment_id],
                }
            ],
        },
        ensure_ascii=False,
    )

    response = parse_final_response(raw, {item.fragment_id: item})

    assert response.answer.startswith("马克思写道")
    assert response.evidence[0].kind == "direct"
    assert response.evidence[0].fragments == (item,)


@pytest.mark.parametrize(
    ("wire_text", "expected"),
    [
        ("第一行\n第二行", "第一行\n第二行"),
        ("第一行\r\n第二行\t末尾", "第一行\r\n第二行\t末尾"),
        ("前\x00后", "前\x00后"),
        (r"第一行\n第二行", "第一行\n第二行"),
        (r"第一行\\n第二行", r"第一行\n第二行"),
    ],
)
def test_final_response_preserves_control_characters_and_escape_meanings(
    wire_text: str, expected: str,
) -> None:
    item = fragment("frag_1234567890abcdef", "材料原文")
    # Deliberately build model output without json.dumps escaping the characters.
    raw = (
        '{"answer":"' + wire_text + '","evidence":[{"claim_text":"'
        + wire_text + '","type":"direct","fragment_ids":["'
        + item.fragment_id + '"]}]}'
    )

    response = parse_final_response(raw, {item.fragment_id: item})

    assert response.answer == expected
    assert response.evidence[0].claim_text == expected
    assert response.evidence[0].fragments == (item,)


@pytest.mark.parametrize(
    "raw",
    [
        '{"answer":"第一行\n第二行","evidence":[]',
        '{"answer":"第一行\n第二行"其他文字","evidence":[]}',
        r'{"answer":"错误\q转义","evidence":[]}',
        " " * 356,
    ],
)
def test_control_character_compatibility_does_not_repair_other_json_errors(
    raw: str,
) -> None:
    with pytest.raises(FinalResponseError, match="not valid JSON"):
        parse_final_response(raw, {})


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"answer": "你好"}, "evidence"),
        ({"answer": "", "evidence": []}, "answer"),
        ({"answer": "你好", "evidence": {},}, "evidence"),
    ],
)
def test_parse_final_response_rejects_invalid_top_level(
    payload: dict[str, object], message: str
) -> None:
    with pytest.raises(FinalResponseError, match=message):
        parse_final_response(json.dumps(payload, ensure_ascii=False), {})


def test_parse_final_response_rejects_invalid_or_invisible_material() -> None:
    valid_id = "frag_1234567890abcdef"
    visible = {valid_id: fragment(valid_id, "可见材料")}

    invalid_items = [
        {"claim_text": "判断", "type": "direct", "fragment_ids": None},
        {"claim_text": "判断", "type": "unknown", "fragment_ids": [valid_id]},
        {"claim_text": "判断", "type": "direct", "fragment_ids": ["bad"]},
        {
            "claim_text": "判断",
            "type": "direct",
            "fragment_ids": ["frag_ffffffffffffffff"],
        },
    ]
    for item in invalid_items:
        raw = json.dumps({"answer": "这里有一个判断", "evidence": [item]})
        with pytest.raises(FinalResponseError):
            parse_final_response(raw, visible)


@pytest.mark.parametrize("invalid_kind", [[], {}, 1, None])
def test_non_text_evidence_type_is_a_final_response_error(invalid_kind) -> None:
    identifier = "frag_1234567890abcdef"
    visible = {identifier: fragment(identifier, "材料")}
    raw = json.dumps(
        {
            "answer": "判断",
            "evidence": [
                {
                    "claim_text": "判断",
                    "type": invalid_kind,
                    "fragment_ids": [identifier],
                }
            ],
        }
    )

    with pytest.raises(FinalResponseError, match="type"):
        parse_final_response(raw, visible)


def test_parse_final_response_accepts_claim_text_not_in_answer() -> None:
    identifier = "frag_1234567890abcdef"
    visible = {identifier: fragment(identifier, "材料")}
    response = parse_final_response(
        json.dumps(
            {
                "answer": "回答正文",
                "evidence": [
                    {
                        "claim_text": "另一个判断",
                        "type": "direct",
                        "fragment_ids": [identifier],
                    }
                ],
            }
        ),
        visible,
    )

    assert response.answer == "回答正文"
    assert response.evidence[0].claim_text == "另一个判断"
    assert response.evidence[0].fragments == (visible[identifier],)


def test_parse_final_response_rejects_internal_ids() -> None:
    identifier = "frag_1234567890abcdef"
    visible = {identifier: fragment(identifier, "材料")}

    with pytest.raises(FinalResponseError, match="internal"):
        parse_final_response(
            json.dumps({"answer": f"参见 {identifier}", "evidence": []}),
            visible,
        )


def test_final_response_ignores_extra_fields_and_deduplicates_fragment_ids() -> None:
    identifier = "frag_1234567890abcdef"
    item = fragment(identifier, "材料原文")
    raw = json.dumps(
        {
            "answer": "这是材料支持的判断。",
            "evidence": [
                {
                    "claim_text": "材料支持的判断",
                    "type": "direct",
                    "fragment_ids": [identifier, identifier],
                    "unused": "ignored",
                }
            ],
            "unused": True,
        },
        ensure_ascii=False,
    )

    response = parse_final_response(raw, {identifier: item})

    assert response.evidence[0].fragments == (item,)


def test_duplicate_json_fields_are_rejected() -> None:
    raw = '{"answer":"第一段","answer":"第二段","evidence":[]}'

    with pytest.raises(FinalResponseError, match="duplicate"):
        parse_final_response(raw, {})


def test_tool_call_identifier_is_rejected_from_final_answer() -> None:
    call_id = "call_sensitive_123"
    raw = json.dumps({"answer": f"内部编号 {call_id}", "evidence": []})

    with pytest.raises(FinalResponseError, match="internal"):
        parse_final_response(raw, {}, forbidden_identifiers={call_id})


@pytest.mark.parametrize("identifier", ["frag_1234567890abcdef", "old_tool_call"])
def test_claim_text_rejects_internal_identifiers(identifier: str) -> None:
    material = fragment("frag_1234567890abcdef", "材料")
    raw = json.dumps({
        "answer": "回答正文",
        "evidence": [{
            "claim_text": f"参考 {identifier}",
            "type": "direct",
            "fragment_ids": [material.fragment_id],
        }],
    })
    with pytest.raises(FinalResponseError, match="internal"):
        parse_final_response(
            raw, {material.fragment_id: material},
            forbidden_identifiers={"old_tool_call"},
        )


@pytest.mark.parametrize("kind", ["direct", "synthesis", "inference"])
def test_quote_text_is_not_compared_character_by_character_with_source(kind: str) -> None:
    identifier = "frag_1234567890abcdef"
    visible = {identifier: fragment(identifier, "原文并没有这句话")}
    raw = json.dumps(
        {
            "answer": "可以概括为：“并不存在的引文。”",
            "evidence": [
                {
                    "claim_text": "可以概括为",
                    "type": kind,
                    "fragment_ids": [identifier],
                }
            ],
        },
        ensure_ascii=False,
    )

    response = parse_final_response(raw, visible)

    assert response.evidence[0].kind == kind

@pytest.mark.parametrize("include_supported_claim", [True, False])
def test_empty_fragment_list_does_not_discard_the_answer(include_supported_claim) -> None:
    item = fragment("frag_1234567890abcdef", "劳动产品属于工人之外的他人。")
    supported = {"claim_text": item.text, "type": "direct", "fragment_ids": [item.fragment_id]}
    unsupported = {"claim_text": "现有材料无法确定工资损失比例。", "type": "synthesis", "fragment_ids": []}
    answer = item.text + unsupported["claim_text"]
    evidence = [supported, unsupported] if include_supported_claim else [unsupported]

    result = parse_final_response(
        json.dumps({"answer": answer, "evidence": evidence}), {item.fragment_id: item}
    )

    assert result.answer == answer
    assert [claim.fragments for claim in result.evidence] == (
        [(item,)] if include_supported_claim else []
    )
