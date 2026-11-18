"""The thought systems available in this application release."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ThoughtSystem:
    id: str
    name: str
    materials_note: str


DEFAULT_SUBJECT_ID = "marxism"
THOUGHT_SYSTEMS = (
    ThoughtSystem(
        DEFAULT_SUBJECT_ID,
        "马克思主义",
        "回答的知识与理论依据来自马克思、恩格斯及列宁著作",
    ),
)


def get_thought_system(subject_id: str) -> ThoughtSystem:
    for subject in THOUGHT_SYSTEMS:
        if subject.id == subject_id:
            return subject
    raise ValueError(f"本版不支持该思想体系：{subject_id}")
