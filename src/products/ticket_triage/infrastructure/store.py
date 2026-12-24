"""Triage storage in Postgres. Row-level security limits every query to one organization; queries
also name `org_id`, so they use the right index and stay correct on their own."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from foundation.infrastructure.database import Database, Row
from foundation.infrastructure.jobs import PostgresJobs
from foundation.infrastructure.organization_store import OrganizationStore
from products.ticket_triage.application.ports import Agreement, Place, QueueFilter
from products.ticket_triage.domain.evaluation import Buried, Pairs
from products.ticket_triage.domain.tickets import (
    AiStatus,
    Run,
    RunInfo,
    Sentiment,
    Source,
    Status,
    Ticket,
    Triaged,
    Urgency,
    Verdict,
    priority,
)

RUN = "id, name, status, error, tickets, ai_status, ai_error, created_by, created_at"
TICKET = """id, key, subject, body, labels, urgency, category, sentiment, score, floor, evidence, unsure, source,
    notes, decided, decided_by, priority"""
VERDICTS = """jsonb_to_recordset(%(verdicts)s) AS v(id uuid, urgency text, category text, sentiment text, score int,
    floor text, evidence jsonb, unsure boolean, source text, notes jsonb, priority int)"""
SET_VERDICT = """urgency = v.urgency, category = v.category, sentiment = v.sentiment, score = v.score,
    floor = v.floor, evidence = v.evidence, unsure = v.unsure, source = v.source, notes = v.notes"""


class PostgresTriage(OrganizationStore):
    async def lock(self) -> None:
        await self._one("SELECT pg_advisory_xact_lock(hashtextextended('ticket_triage:' || %(org)s::text, 0))")

    # Runs

    async def ticket_count(self) -> int:
        row = await self._one(
            "SELECT coalesce(sum(tickets), 0)::int AS n FROM ticket_triage_runs WHERE org_id = %(org)s"
        )
        return row["n"] if row else 0

    async def add_run(self, name: str, tickets: Sequence[Ticket], actor: str) -> UUID:
        row = await self._one(
            """INSERT INTO ticket_triage_runs (org_id, name, tickets, created_by)
               VALUES (%(org)s, %(name)s, %(tickets)s, %(actor)s) RETURNING id""",
            name=name, tickets=len(tickets), actor=actor,
        )
        assert row is not None  # noqa: S101
        await self._changed(
            """INSERT INTO ticket_triage_tickets (org_id, run_id, key, subject, body, labels)
               SELECT %(org)s, %(run)s, * FROM unnest(
                 %(keys)s::text[], %(subjects)s::text[], %(bodies)s::text[], %(labels)s::jsonb[])""",
            run=row["id"], keys=[t.key for t in tickets], subjects=[t.subject for t in tickets],
            bodies=[t.body for t in tickets], labels=[Jsonb(dict(t.labels)) for t in tickets],
        )
        return row["id"]

    async def run(self, run_id: UUID) -> Run | None:
        row = await self._one(
            f"SELECT {RUN}, ai_step FROM ticket_triage_runs WHERE org_id = %(org)s AND id = %(id)s",  # noqa: S608
            id=run_id,
        )
        if row is None:
            return None
        counts = await self._all(
            """SELECT coalesce(decided, urgency) AS urgency, count(*) AS n, count(*) FILTER (WHERE ai_read) AS ai_read,
                      count(*) FILTER (WHERE unsure AND decided IS NULL) AS unsure
               FROM ticket_triage_tickets WHERE org_id = %(org)s AND run_id = %(id)s AND urgency IS NOT NULL
               GROUP BY 1""",
            id=run_id,
        )
        return Run(
            **_run(row), ai_read=sum(c["ai_read"] for c in counts), unsure=sum(c["unsure"] for c in counts),
            by_urgency={Urgency(c["urgency"]): c["n"] for c in counts},
        )

    async def runs(self, before: UUID | None, limit: int) -> list[RunInfo]:
        older = " AND id < %(before)s" if before else ""
        rows = await self._all(
            f"""SELECT {RUN} FROM ticket_triage_runs WHERE org_id = %(org)s{older}
                ORDER BY id DESC LIMIT %(limit)s""",  # noqa: S608
            before=before, limit=limit,
        )
        return [RunInfo(**_run(r)) for r in rows]

    async def delete_run(self, run_id: UUID) -> bool:
        return await self._changed("DELETE FROM ticket_triage_runs WHERE org_id = %(org)s AND id = %(id)s", id=run_id)

    # Rules

    async def untriaged(self, run_id: UUID) -> list[tuple[UUID, Ticket]]:
        rows = await self._all(
            """SELECT id, key, subject, body, labels FROM ticket_triage_tickets
               WHERE org_id = %(org)s AND run_id = %(run)s AND urgency IS NULL""",
            run=run_id,
        )
        return [(r.pop("id"), Ticket(**r)) for r in rows]

    async def finish_run(self, run_id: UUID, verdicts: Mapping[UUID, Verdict]) -> bool:
        if not await self._changed(
            """UPDATE ticket_triage_runs SET status = 'ready'
               WHERE org_id = %(org)s AND id = %(id)s AND status = 'working'""",
            id=run_id,
        ):
            return False
        return await self._changed(
            f"""UPDATE ticket_triage_tickets t SET {SET_VERDICT}, priority = v.priority FROM {VERDICTS}
                WHERE t.org_id = %(org)s AND t.run_id = %(run)s AND t.id = v.id""",  # noqa: S608
            run=run_id, verdicts=_verdicts(verdicts),
        )

    async def fail_run(self, run_id: UUID, error: str) -> bool:
        return await self._changed(
            """UPDATE ticket_triage_runs SET status = 'failed', error = %(error)s
               WHERE org_id = %(org)s AND id = %(id)s AND status = 'working'""",
            id=run_id, error=error,
        )

    # Queue

    async def queue(self, run_id: UUID, only: QueueFilter, after: Place | None, limit: int) -> list[Triaged]:
        filters = " AND coalesce(decided, urgency) = %(urgency)s" if only.urgency else ""
        filters += " AND unsure AND decided IS NULL" if only.unsure else ""
        if after:
            filters += """ AND (-priority, id) > (
                             SELECT -coalesce(%(seen)s::int, priority), id FROM ticket_triage_tickets
                             WHERE org_id = %(org)s AND run_id = %(run)s AND id = %(after)s)"""
        rows = await self._all(
            f"""SELECT {TICKET} FROM ticket_triage_tickets WHERE org_id = %(org)s AND run_id = %(run)s{filters}
                ORDER BY -priority, id LIMIT %(limit)s""",  # noqa: S608
            run=run_id, urgency=only.urgency.value if only.urgency else None, limit=limit,
            after=after.ticket_id if after else None, seen=after.priority if after else None,
        )
        return [_triaged(r) for r in rows]

    async def order(self, run_id: UUID) -> list[UUID]:
        rows = await self._all(
            "SELECT id FROM ticket_triage_tickets WHERE org_id = %(org)s AND run_id = %(run)s ORDER BY -priority, id",
            run=run_id,
        )
        return [r["id"] for r in rows]

    async def tickets(self, run_id: UUID, ids: Sequence[UUID]) -> list[Triaged]:
        rows = await self._all(
            f"""SELECT {TICKET} FROM ticket_triage_tickets
                WHERE org_id = %(org)s AND run_id = %(run)s AND id = ANY(%(ids)s)
                ORDER BY array_position(%(ids)s, id)""",  # noqa: S608
            run=run_id, ids=list(ids),
        )
        return [_triaged(r) for r in rows]

    async def ticket(self, run_id: UUID, ticket_id: UUID) -> Triaged | None:
        row = await self._one(
            f"""SELECT {TICKET} FROM ticket_triage_tickets
                WHERE org_id = %(org)s AND run_id = %(run)s AND id = %(id)s AND urgency IS NOT NULL""",  # noqa: S608
            run=run_id, id=ticket_id,
        )
        return _triaged(row) if row else None

    async def decide(
        self, run_id: UUID, ticket_id: UUID, seen: Urgency, urgency: Urgency, actor: str
    ) -> bool:
        return await self._changed(
            """UPDATE ticket_triage_tickets SET decided = %(urgency)s, decided_by = %(actor)s, priority = %(priority)s
               WHERE org_id = %(org)s AND run_id = %(run)s AND id = %(id)s AND coalesce(decided, urgency) = %(seen)s""",
            run=run_id, id=ticket_id, seen=seen.value, urgency=urgency.value, actor=actor,
            priority=priority(urgency, False, 0),
        )

    async def agreement(self, run_id: UUID, max_buried: int) -> Agreement:
        buried = await self._all(
            """SELECT key, subject, coalesce(decided, labels->>'urgency') AS label, urgency FROM ticket_triage_tickets
               WHERE org_id = %(org)s AND run_id = %(run)s AND urgency IN ('low', 'normal')
                 AND coalesce(decided, labels->>'urgency') IN ('high', 'critical') ORDER BY id LIMIT %(limit)s""",
            run=run_id, limit=max_buried,
        )
        return Agreement(
            urgency=await self._pairs(run_id, "coalesce(decided, labels->>'urgency')", "urgency"),
            category=await self._pairs(run_id, "labels->>'category'", "category"),
            sentiment=await self._pairs(run_id, "labels->>'sentiment'", "sentiment"),
            buried=[Buried(**r) for r in buried],
        )

    async def _pairs(self, run_id: UUID, label: str, verdict: str) -> Pairs:
        rows = await self._all(
            f"""SELECT {label} AS label, {verdict} AS verdict, count(*) AS n FROM ticket_triage_tickets
                WHERE org_id = %(org)s AND run_id = %(run)s AND {label} IS NOT NULL GROUP BY 1, 2""",  # noqa: S608
            run=run_id,
        )
        return {(r["label"], r["verdict"]): r["n"] for r in rows}

    # AI

    async def start_ai(self, run_id: UUID) -> int | None:
        row = await self._one(
            """UPDATE ticket_triage_runs SET ai_status = 'working', ai_step = ai_step + 1, ai_error = NULL
               WHERE org_id = %(org)s AND id = %(id)s AND status = 'ready' AND ai_status IN ('none', 'failed')
               RETURNING ai_step""",
            id=run_id,
        )
        return row["ai_step"] if row else None

    async def unread(self, run_id: UUID, step: int, limit: int) -> list[Triaged]:
        rows = await self._all(
            f"""SELECT {TICKET} FROM ticket_triage_tickets
                WHERE org_id = %(org)s AND run_id = %(run)s AND NOT ai_read AND EXISTS (
                  SELECT 1 FROM ticket_triage_runs
                  WHERE org_id = %(org)s AND id = %(run)s AND ai_step = %(step)s AND ai_status = 'working')
                ORDER BY unsure DESC, id LIMIT %(limit)s""",  # noqa: S608
            run=run_id, step=step, limit=limit,
        )
        return [_triaged(r) for r in rows]

    async def save_labels(self, run_id: UUID, step: int, verdicts: Mapping[UUID, Verdict]) -> int | None:
        row = await self._one(
            """UPDATE ticket_triage_runs SET ai_step = ai_step + 1 WHERE org_id = %(org)s AND id = %(id)s
               AND ai_step = %(step)s AND ai_status = 'working' RETURNING ai_step""",
            id=run_id, step=step,
        )
        if row is None:
            return None
        await self._changed(
            f"""UPDATE ticket_triage_tickets t SET {SET_VERDICT}, ai_read = true,
                priority = CASE WHEN decided IS NULL THEN v.priority ELSE t.priority END FROM {VERDICTS}
                WHERE t.org_id = %(org)s AND t.run_id = %(run)s AND t.id = v.id""",  # noqa: S608
            run=run_id, verdicts=_verdicts(verdicts),
        )
        return row["ai_step"]

    async def finish_ai(self, run_id: UUID, step: int, error: str | None) -> bool:
        return await self._changed(
            """UPDATE ticket_triage_runs SET ai_error = %(error)s::text,
               ai_status = CASE WHEN %(error)s::text IS NULL THEN 'ready' ELSE 'failed' END
               WHERE org_id = %(org)s AND id = %(id)s AND ai_step = %(step)s AND ai_status = 'working'""",
            id=run_id, step=step, error=error,
        )


def _run(row: Row) -> Row:
    return row | {"status": Status(row["status"]), "ai_status": AiStatus(row["ai_status"])}


def _triaged(row: Row) -> Triaged:
    ticket = Ticket(row["key"], row["subject"], row["body"], row["labels"])
    verdict = Verdict(
        urgency=Urgency(row["urgency"]), category=row["category"], sentiment=Sentiment(row["sentiment"]),
        score=row["score"], floor=Urgency(row["floor"]), evidence=row["evidence"], unsure=row["unsure"],
        source=Source(row["source"]), notes=row["notes"],
    )
    decided = Urgency(row["decided"]) if row["decided"] else None
    return Triaged(row["id"], ticket, verdict, decided, row["decided_by"], row["priority"])


def _verdicts(verdicts: Mapping[UUID, Verdict]) -> Jsonb:
    rows: list[dict[str, Any]] = [
        {**vars(v), "evidence": list(v.evidence), "notes": list(v.notes), "id": str(key), "priority": v.priority}
        for key, v in verdicts.items()
    ]
    return Jsonb(rows)


@dataclass(frozen=True)
class TriageSession:
    store: PostgresTriage
    jobs: PostgresJobs


class PostgresTriageUnits:
    def __init__(self, database: Database):
        self._database = database

    @asynccontextmanager
    async def __call__(self, org_id: UUID) -> AsyncIterator[TriageSession]:
        async with self._database.transaction(org_id) as connection:
            yield TriageSession(PostgresTriage(connection, org_id), PostgresJobs(connection))
