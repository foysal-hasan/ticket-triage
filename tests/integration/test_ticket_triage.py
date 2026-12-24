import asyncio
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest

from foundation.domain.errors import Unavailable
from foundation.domain.plans import PLANS
from foundation.infrastructure.jobs import MAX_ATTEMPTS
from products.ticket_triage.application.runs import Runs
from products.ticket_triage.infrastructure.store import PostgresTriageUnits
from products.ticket_triage.module import load_rules
from tests.conftest import World

pytestmark = [pytest.mark.anyio, pytest.mark.integration]
BASE = "/api/v1/ticket-triage"
TICKETS = [
    {"id": "1", "subject": "Where is my invoice?"},
    {"id": "2", "subject": "My account was hacked"},
    {"id": "3", "subject": "Payroll is stuck", "body": "=1+1"},
]


async def ranked(world: World, client: httpx.AsyncClient, tickets: list[dict[str, Any]] = TICKETS) -> str:
    response = await client.post(f"{BASE}/runs", json={"name": "Monday", "tickets": tickets})
    assert response.status_code == 202 and response.json()["status"] == "working", response.text
    await world.work()
    return f"{BASE}/runs/{response.json()['id']}"


async def queue(client: httpx.AsyncClient, url: str, query: str = "") -> list[dict[str, Any]]:
    response = await client.get(f"{url}/tickets{query}")
    assert response.status_code == 200, response.text
    return response.json()


def labels(*items: tuple[str, str, str]) -> dict[str, Any]:
    return {"tickets": [
        {"id": key, "urgency": urgency, "confident": True, "category": "bug", "sentiment": "neutral",
         "evidence_quote": quote} for key, urgency, quote in items
    ]}


async def test_from_tickets_to_a_decided_queue(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    url = await ranked(world, client)
    run = (await client.get(url)).json()
    assert (run["status"], run["unsure"]) == ("ready", 1)
    assert run["by_urgency"] == {"critical": 1, "high": 1, "normal": 1}
    tickets = await queue(client, url)
    assert [t["id"] for t in tickets] == ["2", "3", "1"] and "Not sure" in tickets[1]["notes"][0]
    assert [t["id"] for t in await queue(client, url, "?unsure=true")] == ["3"]
    assert [t["id"] for t in await queue(client, url, "?urgency=normal")] == ["1"]
    one = f"{url}/tickets/{tickets[2]['ticket_id']}"
    decided = await client.put(f"{one}/urgency", json={"urgency": "critical", "seen": "normal"})
    assert (decided.json()["urgency"], decided.json()["decided_by"]) == ("critical", "sam@example.com")
    evaluation = (await client.get(f"{url}/evaluation")).json()
    assert evaluation["buried_count"] == 1 and evaluation["buried"][0]["key"] == "1"
    csv = (await client.get(f"{url}/queue.csv")).text.splitlines()
    assert csv[0].startswith("id,urgency,sure") and len(csv) == 4 and csv[1].startswith("2,critical,yes")
    assert (await client.get(f"{BASE}/runs")).json()[0]["name"] == "Monday"
    assert (await client.delete(url)).status_code == 204 and (await client.get(url)).status_code == 404


async def test_the_example_buries_no_urgent_ticket(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    added = await client.post(f"{BASE}/runs/example")
    await world.work()
    result = (await client.get(f"{BASE}/runs/{added.json()['id']}/evaluation")).json()
    assert (result["urgency"]["n"], result["buried_count"], result["false_alarms"]) == (24, 0, 1)


async def test_ai_reads_unsure_tickets_first_and_in_batches(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    many = [{"id": f"n{i}", "subject": f"Where is my invoice {i}?"} for i in range(16)] + [TICKETS[2]]
    url = await ranked(world, client, many)
    world.model.answers = [labels(("3", "critical", "Payroll is stuck")), labels()]
    assert (await client.post(f"{url}/ai")).json()["ai_status"] == "working"
    assert (await client.post(f"{url}/ai")).status_code == 409
    await world.work()
    run = (await client.get(url)).json()
    assert (run["ai_status"], run["ai_read"]) == ("ready", 17) and len(world.model.prompts) == 2
    assert "Payroll is stuck" in world.model.prompts[0]
    first, *others = await queue(client, url)
    assert (first["id"], first["urgency"], first["source"], first["unsure"]) == ("3", "critical", "ai", False)
    assert all(t["source"] == "rules" and "missing from the answer" in t["notes"][0] for t in others)
    assert (await client.post(f"{url}/ai")).status_code == 409


async def test_without_ai_the_queue_works_and_reading_can_go_on_later(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    url = await ranked(world, client)
    for answers, message in (([], "not switched on"), ([Unavailable("The AI service is busy.")], "busy")):
        world.model.answers = list(answers)
        assert (await client.post(f"{url}/ai")).status_code == 202
        await world.work()
        run = (await client.get(url)).json()
        assert (run["ai_status"], run["ai_read"]) == ("failed", 0) and message in run["ai_error"]
        assert [t["id"] for t in await queue(client, url)] == ["2", "3", "1"]
    world.model.answers = [labels(("1", "low", "my invoice"))]
    await client.post(f"{url}/ai")
    await world.work()
    run = (await client.get(url)).json()
    assert (run["ai_status"], run["ai_read"], run["ai_error"]) == ("ready", 3, None)


async def test_a_decision_survives_the_ai_and_two_people_cannot_overwrite_each_other(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    url = await ranked(world, client)
    one = f"{url}/tickets/{(await queue(client, url))[1]['ticket_id']}"
    bodies = [{"urgency": u, "seen": "high"} for u in ("low", "critical", "normal")]
    answers = await asyncio.gather(*(client.put(f"{one}/urgency", json=b) for b in bodies))
    assert sorted(r.status_code for r in answers) == [200, 409, 409]
    decided = (await client.get(one)).json()["urgency"]
    world.model.answers = [labels(("3", "high", "Payroll is stuck"))]
    await client.post(f"{url}/ai")
    await world.work()
    after = (await client.get(one)).json()
    assert (after["urgency"], after["source"], after["ranked"]) == (decided, "ai", "high")


async def test_invalid_input(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    bad: list[dict[str, Any]] = [
        {}, {"tickets": []}, {"tickets": [TICKETS[0], TICKETS[0]]}, {"tickets": [{"id": ""}]},
        {"tickets": [{"id": "1", "subject": "a\x00"}]}, {"tickets": [{"id": "1", "body": "x" * 20_001}]},
        {"tickets": [{"id": "1", "labels": {"urgency": "p1"}}]},
    ]
    for body in bad:
        assert (await client.post(f"{BASE}/runs", json=body)).status_code == 422, str(body)[:80]
    for content in (b"\xff\xfe", b"", b"name\nx\n", b"id,subject\n1,a\n1,b\n", b"id,subject\n1,\x00\n"):
        response = await client.post(f"{BASE}/runs/csv", files={"file": ("t.csv", content)})
        assert response.status_code == 422, content
    url = await ranked(world, client)
    assert (await client.get(f"{url}/evaluation")).status_code == 422
    assert (await client.get(f"{url}/tickets/{uuid4()}")).status_code == 404


async def test_labels_that_cannot_be_compared_are_named(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    csv = b"id,subject,urgency,category\n1,My account was hacked,Critical,account\n2,Hello,P1,Tier 2\n"
    added = await client.post(f"{BASE}/runs/csv", files={"file": ("week.csv", csv)})
    assert added.json()["name"] == "week.csv"
    url = f"{BASE}/runs/{added.json()['id']}"
    assert (await client.get(f"{url}/tickets")).status_code == 409
    await world.work()
    result = (await client.get(f"{url}/evaluation")).json()
    assert (result["urgency"]["n"], result["urgency"]["accuracy"]) == (1, 1.0)
    assert result["unknown_labels"] == ["p1", "tier 2"]
    assert (result["category"]["n"], result["category"]["accuracy"]) == (1, 1.0)


async def test_customers_cannot_reach_each_other(world: World) -> None:
    ann, bob = await world.sign_up("ann@example.com"), await world.sign_up("bob@example.com")
    url = await ranked(world, ann)
    one = f"{url}/tickets/{(await queue(ann, url))[0]['ticket_id']}"
    attempts = [
        bob.get(url), bob.delete(url), bob.get(f"{url}/tickets"), bob.get(one), bob.post(f"{url}/ai"),
        bob.put(f"{one}/urgency", json={"urgency": "low", "seen": "critical"}), bob.get(f"{url}/evaluation"),
        bob.get(f"{url}/queue.csv"),
    ]
    assert [r.status_code for r in await asyncio.gather(*attempts)] == [404] * len(attempts)
    assert (await bob.get(f"{BASE}/runs")).json() == []


async def test_the_database_itself_separates_customers(world: World) -> None:
    await ranked(world, await world.sign_up("sam@example.com"))
    for table, rows in (("ticket_triage_runs", 1), ("ticket_triage_tickets", 3)):
        query = f"SELECT count(*) AS n FROM {table}"
        async with world.services.database.transaction() as db:
            assert (await (await db.execute(query)).fetchone())["n"] == 0
            org = (await (await db.execute("SELECT id FROM organizations")).fetchone())["id"]
        async with world.services.database.transaction(org) as db:
            assert (await (await db.execute(query)).fetchone())["n"] == rows


async def test_paging_and_plan_limit(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    client = await world.sign_up("sam@example.com")
    monkeypatch.setitem(PLANS, "free", PLANS["free"].__class__(**{**vars(PLANS["free"]), "storage_items": 7}))
    body = {"tickets": TICKETS}
    answers = await asyncio.gather(*(client.post(f"{BASE}/runs", json=body) for _ in range(4)))
    assert sorted(r.status_code for r in answers) == [202, 202, 402, 402]
    await world.work()
    first = (await client.get(f"{BASE}/runs?limit=1")).json()
    rest = (await client.get(f"{BASE}/runs?limit=1&before={first[0]['id']}")).json()
    assert len(rest) == 1 and rest[0]["id"] != first[0]["id"]
    url, seen, after = f"{BASE}/runs/{first[0]['id']}", [], ""
    while page := await queue(client, url, f"?limit=1{after}"):
        seen.append(page[0]["id"])
        after = f"&after={page[0]['ticket_id']}"
    assert seen == ["2", "3", "1"]


async def test_a_decision_between_two_pages_does_not_hide_tickets(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = await world.sign_up("sam@example.com")
    url = await ranked(world, client)
    first = (await queue(client, url, "?limit=1"))[0]
    async with world.services.database.transaction() as db:
        org = (await (await db.execute("SELECT id FROM organizations")).fetchone())["id"]
    monkeypatch.setattr("products.ticket_triage.application.runs.EXPORT_PAGE", 1)
    runs = Runs(PostgresTriageUnits(world.services.database), load_rules())
    export = await runs.export(org, UUID(url.rsplit("/", 1)[1]))
    parts = [await anext(export), await anext(export)]
    decision = {"urgency": "low", "seen": "critical"}
    assert (await client.put(f"{url}/tickets/{first['ticket_id']}/urgency", json=decision)).status_code == 200
    parts += [part async for part in export]
    assert [part.split(",")[0] for part in parts] == ["id", "2", "3", "1"]
    place = f"?after={first['ticket_id']}&after_priority={first['priority']}"
    assert [t["id"] for t in await queue(client, url, place)] == ["3", "1", "2"]


async def test_a_stale_job_changes_nothing_and_a_failing_one_is_reported(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    url = await ranked(world, client)
    world.model.answers = [RuntimeError("bug")] * MAX_ATTEMPTS
    await client.post(f"{url}/ai")
    for _ in range(MAX_ATTEMPTS):
        assert await world.worker.run_one()
        async with world.services.database.transaction() as db:
            await db.execute("UPDATE jobs SET run_at = now() WHERE failed_at IS NULL")
    run = (await client.get(url)).json()
    assert run["ai_status"] == "failed" and "app failed" in run["ai_error"]
    async with world.services.database.transaction() as db:
        await db.execute("UPDATE jobs SET failed_at = NULL, run_at = now(), attempts = 0")
    await world.work()
    assert (await client.get(url)).json() == run and len(world.model.prompts) == MAX_ATTEMPTS
