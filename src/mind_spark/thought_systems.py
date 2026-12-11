"""The thought systems available in this application release."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AuthorInfo:
    monogram: str
    name: str
    works: str


@dataclass(frozen=True, slots=True)
class StarterPrompt:
    icon: str
    question: str


@dataclass(frozen=True, slots=True)
class ThoughtSystem:
    id: str
    name: str
    materials_note: str
    description: str = ""
    badge_text: str = "详情"
    authors: tuple[AuthorInfo, ...] = ()
    summary: str = ""
    starters: tuple[StarterPrompt, ...] = ()


DEFAULT_SUBJECT_ID = "marxism"
THOUGHT_SYSTEMS: tuple[ThoughtSystem, ...] = (
    ThoughtSystem(
        id=DEFAULT_SUBJECT_ID,
        name="马克思主义",
        materials_note="回答的知识与理论依据来自马克思、恩格斯及列宁著作",
        description="围绕物质生产、资本积累、阶级国家与历史唯物主义展开经典原著研读",
        badge_text="134 篇",
        authors=(
            AuthorInfo("马", "马克思", "资本论 · 手稿 等"),
            AuthorInfo("恩", "恩格斯", "反杜林论 · 起源 等"),
            AuthorInfo("列", "列宁", "帝国主义论 · 国家与革命"),
        ),
        summary="收录 134 篇马克思、恩格斯和列宁代表作及合著选文。",
        starters=(
            StarterPrompt("clock", "工作效率提高后，为什么我还是没有更多空闲时间？"),
            StarterPrompt("layers", "列宁为什么从垄断和金融资本谈帝国主义，而非单纯谈战争？"),
            StarterPrompt("compare", "马克思与列宁讨论国家机器时，各自回应了怎样的历史条件？"),
        ),
    ),
)


def list_thought_systems() -> tuple[ThoughtSystem, ...]:
    return THOUGHT_SYSTEMS


def get_thought_system(subject_id: str) -> ThoughtSystem:
    for subject in THOUGHT_SYSTEMS:
        if subject.id == subject_id:
            return subject
    raise ValueError(f"本版不支持该思想体系：{subject_id}")
