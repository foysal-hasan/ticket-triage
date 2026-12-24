"""Tickets, how urgent they are, and the saved runs they belong to."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from uuid import UUID


class Urgency(StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    CRITICAL = "critical"

    @property
    def rank(self) -> int:
        return list(Urgency).index(self)

    @property
    def is_urgent(self) -> bool:
        return self.rank >= Urgency.HIGH.rank


class Sentiment(StrEnum):
    NEGATIVE = "negative"
    NEUTRAL = "neutral"
    POSITIVE = "positive"


class Source(StrEnum):
    RULES = "rules"
    AI = "ai"


class Status(StrEnum):
    WORKING = "working"
    READY = "ready"
    FAILED = "failed"


class AiStatus(StrEnum):
    NONE = "none"
    WORKING = "working"
    READY = "ready"
    FAILED = "failed"


@dataclass(frozen=True)
class Ticket:
    key: str  # The id in the customer's helpdesk.
    subject: str
    body: str
    labels: Mapping[str, str] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return f"{self.subject}\n{self.body}"


@dataclass(frozen=True)
class Verdict:
    urgency: Urgency
    category: str
    sentiment: Sentiment
    score: int
    floor: Urgency
    evidence: Sequence[str]
    unsure: bool = False
    source: Source = Source.RULES
    notes: Sequence[str] = ()

    @property
    def priority(self) -> int:
        return priority(self.urgency, self.unsure, self.score)


@dataclass(frozen=True)
class Triaged:
    """A saved ticket. `decided` is the urgency a person gave it, which wins over the verdict."""

    id: UUID
    ticket: Ticket
    verdict: Verdict
    decided: Urgency | None
    decided_by: str | None
    priority: int


@dataclass(frozen=True)
class RunInfo:
    id: UUID
    name: str
    status: Status
    error: str | None
    tickets: int
    ai_status: AiStatus
    ai_error: str | None
    created_by: str
    created_at: datetime


@dataclass(frozen=True)
class Run(RunInfo):
    ai_step: int  # Grows with every start and batch of the AI pass, so a repeated job changes nothing.
    ai_read: int
    by_urgency: Mapping[Urgency, int]
    unsure: int


def priority(urgency: Urgency, unsure: bool, score: int) -> int:
    """Sort key of the queue: urgency, then certain before unsure, then the score of the rules."""
    return urgency.rank * 1000 + (0 if unsure else 500) + max(0, min(score + 100, 499))
