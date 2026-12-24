"""Request and response shapes."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from foundation.api.text import Text
from products.ticket_triage.domain.importing import MAX_BODY, MAX_KEY, MAX_LABEL, MAX_SUBJECT, MAX_TICKETS
from products.ticket_triage.domain.tickets import (
    AiStatus,
    Run,
    Sentiment,
    Source,
    Status,
    Ticket,
    Triaged,
    Urgency,
)

EXCERPT = 300


class LabelsIn(BaseModel):
    urgency: Urgency | None = None
    category: Text | None = Field(default=None, max_length=MAX_LABEL)
    sentiment: Sentiment | None = None


class TicketIn(BaseModel):
    id: Text = Field(min_length=1, max_length=MAX_KEY, description="The ticket's id in your helpdesk")
    subject: Text = Field(default="", max_length=MAX_SUBJECT)
    body: Text = Field(default="", max_length=MAX_BODY)
    labels: LabelsIn = Field(default=LabelsIn(), description="What a person said, to measure the ranking with")

    def ticket(self) -> Ticket:
        return Ticket(self.id, self.subject, self.body, self.labels.model_dump(exclude_none=True, mode="json"))


class RunIn(BaseModel):
    name: Text = Field(default="", max_length=100)
    tickets: list[TicketIn] = Field(min_length=1, max_length=MAX_TICKETS)


class RunInfoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    status: Status
    error: str | None
    tickets: int
    ai_status: AiStatus
    ai_error: str | None = Field(description="Why the AI stopped before it had read every ticket")
    created_by: str
    created_at: datetime


class RunOut(RunInfoOut):
    ai_read: int = Field(description="Tickets the AI has read so far")
    by_urgency: dict[Urgency, int]
    unsure: int = Field(description="Tickets ranked high because of doubt, which nobody has decided on yet")

    @classmethod
    def of(cls, run: Run) -> RunOut:
        return cls.model_validate(run)


class TicketOut(BaseModel):
    ticket_id: UUID
    id: str
    subject: str
    excerpt: str
    urgency: Urgency = Field(description="The person's decision if there is one, otherwise the ranking's")
    unsure: bool = Field(description="Ranked high because of doubt. A person should decide")
    category: str
    sentiment: Sentiment
    evidence: list[str]
    notes: list[str]
    source: Source
    decided_by: str | None
    priority: int = Field(description="Place in the queue: a higher number comes first")

    @classmethod
    def of(cls, t: Triaged) -> TicketOut:
        return cls(**_fields(t))


class TicketDetail(TicketOut):
    body: str
    ranked: Urgency = Field(description="What the rules or the AI said")

    @classmethod
    def of(cls, t: Triaged) -> TicketDetail:
        return cls(**_fields(t), body=t.ticket.body, ranked=t.verdict.urgency)


def _fields(t: Triaged) -> dict[str, Any]:
    v = t.verdict
    return {
        "ticket_id": t.id, "id": t.ticket.key, "subject": t.ticket.subject, "excerpt": t.ticket.body[:EXCERPT],
        "urgency": t.decided or v.urgency, "unsure": v.unsure and t.decided is None, "category": v.category,
        "sentiment": v.sentiment, "evidence": v.evidence, "notes": v.notes, "source": v.source,
        "decided_by": t.decided_by, "priority": t.priority,
    }


class UrgencyIn(BaseModel):
    urgency: Urgency
    seen: Urgency = Field(description="The urgency you saw. If it has changed meanwhile, you get a conflict")


class ClassScoreOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    precision: float | None
    recall: float | None
    support: int


class FieldScoreOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    n: int
    accuracy: float
    classes: Mapping[str, ClassScoreOut]


class BuriedOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    key: str
    subject: str
    label: str
    urgency: str


class EvaluationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    urgency: FieldScoreOut | None
    category: FieldScoreOut | None
    sentiment: FieldScoreOut | None
    buried: list[BuriedOut] = Field(description="Labelled high or critical, but ranked normal or low")
    buried_count: int
    false_alarms: int = Field(description="Ranked high or critical, but labelled normal or low")
    unknown_labels: list[str] = Field(description="Labels in your CSV that cannot be compared")
