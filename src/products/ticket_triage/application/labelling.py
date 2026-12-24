"""The background job in which the AI reads a run, one batch per job. Each batch adds the job for the next."""

from __future__ import annotations

import asyncio
from uuid import UUID

from foundation.application.ports import LanguageModel
from foundation.domain.errors import Conflict, LimitReached, Unavailable
from products.ticket_triage.domain.labelling import BATCH, INSTRUCTIONS, Labels, build_prompt, verify
from products.ticket_triage.domain.rules import RuleEngine
from products.ticket_triage.domain.tickets import Run, Triaged, Verdict

from .ports import TriageUnits
from .runs import existing, ranked

PRODUCT = "ticket-triage"
AI_JOB = "ticket_triage.ai"


class Labelling:
    def __init__(self, units: TriageUnits, model: LanguageModel, rules: RuleEngine):
        self._units, self._model, self._categories = units, model, rules.categories

    async def start(self, org_id: UUID, run_id: UUID) -> Run:
        """After a failure this goes on with the tickets that were not read yet."""
        async with self._units(org_id) as unit:
            await ranked(unit.store, run_id)
            step = await unit.store.start_ai(run_id)
            if step is None:
                raise Conflict("The AI is reading this run already, or has read all of it.")
            await unit.jobs.add(AI_JOB, _job(run_id, step), org_id)
            return await existing(unit.store, run_id)

    async def read_batch(self, org_id: UUID, run_id: UUID, step: int) -> None:
        async with self._units(org_id) as unit:
            batch, plan = await unit.store.unread(run_id, step, BATCH), await unit.store.plan()
            if not batch:
                await unit.store.finish_ai(run_id, step, None)
                return
        try:
            answer = await self._model.structured(
                org_id=org_id, plan=plan, product=PRODUCT, system=INSTRUCTIONS,
                prompt=build_prompt([t.ticket for t in batch], self._categories), schema=Labels,
            )
        except (LimitReached, Unavailable) as e:
            await self._stop(org_id, run_id, step, e.message)
            return
        verdicts = await asyncio.to_thread(self._verify, batch, answer)
        async with self._units(org_id) as unit:
            following = await unit.store.save_labels(run_id, step, verdicts)
            if following is not None:
                await unit.jobs.add(AI_JOB, _job(run_id, following), org_id)

    async def give_up(self, org_id: UUID, run_id: UUID, step: int) -> None:
        await self._stop(org_id, run_id, step, "The app failed while the AI was reading these tickets.")

    def _verify(self, batch: list[Triaged], answer: Labels) -> dict[UUID, Verdict]:
        return {t.id: verify(t.ticket, t.verdict, answer, self._categories) for t in batch}

    async def _stop(self, org_id: UUID, run_id: UUID, step: int, error: str) -> None:
        async with self._units(org_id) as unit:
            await unit.store.finish_ai(run_id, step, error)


def _job(run_id: UUID, step: int) -> dict[str, object]:
    return {"run_id": str(run_id), "step": step}
