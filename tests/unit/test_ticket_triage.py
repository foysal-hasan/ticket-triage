import re
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from foundation.domain.errors import InvalidInput
from products.ticket_triage.domain.evaluation import score, split_known
from products.ticket_triage.domain.importing import MAX_TICKETS, check_all, parse_tickets, to_csv
from products.ticket_triage.domain.labelling import MAX_BODY, Labels, verify
from products.ticket_triage.domain.tickets import Source, Ticket, Triaged, Urgency, Verdict
from products.ticket_triage.module import DATA, load_rules

ENGINE = load_rules()


def run(subject: str, body: str = "") -> Verdict:
    return ENGINE.triage(Ticket("1", subject, body))


def label(**changes: Any) -> dict[str, Any]:
    base = {"id": "1", "urgency": "high", "confident": True, "category": "bug", "sentiment": "neutral",
            "evidence_quote": "payroll is stuck"}
    return base | changes


def with_ai(ticket: Ticket, *labels: dict[str, Any]) -> Verdict:
    answer = Labels.model_validate({"tickets": labels})
    return verify(ticket, ENGINE.triage(ticket), answer, ENGINE.categories)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("My account was hacked", "critical"),
        ("The API is down", "critical"),
        ("I want to end my life", "critical"),
        ("I was charged twice", "high"),
        ("I cant log in", "high"),
        ("I can\u2019t log in", "high"),
        ("Where is the export button?", "normal"),
        ("We were not hacked, only a question", "normal"),
        ("Feature request: dark mode", "low"),
        ("Not urgent: rename my team", "low"),
        ("URGENT!!! change my picture, no rush though", "low"),
    ],
)
def test_a_clear_ticket_gets_its_urgency_without_doubt(text: str, expected: str) -> None:
    verdict = run(text)
    assert (verdict.urgency, verdict.unsure) == (expected, False)


@pytest.mark.parametrize(
    "text",
    [
        "Third email about my refund",
        "Our folder is empty",
        "The export hangs and salaries have to go out today",
        "There are sparks coming from the plug",
        "It would be great to get back the double charge",
        "Suggestion: please fix my invoice by tomorrow, we have a deadline",
        "I am really worried about my invoice",
        "Mein account wurde gestern gehackt und ich komme nicht mehr rein",
        "\u6211\u7684\u8d26\u6237\u88ab\u76d7\u4e86",
        "Hello",
        "",
    ],
)
def test_doubt_ranks_a_ticket_high_and_says_so(text: str) -> None:
    verdict = run(text)
    assert (verdict.urgency, verdict.unsure) == ("high", True)
    assert verdict.notes[0].startswith("Not sure, so ranked high: ")


def test_not_only_does_not_take_a_warning_back() -> None:
    assert run("I was not only hacked but also locked out").urgency == "critical"


def test_no_urgent_ticket_of_the_sample_is_buried() -> None:
    """The first version buried 4 of these 24. The price of finding them is one false alarm."""
    tickets = parse_tickets((DATA / "example.csv").read_bytes())
    verdicts = {t.key: ENGINE.triage(t) for t in tickets}
    urgent = {t.key for t in tickets if Urgency(t.labels["urgency"]).is_urgent}
    ranked = {key for key, v in verdicts.items() if v.urgency.is_urgent}
    assert len(tickets) == 24 and urgent <= ranked and ranked - urgent == {"T-111"}
    assert {key for key, v in verdicts.items() if v.unsure} == {"T-107", "T-110", "T-111", "T-113", "T-122"}


@pytest.mark.parametrize(
    "text,urgency",
    [
        ("Our website is down", "critical"),
        ("The server went down an hour ago", "critical"),
        ("I am unable to sign in to my account", "high"),
        ("We get an error 500 on every page", "high"),
        ("Card payment fails in all of our shops", "high"),
        ("You took 900 euros from my card, I never ordered this", "high"),
        ("Somebody logged in to my account from abroad", "high"),
        ("I received an invoice of a different customer", "high"),
        ("How do I add another user to my subscription?", "normal"),
        ("Is there a way to slow down the slideshow?", "normal"),
    ],
)
def test_a_known_category_does_not_hide_a_sign_of_trouble(text: str, urgency: str) -> None:
    assert run(text).urgency == urgency


def test_what_the_rules_miss_on_tickets_they_were_not_written_for() -> None:
    """The numbers of the documentation. The 34 tickets are invented and were labelled before the rules ran."""
    tickets = parse_tickets((Path(__file__).parent.parent / "ticket_triage_unseen.csv").read_bytes())
    ranked = {t.key for t in tickets if ENGINE.triage(t).urgency.is_urgent}
    urgent = {t.key for t in tickets if Urgency(t.labels["urgency"]).is_urgent}
    missed, false_alarms = urgent - ranked, ranked - urgent
    print(f"{len(missed)} of {len(urgent)} urgent tickets missed: {sorted(missed)}")
    print(f"{len(false_alarms)} of {len(tickets) - len(urgent)} other tickets ranked urgent: {sorted(false_alarms)}")
    assert (len(tickets), len(urgent), len(missed), len(false_alarms)) == (34, 18, 6, 6)


def test_certain_tickets_come_before_unsure_ones() -> None:
    order = [run("dark mode suggestion"), run("Hello"), run("charged twice"), run("hacked")]
    assert [v.urgency for v in sorted(order, key=lambda v: -v.priority)] == ["critical", "high", "high", "low"]
    assert run("charged twice").priority > run("Hello").priority


def test_an_ai_label_with_a_real_quote_is_used() -> None:
    verdict = with_ai(Ticket("1", "Help", "Payroll  is stuck"), label(urgency="critical"))
    assert (verdict.source, verdict.urgency, verdict.unsure) == (Source.AI, "critical", False)


@pytest.mark.parametrize(
    "labels,reason",
    [
        ([label(evidence_quote="the server exploded")], "quote"),
        ([label(evidence_quote="")], "quote"),
        ([label(category="gossip")], "category"),
        ([label(id="999")], "missing"),
        ([label(), label(urgency="low")], "more than one"),
    ],
)
def test_an_ai_label_that_fails_a_check_changes_nothing(labels: list[dict[str, Any]], reason: str) -> None:
    verdict = with_ai(Ticket("1", "Help", "Payroll is stuck"), *labels)
    assert (verdict.source, verdict.urgency, verdict.unsure) == (Source.RULES, "high", True)
    assert reason in verdict.notes[-1]


def test_ai_cannot_lower_a_safety_floor_or_a_certain_rule() -> None:
    hacked = with_ai(Ticket("1", "My account was hacked", ""), label(urgency="low", evidence_quote="was hacked"))
    assert hacked.urgency == "critical" and "safety rule" in hacked.notes[0]
    charged = with_ai(Ticket("1", "I was charged twice", ""), label(urgency="normal", evidence_quote="charged twice"))
    assert (charged.urgency, charged.unsure) == ("high", True) and "higher one stays" in charged.notes[0]


def test_ai_cannot_settle_a_doubt_downwards() -> None:
    label_ = label(urgency="normal", evidence_quote="folder is empty")
    verdict = with_ai(Ticket("1", "Our folder is empty", ""), label_)
    assert (verdict.urgency, verdict.unsure, verdict.source) == ("high", True, Source.AI)
    assert "AI said normal" in verdict.notes[0]
    raised = with_ai(Ticket("1", "Our folder is empty", ""), label_ | {"urgency": "critical"})
    assert (raised.urgency, raised.unsure) == ("critical", False)


def test_a_doubtful_or_partial_ai_reading_ranks_a_calm_ticket_high() -> None:
    ticket = Ticket("1", "Where is my invoice?", "")
    calm = label(urgency="normal", evidence_quote="my invoice")
    assert (with_ai(ticket, calm).urgency, with_ai(ticket, calm).unsure) == ("normal", False)
    doubtful = with_ai(ticket, calm | {"confident": False})
    assert (doubtful.urgency, doubtful.unsure) == ("high", True) and "was not certain" in doubtful.notes[0]
    long = with_ai(Ticket("1", ticket.subject, "Please send it to me. " * (MAX_BODY // 20)), calm)
    assert (long.urgency, long.unsure) == ("high", True) and "only the start" in long.notes[0]


def test_scores_leave_out_labels_that_cannot_be_compared() -> None:
    pairs, unknown = split_known({("critical", "critical"): 1, ("high", "normal"): 1, ("p1", "high"): 3}, list(Urgency))
    result = score(pairs)
    assert result and result.accuracy == 0.5 and unknown == {"p1"}
    assert result.classes["high"].recall == 0 and result.classes["normal"].precision == 0
    assert score({}) is None


@pytest.mark.parametrize(
    "content,reason",
    [
        ("name,text\na,b\n", "Columns found: name, text"),
        ("id,subject\n", "no tickets"),
        ("id,subject\n1,a\n1,b\n", "more than once"),
        ("id,subject\n,a\n", "Row 2 has no id"),
        ("id,subject\n1,a\x00\n", "not text"),
        (f"id,subject\n1,{'x' * 1001}\n", "longer than"),
    ],
)
def test_a_bad_csv_is_explained(content: str, reason: str) -> None:
    with pytest.raises(InvalidInput, match=re.escape(reason)):
        parse_tickets(content.encode())


def test_too_many_tickets_are_refused() -> None:
    with pytest.raises(InvalidInput, match="at most"):
        check_all([Ticket(str(i), "a", "") for i in range(MAX_TICKETS + 1)])


def test_the_exported_queue_is_safe_to_open() -> None:
    csv = to_csv([Triaged(uuid4(), Ticket("1", "=HYPERLINK(1)", ""), run("hello"), None, None, 0)])
    assert "'=HYPERLINK(1)" in csv and csv.startswith("1,high,no,")


def test_hostile_text_does_not_take_long() -> None:
    start = time.process_time()
    for text in ("hacked " * 2800, "not " * 5000, "a" * 20_000, "in 1" * 5000):
        run("x", text)
    assert time.process_time() - start < 2
