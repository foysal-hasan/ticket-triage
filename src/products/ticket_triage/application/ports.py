"""Storage the triage needs. Each unit of work belongs to one organization."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from foundation.application.ports import JobQueue
from products.ticket_triage.domain.evaluation import Buried, Pairs
from products.ticket_triage.domain.tickets import Run, RunInfo, Ticket, Triaged, Urgency, Verdict


@dataclass(frozen=True)
class Place:
    """Where a page of the queue ended. The priority is the one the reader saw: it may have changed since."""

    ticket_id: UUID
    priority: int | None = None


@dataclass(frozen=True)
class QueueFilter:
    urgency: Urgency | None = None
    unsure: bool = False


@dataclass(frozen=True)
class Agreement:
    """Labels next to verdicts. A person's decision counts as the label for urgency."""

    urgency: Pairs
    category: Pairs
    sentiment: Pairs
    buried: Sequence[Buried]


class TriageStore(Protocol):
    async def plan(self) -> str: ...
    async def lock(self) -> None:
        """Serialize new runs, which are checked against a plan limit."""

    async def ticket_count(self) -> int: ...
    async def add_run(self, name: str, tickets: Sequence[Ticket], actor: str) -> UUID: ...
    async def run(self, run_id: UUID) -> Run | None: ...
    async def runs(self, before: UUID | None, limit: int) -> list[RunInfo]: ...
    async def delete_run(self, run_id: UUID) -> bool: ...

    async def untriaged(self, run_id: UUID) -> list[tuple[UUID, Ticket]]:
        """Empty when the run is no longer waiting for the rules."""

    async def finish_run(self, run_id: UUID, verdicts: Mapping[UUID, Verdict]) -> bool:
        """Only while the run is waiting for the rules."""

    async def fail_run(self, run_id: UUID, error: str) -> bool: ...

    async def queue(self, run_id: UUID, only: QueueFilter, after: Place | None, limit: int) -> list[Triaged]:
        """Most urgent first."""

    async def order(self, run_id: UUID) -> list[UUID]:
        """The ids of the whole queue, most urgent first."""

    async def tickets(self, run_id: UUID, ids: Sequence[UUID]) -> list[Triaged]:
        """In the order of `ids`."""

    async def ticket(self, run_id: UUID, ticket_id: UUID) -> Triaged | None: ...
    async def decide(
        self, run_id: UUID, ticket_id: UUID, seen: Urgency, urgency: Urgency, actor: str
    ) -> bool:
        """Only if the ticket still has the urgency that the person saw."""

    async def agreement(self, run_id: UUID, max_buried: int) -> Agreement: ...

    async def start_ai(self, run_id: UUID) -> int | None:
        """Return the step to work on, or None if the AI is reading this run already or has read it."""

    async def unread(self, run_id: UUID, step: int, limit: int) -> list[Triaged]:
        """Tickets the AI has not read, unsure ones first. Empty when this step is no longer current."""

    async def save_labels(self, run_id: UUID, step: int, verdicts: Mapping[UUID, Verdict]) -> int | None:
        """Return the next step, or None if this step is no longer current."""

    async def finish_ai(self, run_id: UUID, step: int, error: str | None) -> bool: ...


class TriageUnit(Protocol):
    @property
    def store(self) -> TriageStore: ...
    @property
    def jobs(self) -> JobQueue: ...


class TriageUnits(Protocol):
    def __call__(self, org_id: UUID) -> AbstractAsyncContextManager[TriageUnit]: ...
