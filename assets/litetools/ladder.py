"""The escalation ladder: which step follows a verified attempt.

Each tier has a budget of attempts and rounds (see ``budget``). An attempt
starts from the card's base; a round is one executor session within it, and
every round after the first continues from the previous round's commit::

    approve ──────────────────────► next card at t1, or land after the last card
    correct ─ rounds left ────────► next round of this attempt
            └ last round ─┐
    restart ─ attempts left ──────► next attempt at this tier, from the card's base
            └ last attempt ───────► escalate: t1 ► t2 ► (human gate) t3 ► blocked
    executor blocker: work ───────► escalate at once
    executor blocker: card ───────► card gate, whatever the tier: a human repairs
                                    the card (resume) or gives the item up (abandon)

An item whose bead was cut into several cards climbs the ladder once per card,
in card order; every card starts again at t1. Only the last card's approval
lands, so the target branch receives the item's cards together or not at all.

A blocker skips the tier's remaining rounds and attempts, because the same
model would stop at the same place. A blocker in the card itself (a
``done_when`` command that fails without the change, rules that contradict
each other or the code) skips the higher tiers too: they would get the same
card and stop at the same place. The item waits at a card gate instead, with
its worktree and its place in the drain, and its next attempt is the first T1
attempt on the repaired card, unless the human escalates. The T3 gate opens
once, when a card first escalates into t3, not again for later t3 attempts or
rounds.

The verify step writes the decision as ``gc.output_json``; its
``on_complete`` bonds ``superpowers-lite-next`` once per entry of ``next``.
Each entry names one fragment (see ``Fragment``): an attempt, a human gate or
the landing. A gate's approval step bonds the attempt behind it only once
the gate closes, because gc fixes a fragment's steps when it bonds it, and
what follows a card gate is decided by the human who closes it.
``blocked`` bonds nothing, and the verify step closes as failed so the item
fails with it.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from enum import Enum
from typing import Iterable

from litetools.result import Err, Ok, Result


class Tier(Enum):
    """Executor tiers, cheapest first."""

    T1 = "t1"
    T2 = "t2"
    T3 = "t3"


class Verdict(Enum):
    """The outcome of verifying one attempt."""

    APPROVE = "approve"
    CORRECT = "correct"
    RESTART = "restart"


class Blocker(Enum):
    """What stopped an executor that reported a blocker."""

    CARD = "card"
    """The card cannot be met as written; no executor can finish it."""
    WORK = "work"
    """The card is sound, but this executor could not make the change work."""


class Gate(Enum):
    """The human gate in front of an attempt, if any."""

    NO = "no"
    T3 = "t3"
    """A card's first T3 attempt waits for a human to approve the cost."""
    CARD = "card"
    """The card could not be met as written; a human repairs it, or escalates, first."""


def parse_gate(raw: str) -> Result[Gate, str]:
    """Parse a ``gate`` value; ``yes``, its meaning before card gates, still means ``t3``."""
    if raw == "yes":
        return Ok(Gate.T3)
    found = next((g for g in Gate if g.value == raw), None)
    return Ok(found) if found is not None else Err(f"{raw!r} is not a gate (no, t3 or card)")


class Fragment(Enum):
    """The ``action`` of a ``superpowers-lite-next`` entry: which fragment it bonds."""

    ATTEMPT = "attempt"
    GATE = "gate"
    LAND = "land"


class Action(Enum):
    """What runs after a verify step."""

    T1 = "t1"
    T2 = "t2"
    T3 = "t3"
    LAND = "land"
    BLOCKED = "blocked"


_ESCALATION = {Tier.T1: Action.T2, Tier.T2: Action.T3, Tier.T3: Action.BLOCKED}
_COUNT = r"(?:[2-9]|[1-9][0-9]+)"
_KEY = re.compile(rf"(?:v(?P<revision>{_COUNT})\.)?(?P<tier>t[123])(?:\.a(?P<number>{_COUNT}))?(?:\.r(?P<round>{_COUNT}))?")


@dataclass(frozen=True, slots=True)
class Attempt:
    """One executor session on a card.

    Attributes:
        tier: The executor tier.
        number: Which attempt at the tier, from 1; each starts from the card's base.
        round: Which round of the attempt, from 1; each later round continues the previous one.
        revision: Which revision of the card, from 1; ``resume`` makes a new one
            after a human repairs the card, and each revision climbs the ladder anew.
    """

    tier: Tier
    number: int
    round: int
    revision: int = 1

    @property
    def key(self) -> str:
        """The attempt's name in metadata and artifact paths: ``t1``, ``t1.r2``, ``t1.a2.r3``, ``v2.t1``.

        Parts equal to 1 are left out, so a tier's first session on a card
        never repaired is plainly ``t1``.
        """
        revision = f"v{self.revision}." if self.revision > 1 else ""
        number = f".a{self.number}" if self.number > 1 else ""
        rounds = f".r{self.round}" if self.round > 1 else ""
        return f"{revision}{self.tier.value}{number}{rounds}"

    def at_revision(self, revision: int) -> "Attempt":
        """Return this attempt on another revision of its card."""
        return replace(self, revision=revision)

    def earlier_rounds(self) -> tuple["Attempt", ...]:
        """Return this attempt's rounds up to and including this one, first round first."""
        return tuple(replace(self, round=r) for r in range(1, self.round + 1))


@dataclass(frozen=True, slots=True)
class TierLimits:
    """How many attempts, and rounds per attempt, one tier gets.

    Attributes:
        attempts: The number of attempts, at least 1.
        rounds: The number of rounds per attempt, at least 1.
    """

    attempts: int
    rounds: int

    def allows(self, attempt: Attempt) -> bool:
        """Return True when ``attempt`` lies within these limits."""
        return attempt.number <= self.attempts and attempt.round <= self.rounds


def highest(tiers: Iterable[Tier]) -> Result[Tier, str]:
    """Return the most expensive of ``tiers``: the tier an item of several cards passed at."""
    order = list(Tier)
    ranked = sorted(tiers, key=order.index)
    return Ok(ranked[-1]) if ranked else Err("no tiers to rank")


def first_attempt(tier: Tier, revision: int = 1) -> Attempt:
    """Return the first round of the first attempt at ``tier`` on revision ``revision`` of the card."""
    return Attempt(tier, 1, 1, revision)


def parse_attempt(key: str) -> Result[Attempt, str]:
    """Parse an attempt key such as ``t1``, ``t1.r2``, ``t2.a2.r3`` or ``v2.t1``."""
    match = _KEY.fullmatch(key)
    if match is None:
        return Err(f"{key!r} is not an attempt key")
    return Ok(
        Attempt(
            Tier(match.group("tier")),
            int(match.group("number") or 1),
            int(match.group("round") or 1),
            int(match.group("revision") or 1),
        )
    )


def _count(raw: str, name: str) -> Result[int, str]:
    if not raw:
        return Ok(1)
    if not raw.isascii() or not raw.isdigit() or int(raw) < 1:
        return Err(f"no valid {name} (got {raw!r})")
    return Ok(int(raw))


def attempt_of(tier_value: str, number_value: str, round_value: str) -> Result[Attempt, str]:
    """Build an attempt from a step's ``lite.tier``, ``lite.attempt_number`` and ``lite.round``.

    An empty number or round means 1. The attempt is on the card's first
    revision; the card's current revision is known from the work bead (see
    ``Attempt.at_revision``). Whether the attempt fits the item's budget is
    checked where the budget is known.
    """
    tier = next((t for t in Tier if t.value == tier_value), None)
    if tier is None:
        return Err(f"no valid lite.tier (got {tier_value!r})")
    number = _count(number_value, "lite.attempt_number")
    if isinstance(number, Err):
        return number
    rounds = _count(round_value, "lite.round")
    if isinstance(rounds, Err):
        return rounds
    return Ok(Attempt(tier, number.value, rounds.value))


@dataclass(frozen=True, slots=True)
class Decision:
    """A verify step's result.

    Attributes:
        action: The next action.
        next_attempt: The attempt the next action runs, if it runs one.
        gate: The human gate the next attempt waits behind, if any.
        outcome: The ``gc.outcome`` the verify step closes with.
        output_json: The ``gc.output_json`` that drives ``on_complete``.
    """

    action: Action
    next_attempt: Attempt | None
    gate: Gate
    outcome: str
    output_json: str


def _entry(action: Action, attempt: Attempt | None, gate: Gate) -> dict[str, str]:
    """Return the ``superpowers-lite-next`` entry that runs ``action``."""
    if action is Action.LAND or attempt is None:
        return {"action": Fragment.LAND.value, "tier": "", "attempt": "1", "round": "1", "gate": Gate.NO.value}
    fragment = Fragment.ATTEMPT if gate is Gate.NO else Fragment.GATE
    return {
        "action": fragment.value,
        "tier": attempt.tier.value,
        "attempt": str(attempt.number),
        "round": str(attempt.round),
        "gate": gate.value,
    }


def _next(action: Action, attempt: Attempt | None, gate: Gate = Gate.NO) -> Decision:
    entry = _entry(action, attempt, gate)
    return Decision(action, attempt, gate, "pass", json.dumps({"next": [entry]}))


def _blocked() -> Decision:
    return Decision(Action.BLOCKED, None, Gate.NO, "fail", json.dumps({"next": []}))


def _escalate(attempt: Attempt) -> Decision:
    action = _ESCALATION[attempt.tier]
    if action is Action.BLOCKED:
        return _blocked()
    following = first_attempt(Tier(action.value), attempt.revision)
    return _next(action, following, Gate.T3 if action is Action.T3 else Gate.NO)


def escalated(attempt: Attempt) -> Result[Attempt, str]:
    """Return the first attempt at the tier above ``attempt``'s, on the same revision of the card."""
    action = _ESCALATION[attempt.tier]
    if action is Action.BLOCKED:
        return Err(f"no tier lies above {attempt.tier.value}")
    return Ok(first_attempt(Tier(action.value), attempt.revision))


def past_gate(attempt: Attempt) -> Decision:
    """Return the decision an approval step writes once its gate closed: run ``attempt``."""
    return _next(Action(attempt.tier.value), attempt)


def decide(
    attempt: Attempt, verdict: Verdict, blocker: Blocker | None, last_card: bool, limits: TierLimits
) -> Decision:
    """Return the decision for ``attempt`` after ``verdict``.

    Args:
        attempt: The attempt just verified.
        verdict: Approve, correct or restart.
        blocker: What the executor reported as blocking it, or None when it
            reported none. Another session of the same model would hit a
            ``WORK`` blocker again, and every tier a ``CARD`` blocker, which
            therefore waits for a human at a card gate.
        last_card: False when the item has cards after the one ``attempt``
            served, so an approval moves on to the next card instead of landing.
        limits: The budget of ``attempt``'s tier.
    """
    if verdict is Verdict.APPROVE:
        return _next(Action.LAND, None) if last_card else _next(Action.T1, first_attempt(Tier.T1))
    if blocker is Blocker.CARD:
        return _next(Action.T1, first_attempt(Tier.T1, attempt.revision + 1), Gate.CARD)
    if blocker is Blocker.WORK:
        return _escalate(attempt)
    action = Action(attempt.tier.value)
    if verdict is Verdict.CORRECT and attempt.round < limits.rounds:
        return _next(action, replace(attempt, round=attempt.round + 1))
    if attempt.number < limits.attempts:
        return _next(action, replace(attempt, number=attempt.number + 1, round=1))
    return _escalate(attempt)
