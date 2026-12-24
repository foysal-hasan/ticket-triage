"""Adding tickets, ranking them in the background, and working through the queue."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from uuid import UUID

from foundation.domain.errors import Conflict, InvalidInput, LimitReached, NotFound
from foundation.domain.plans import PLANS
from products.ticket_triage.domain.evaluation import MAX_BURIED, Evaluation, score, split_known
from products.ticket_triage.domain.importing import check_all, header, parse_tickets, to_csv
from products.ticket_triage.domain.rules import RuleEngine
from products.ticket_triage.domain.tickets import Run, RunInfo, Sentiment, Status, Ticket, Triaged, Urgency

from .ports import Place, QueueFilter, TriageStore, TriageUnits

RULES_JOB = "ticket_triage.rules"
EXPORT_PAGE = 500
MAX_UNKNOWN = 50
NO_RUN, NO_TICKET = "There is no such run.", "There is no such ticket."


class Runs:
    def __init__(self, units: TriageUnits, rules: RuleEngine):
        self._units, self._rules = units, rules

    async def add_csv(self, org_id: UUID, name: str, data: bytes, actor: str) -> Run:
        return await self.add(org_id, name, await asyncio.to_thread(parse_tickets, data), actor)

    async def add(self, org_id: UUID, name: str, tickets: Sequence[Ticket], actor: str) -> Run:
        check_all(tickets)
        async with self._units(org_id) as unit:
            await unit.store.lock()
            limit = PLANS[await unit.store.plan()].storage_items
            if await unit.store.ticket_count() + len(tickets) > limit:
                raise LimitReached(f"Your plan keeps {limit:,} tickets. Delete an old run or upgrade.")
            run_id = await unit.store.add_run(name.strip() or "Untitled", tickets, actor)
            await unit.jobs.add(RULES_JOB, {"run_id": str(run_id)}, org_id)
            return await existing(unit.store, run_id)

    async def apply_rules(self, org_id: UUID, run_id: UUID) -> None:
        async with self._units(org_id) as unit:
            tickets = await unit.store.untriaged(run_id)
        if not tickets:
            return
        verdicts = await asyncio.to_thread(lambda: {key: self._rules.triage(ticket) for key, ticket in tickets})
        async with self._units(org_id) as unit:
            await unit.store.finish_run(run_id, verdicts)

    async def give_up(self, org_id: UUID, run_id: UUID) -> None:
        async with self._units(org_id) as unit:
            await unit.store.fail_run(
                run_id, "The app failed while ranking these tickets. Delete this run and add the tickets again."
            )

    async def get(self, org_id: UUID, run_id: UUID) -> Run:
        async with self._units(org_id) as unit:
            return await existing(unit.store, run_id)

    async def list(self, org_id: UUID, before: UUID | None, limit: int) -> list[RunInfo]:
        async with self._units(org_id) as unit:
            return await unit.store.runs(before, limit)

    async def delete(self, org_id: UUID, run_id: UUID) -> None:
        async with self._units(org_id) as unit:
            if not await unit.store.delete_run(run_id):
                raise NotFound(NO_RUN)

    async def queue(
        self, org_id: UUID, run_id: UUID, only: QueueFilter, after: Place | None, limit: int
    ) -> Sequence[Triaged]:
        async with self._units(org_id) as unit:
            await ranked(unit.store, run_id)
            return await unit.store.queue(run_id, only, after, limit)

    async def ticket(self, org_id: UUID, run_id: UUID, ticket_id: UUID) -> Triaged:
        async with self._units(org_id) as unit:
            await ranked(unit.store, run_id)
            return await _ticket(unit.store, run_id, ticket_id)

    async def decide(
        self, org_id: UUID, run_id: UUID, ticket_id: UUID, seen: Urgency, urgency: Urgency, actor: str
    ) -> Triaged:
        """A person has the last word. The verdict is kept, so that it can be scored."""
        async with self._units(org_id) as unit:
            await ranked(unit.store, run_id)
            await _ticket(unit.store, run_id, ticket_id)
            if not await unit.store.decide(run_id, ticket_id, seen, urgency, actor):
                raise Conflict("The urgency of this ticket has changed since you opened it. Check the new one first.")
            return await _ticket(unit.store, run_id, ticket_id)

    async def evaluate(self, org_id: UUID, run_id: UUID) -> Evaluation:
        async with self._units(org_id) as unit:
            await ranked(unit.store, run_id)
            found = await unit.store.agreement(run_id, MAX_BURIED)
        urgency, unknown_urgency = split_known(found.urgency, list(Urgency))
        sentiment, unknown_sentiment = split_known(found.sentiment, list(Sentiment))
        category, unknown_category = split_known(found.category, self._rules.categories)
        unknown = sorted(unknown_urgency | unknown_sentiment | unknown_category)
        if not (urgency or sentiment or category or unknown):
            raise InvalidInput("Nothing to compare with yet. Correct some tickets, or add labels to your CSV.")
        wrong = [(Urgency(label).is_urgent, Urgency(verdict).is_urgent, n) for (label, verdict), n in urgency.items()]
        return Evaluation(
            urgency=score(urgency), category=score(category), sentiment=score(sentiment),
            buried=found.buried,
            buried_count=sum(n for labelled, ranked_urgent, n in wrong if labelled and not ranked_urgent),
            false_alarms=sum(n for labelled, ranked_urgent, n in wrong if ranked_urgent and not labelled),
            unknown_labels=unknown[:MAX_UNKNOWN],
        )

    async def export(self, org_id: UUID, run_id: UUID) -> AsyncIterator[str]:
        """The whole queue, in pages so that a large one needs little memory. The order is fixed first: a ticket
        that somebody decides on meanwhile must not be left out or come twice."""
        async with self._units(org_id) as unit:
            await ranked(unit.store, run_id)
            order = await unit.store.order(run_id)
        return self._pages(org_id, run_id, order)

    async def _pages(self, org_id: UUID, run_id: UUID, order: Sequence[UUID]) -> AsyncIterator[str]:
        yield header()
        for start in range(0, len(order), EXPORT_PAGE):
            async with self._units(org_id) as unit:
                page = await unit.store.tickets(run_id, order[start : start + EXPORT_PAGE])
            yield await asyncio.to_thread(to_csv, page)


async def existing(store: TriageStore, run_id: UUID) -> Run:
    run = await store.run(run_id)
    if run is None:
        raise NotFound(NO_RUN)
    return run


async def ranked(store: TriageStore, run_id: UUID) -> Run:
    run = await existing(store, run_id)
    if run.status is not Status.READY:
        raise Conflict("The tickets of this run are not ranked yet." if run.error is None else run.error)
    return run


async def _ticket(store: TriageStore, run_id: UUID, ticket_id: UUID) -> Triaged:
    ticket = await store.ticket(run_id, ticket_id)
    if ticket is None:
        raise NotFound(NO_TICKET)
    return ticket
