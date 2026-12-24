"""HTTP routes. They translate between JSON and the use cases, and nothing else."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Form, Query, UploadFile
from fastapi.responses import StreamingResponse

from foundation.api.dependencies import PrincipalDep
from products.ticket_triage.application.labelling import Labelling
from products.ticket_triage.application.ports import Place, QueueFilter
from products.ticket_triage.application.runs import Runs
from products.ticket_triage.domain.tickets import Urgency

from .schemas import EvaluationOut, RunIn, RunInfoOut, RunOut, Text, TicketDetail, TicketOut, UrgencyIn

Limit = Annotated[int, Query(ge=1, le=100)]
Before = Annotated[UUID | None, Query(description="Return runs older than this id")]
After = Annotated[UUID | None, Query(description="Return tickets that come after this ticket_id in the queue")]
Seen = Annotated[
    int | None,
    Query(ge=0, le=10_000, description="The `priority` that this ticket had, so that no ticket is skipped if it moved"),
]


def build_router(runs: Runs, labelling: Labelling, example: bytes) -> APIRouter:
    router = APIRouter(tags=["Ticket triage"])

    @router.post("/runs", status_code=202)
    async def add_run(body: RunIn, who: PrincipalDep) -> RunOut:
        """Ranking runs in the background. Read the run until its status is no longer `working`."""
        return RunOut.of(await runs.add(who.org_id, body.name, [t.ticket() for t in body.tickets], who.actor))

    @router.post("/runs/csv", status_code=202)
    async def add_csv(
        file: Annotated[UploadFile, File()], who: PrincipalDep, name: Annotated[Text, Form(max_length=100)] = ""
    ) -> RunOut:
        """UTF-8 CSV with `id` and `subject` or `body`. Optional labels: `urgency`, `category`, `sentiment`."""
        title = name.strip() or (file.filename or "").replace("\x00", "")[:100]
        return RunOut.of(await runs.add_csv(who.org_id, title, await file.read(), who.actor))

    @router.post("/runs/example", status_code=202)
    async def add_example(who: PrincipalDep) -> RunOut:
        """Invented tickets with labels, to try the product with."""
        return RunOut.of(await runs.add_csv(who.org_id, "Example tickets", example, who.actor))

    @router.get("/runs")
    async def list_runs(who: PrincipalDep, before: Before = None, limit: Limit = 50) -> list[RunInfoOut]:
        """Runs of your organization, newest first."""
        return [RunInfoOut.model_validate(r) for r in await runs.list(who.org_id, before, limit)]

    @router.get("/runs/{run_id}")
    async def get_run(run_id: UUID, who: PrincipalDep) -> RunOut:
        """How far the run is, and how many tickets have each urgency."""
        return RunOut.of(await runs.get(who.org_id, run_id))

    @router.delete("/runs/{run_id}", status_code=204)
    async def delete_run(run_id: UUID, who: PrincipalDep) -> None:
        """Deletes the run, its tickets and the decisions on them."""
        await runs.delete(who.org_id, run_id)

    @router.get("/runs/{run_id}/tickets")
    async def queue(
        run_id: UUID, who: PrincipalDep, urgency: Urgency | None = None, unsure: bool = False,
        after: After = None, after_priority: Seen = None, limit: Limit = 50,
    ) -> list[TicketOut]:
        """Most urgent first. `unsure=true` shows only tickets that were ranked high because of doubt."""
        place = Place(after, after_priority) if after else None
        found = await runs.queue(who.org_id, run_id, QueueFilter(urgency, unsure), place, limit)
        return [TicketOut.of(t) for t in found]

    @router.get("/runs/{run_id}/tickets/{ticket_id}")
    async def get_ticket(run_id: UUID, ticket_id: UUID, who: PrincipalDep) -> TicketDetail:
        """One ticket with its whole text."""
        return TicketDetail.of(await runs.ticket(who.org_id, run_id, ticket_id))

    @router.put("/runs/{run_id}/tickets/{ticket_id}/urgency")
    async def decide(run_id: UUID, ticket_id: UUID, body: UrgencyIn, who: PrincipalDep) -> TicketDetail:
        """Confirm or correct the urgency. The evaluation then compares the ranking with your decision."""
        return TicketDetail.of(
            await runs.decide(who.org_id, run_id, ticket_id, body.seen, body.urgency, who.actor)
        )

    @router.post("/runs/{run_id}/ai", status_code=202)
    async def read_with_ai(run_id: UUID, who: PrincipalDep) -> RunOut:
        """Sends the tickets to the AI provider, unsure ones first. Read the run until `ai_status` is no
        longer `working`."""
        return RunOut.of(await labelling.start(who.org_id, run_id))

    @router.get("/runs/{run_id}/evaluation")
    async def evaluate(run_id: UUID, who: PrincipalDep) -> EvaluationOut:
        """How often the ranking agrees with your decisions and with the labels in your CSV."""
        return EvaluationOut.model_validate(await runs.evaluate(who.org_id, run_id))

    @router.get("/runs/{run_id}/queue.csv", response_class=StreamingResponse)
    async def export(run_id: UUID, who: PrincipalDep) -> StreamingResponse:
        """The whole queue as CSV. Text that looks like a spreadsheet formula starts with an apostrophe."""
        return StreamingResponse(
            await runs.export(who.org_id, run_id), media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="queue.csv"'},
        )

    return router
