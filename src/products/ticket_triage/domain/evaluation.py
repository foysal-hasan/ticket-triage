"""How often the verdicts agree with labels that people gave."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass

MAX_BURIED = 100
type Pairs = Mapping[tuple[str, str], int]  # (label, verdict) and how many tickets have both


@dataclass(frozen=True)
class ClassScore:
    precision: float | None
    recall: float | None
    support: int


@dataclass(frozen=True)
class FieldScore:
    n: int
    accuracy: float
    classes: Mapping[str, ClassScore]


@dataclass(frozen=True)
class Buried:
    key: str
    subject: str
    label: str
    urgency: str


@dataclass(frozen=True)
class Evaluation:
    urgency: FieldScore | None
    category: FieldScore | None
    sentiment: FieldScore | None
    buried: Collection[Buried]  # labelled high or critical, ranked normal or low
    buried_count: int
    false_alarms: int  # the other way round
    unknown_labels: Collection[str]


def score(pairs: Pairs) -> FieldScore | None:
    total = sum(pairs.values())
    if not total:
        return None
    classes = {}
    for name in sorted({x for pair in pairs for x in pair}):
        hit = pairs.get((name, name), 0)
        predicted = sum(n for (_, verdict), n in pairs.items() if verdict == name)
        actual = sum(n for (label, _), n in pairs.items() if label == name)
        classes[name] = ClassScore(
            hit / predicted if predicted else None, hit / actual if actual else None, actual
        )
    correct = sum(n for (label, verdict), n in pairs.items() if label == verdict)
    return FieldScore(total, correct / total, classes)


def split_known(pairs: Pairs, known: Collection[str]) -> tuple[Pairs, set[str]]:
    """Labels such as "P1" cannot be compared, so they are named instead of counted as mistakes."""
    unknown = {label for label, _ in pairs} - set(known)
    return {pair: n for pair, n in pairs.items() if pair[0] not in unknown}, unknown
