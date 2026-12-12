"""The per-item implementation summary that close-anchor writes once an item lands.

A build's ``summarize-implementation`` stage reads it, through the work bead's
``gc.implementation.summary_path``, as evidence for the build's own summary.
Lite writes it from what it recorded, so no model spends tokens on it.
"""

from __future__ import annotations

from dataclasses import dataclass

from litetools.checks import CommandOutcome

SUMMARY_PATH_KEY = "gc.implementation.summary_path"
"""The work bead key superpowers' summarize-implementation reads."""


@dataclass(frozen=True, slots=True)
class CardSummary:
    """One card of a landed item.

    Attributes:
        number: The card's position, from 1.
        total: How many cards the item has.
        goal: The card's Goal section.
        passed_tier: The tier whose attempt was approved.
        revision: The card's revision at approval, from 1.
        approved_attempt: The approved attempt's key, or an empty string when
            the item was approved before lite recorded it.
        outcomes: How each ``done_when`` command ended on the approved attempt,
            or None when no finished run was found.
    """

    number: int
    total: int
    goal: str
    passed_tier: str
    revision: int
    approved_attempt: str
    outcomes: tuple[CommandOutcome, ...] | None


@dataclass(frozen=True, slots=True)
class ItemSummary:
    """A landed item.

    Attributes:
        anchor_id: The work bead.
        title: The work bead's title.
        target: The branch it landed on.
        base: The commit the item started from.
        landed: The commit the target now contains.
        cards: Every card, in order.
        files: The files changed between ``base`` and ``landed``.
    """

    anchor_id: str
    title: str
    target: str
    base: str
    landed: str
    cards: tuple[CardSummary, ...]
    files: tuple[str, ...]


def _result(outcome: CommandOutcome) -> str:
    if outcome.exit_code is None:
        return "timed out"
    return "pass" if outcome.passed else f"exit {outcome.exit_code}"


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _card_heading(card: CardSummary) -> str:
    which = "" if card.total == 1 else f"Card {card.number} of {card.total}: "
    revision = "" if card.revision == 1 else f" on revision {card.revision}"
    return f"{which}passed at {card.passed_tier}{revision}"


def render(item: ItemSummary) -> str:
    """Return the summary as Markdown, with the sections a build summary draws on."""
    tiers = ", ".join(card.passed_tier for card in item.cards)
    cards = "1 card" if len(item.cards) == 1 else f"{len(item.cards)} cards"
    lines = [
        f"# Implementation summary: {item.anchor_id}",
        "",
        "## Summary",
        "",
        f"{item.anchor_id} ({item.title}) landed {item.landed} on `{item.target}`, from {item.base}.",
        f"It was done as {cards}, approved at {tiers}.",
        "",
        "## Intended Behavior",
        "",
    ]
    for card in item.cards:
        lines += [f"### {_card_heading(card)}", "", card.goal.strip() or "(the card has no Goal)", ""]
    lines += ["## Changed Files", ""]
    lines += [f"- `{path}`" for path in item.files] or ["(none)"]
    lines += ["", "## Verification", ""]
    for card in item.cards:
        attempt = card.approved_attempt or "not recorded"
        lines += [f"### {_card_heading(card)}: approved attempt {attempt}", ""]
        if card.outcomes is None:
            lines += ["No finished done_when run was found for the approved attempt.", ""]
            continue
        lines += ["| done_when command | Result |", "| --- | --- |"]
        lines += [f"| `{_cell(outcome.command)}` | {_result(outcome)} |" for outcome in card.outcomes]
        lines.append("")
    failed = [card for card in item.cards if card.outcomes is not None and not all(o.passed for o in card.outcomes)]
    missing = [card for card in item.cards if card.outcomes is None]
    lines += ["## Remaining Risks", ""]
    if not failed and not missing:
        lines.append("Every card's done_when commands passed on its approved attempt; the reviewer approved each diff.")
    for card in failed:
        lines.append(f"- Card {card.number}: a done_when command did not pass on the approved attempt.")
    for card in missing:
        lines.append(f"- Card {card.number}: its done_when results were not found.")
    return "\n".join(lines) + "\n"
