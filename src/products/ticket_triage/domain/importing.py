"""Reading tickets from a helpdesk's CSV export, and writing the queue back to one."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from foundation.domain.errors import InvalidInput
from foundation.domain.files import read_table, write_table

from .tickets import Ticket, Triaged

MAX_TICKETS, MAX_KEY, MAX_SUBJECT, MAX_BODY, MAX_LABEL = 5000, 100, 1000, 20_000, 100
LABELS = ("urgency", "category", "sentiment")
HEADER = ("id", "urgency", "sure", "category", "sentiment", "subject", "why", "decided_by")


def parse_tickets(data: bytes) -> list[Ticket]:
    columns, rows = read_table(data)
    if "id" not in columns or not {"subject", "body"} & columns:
        found = ", ".join(sorted(columns))[:200] or "none"
        raise InvalidInput(
            "The CSV needs an 'id' column and a 'subject' or 'body' column, separated by commas. "
            f"Columns found: {found}."
        )
    tickets = []
    for number, row in enumerate(rows, 2):
        ticket = Ticket(
            row["id"], row.get("subject", ""), row.get("body", ""),
            {name: row[name].lower() for name in LABELS if row.get(name)},
        )
        if not ticket.text.strip() and not ticket.key:
            continue
        _check(ticket, number)
        tickets.append(ticket)
        if len(tickets) > MAX_TICKETS:
            break
    check_all(tickets)
    return tickets


def check_all(tickets: Sequence[Ticket]) -> None:
    if not tickets:
        raise InvalidInput("There are no tickets.")
    if len(tickets) > MAX_TICKETS:
        raise InvalidInput(f"Triage at most {MAX_TICKETS:,} tickets at a time.")
    seen: set[str] = set()
    for ticket in tickets:
        if ticket.key in seen:
            raise InvalidInput(f"The ticket id {ticket.key} appears more than once.")
        seen.add(ticket.key)


def _check(ticket: Ticket, row: int) -> None:
    if not ticket.key:
        raise InvalidInput(f"Row {row} has no id.")
    if "\x00" in ticket.key + ticket.text + "".join(ticket.labels.values()):
        raise InvalidInput(f"Row {row} contains a character that is not text.")
    sizes = [("id", ticket.key, MAX_KEY), ("subject", ticket.subject, MAX_SUBJECT), ("body", ticket.body, MAX_BODY)]
    for name, text, limit in sizes + [(name, text, MAX_LABEL) for name, text in ticket.labels.items()]:
        if len(text) > limit:
            raise InvalidInput(f"The {name} in row {row} is longer than {limit:,} characters.")


def header() -> str:
    return write_table([HEADER])


def to_csv(tickets: Iterable[Triaged]) -> str:
    return write_table(_row(t) for t in tickets)


def _row(t: Triaged) -> Sequence[str]:
    v = t.verdict
    sure = "yes" if t.decided or not v.unsure else "no"
    why = "; ".join([*v.evidence, *v.notes])
    return (
        t.ticket.key, t.decided or v.urgency, sure, v.category, v.sentiment, t.ticket.subject, why, t.decided_by or ""
    )
