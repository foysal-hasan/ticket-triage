"""Triage with weighted phrases. When the phrases leave doubt, the ticket is ranked high and says why."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import regex

from .tickets import Sentiment, Ticket, Urgency, Verdict

OTHER = "other"
NEGATED = re.compile(
    r"\b(?:not(?! (?:only|just|sure|certain)\b)|never|no longer|isn't|wasn't|aren't|don't(?! know\b)|didn't|without)"
    r"(?:\s+\w+)?\s+$"
)
LOOK_BACK = 40  # characters before a phrase that can negate it
LETTERS = regex.compile(r"[^\W\d_]+")
# Common words that are rare in other languages.
ENGLISH = frozenset(
    """the and to of for is it i my we our you your not with are be this that have has can does how when what where at
by from as but if there please would could should will just been they their any all out up get got need
thanks hi""".split()
)
MIN_WORDS, MIN_ENGLISH = 8, 0.15


def plain(text: str) -> str:
    for curly, straight in (("\u2019", "'"), ("\u2018", "'"), ("\u201c", '"'), ("\u201d", '"')):
        text = text.replace(curly, straight)
    return " ".join(text.split()).casefold()


@dataclass(frozen=True)
class UrgencyRule:
    id: str
    points: int
    floor: Urgency
    cancels: frozenset[str]
    patterns: Sequence[re.Pattern[str]]


class RuleEngine:
    def __init__(self, raw: Mapping[str, Any]):
        self._thresholds = {Urgency(k): int(v) for k, v in raw["thresholds"].items()}
        self._urgency = [
            UrgencyRule(
                r["id"], int(r["points"]), Urgency(r.get("floor", "low")), frozenset(r.get("cancels", ())),
                _compile(r["patterns"]),
            )
            for r in raw["urgency"]
        ]
        self._categories = {name: _compile(patterns) for name, patterns in raw["categories"].items()}
        self._sentiment = {Sentiment(name): _compile(patterns) for name, patterns in raw["sentiment"].items()}

    @property
    def categories(self) -> list[str]:
        return [*self._categories, OTHER]

    def triage(self, ticket: Ticket) -> Verdict:
        text = plain(ticket.text)
        matched = [(rule, hits[0]) for rule in self._urgency if (hits := _hits(rule.patterns, text))]
        score = sum(rule.points for rule, _ in matched)
        floor = max((rule.floor for rule, _ in matched), key=lambda u: u.rank, default=Urgency.LOW)
        urgency = max(self._from_score(score), floor, key=lambda u: u.rank)
        category, sentiment = self._category(text, plain(ticket.subject)), self._mood(text)
        doubts = [] if urgency.is_urgent else _doubts(text, matched, category, sentiment)
        return Verdict(
            urgency=Urgency.HIGH if doubts else urgency,
            category=category,
            sentiment=sentiment,
            score=score,
            floor=floor,
            evidence=[f'{rule.id}: "{hit}"' for rule, hit in matched],
            unsure=bool(doubts),
            notes=[f"Not sure, so ranked high: {'; '.join(doubts)}."] if doubts else [],
        )

    def _from_score(self, score: int) -> Urgency:
        levels = (Urgency.CRITICAL, Urgency.HIGH, Urgency.NORMAL)
        return next((u for u in levels if score >= self._thresholds[u]), Urgency.LOW)

    def _category(self, text: str, subject: str) -> str:
        """A phrase in the subject counts twice. A tie goes to the category that is listed first."""
        counts = {name: len(_hits(p, text)) + len(_hits(p, subject)) for name, p in self._categories.items()}
        best = max(counts, key=lambda name: counts[name])
        return best if counts[best] else OTHER

    def _mood(self, text: str) -> Sentiment:
        negative, positive = (
            len(_hits(self._sentiment[s], text)) for s in (Sentiment.NEGATIVE, Sentiment.POSITIVE)
        )
        if negative == positive:
            return Sentiment.NEUTRAL
        return Sentiment.NEGATIVE if negative > positive else Sentiment.POSITIVE


def _doubts(
    text: str, matched: Sequence[tuple[UrgencyRule, str]], category: str, sentiment: Sentiment
) -> list[str]:
    """Reasons why a ticket below high may still be urgent."""
    if not text:
        return ["the ticket has no text"]
    cancelled = {name for rule, _ in matched for name in rule.cancels}
    signs = [hit for rule, hit in matched if rule.points >= 0 and rule.id not in cancelled]
    doubts = [f"“{hit}” can mean it is urgent" for hit in signs]
    if sentiment is Sentiment.NEGATIVE:
        doubts.append("the customer sounds upset")
    if not _looks_english(text):
        doubts.append("it does not look like English, the only language of the rules")
    elif not matched and category == OTHER and sentiment is Sentiment.NEUTRAL:
        doubts.append("no rule recognises what it is about")
    return doubts


def _looks_english(text: str) -> bool:
    words = LETTERS.findall(text)
    if len(words) < MIN_WORDS:
        return text.isascii()
    return sum(w in ENGLISH for w in words) / len(words) >= MIN_ENGLISH


def _compile(patterns: Iterable[str]) -> list[re.Pattern[str]]:
    return [re.compile(rf"\b(?:{p})\b") for p in patterns]


def _hits(patterns: Iterable[re.Pattern[str]], text: str) -> list[str]:
    """Different phrases that were found, without those negated just before ("not hacked")."""
    found = {
        match.group(): None
        for pattern in patterns for match in pattern.finditer(text)
        if not NEGATED.search(text[max(0, match.start() - LOOK_BACK) : match.start()])
    }
    return list(found)
