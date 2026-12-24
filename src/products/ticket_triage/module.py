"""Connects the parts of ticket triage and hands them to the service."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID

from foundation.infrastructure.jobs import Job
from foundation.services import ProductModule, Services

from .api.routes import build_router
from .application.labelling import AI_JOB, PRODUCT, Labelling
from .application.runs import RULES_JOB, Runs
from .domain.rules import RuleEngine
from .infrastructure.store import PostgresTriageUnits

DATA = Path(__file__).parent / "data"


def load_rules() -> RuleEngine:
    return RuleEngine(json.loads((DATA / "rules.json").read_text(encoding="utf-8")))


def create(services: Services) -> ProductModule:
    units, rules = PostgresTriageUnits(services.database), load_rules()
    runs, labelling = Runs(units, rules), Labelling(units, services.model, rules)

    async def apply_rules(job: Job) -> None:
        await runs.apply_rules(*_target(job))

    async def rules_failed(job: Job) -> None:
        await runs.give_up(*_target(job))

    async def read_batch(job: Job) -> None:
        await labelling.read_batch(*_target(job), job.payload["step"])

    async def ai_failed(job: Job) -> None:
        await labelling.give_up(*_target(job), job.payload["step"])

    return ProductModule(
        slug=PRODUCT,
        name="Ticket triage",
        summary="Put urgent support tickets first, with the reason, and see which ones need a second look.",
        router=build_router(runs, labelling, (DATA / "example.csv").read_bytes()),
        jobs={RULES_JOB: apply_rules, AI_JOB: read_batch},
        failed_jobs={RULES_JOB: rules_failed, AI_JOB: ai_failed},
    )


def _target(job: Job) -> tuple[UUID, UUID]:
    if job.org_id is None:
        raise ValueError(f"{job.kind} needs an organization")
    return job.org_id, UUID(job.payload["run_id"])
