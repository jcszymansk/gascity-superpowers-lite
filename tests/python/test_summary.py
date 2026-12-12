from litetools.checks import CommandOutcome
from litetools.summary import CardSummary, ItemSummary, render


PASSED = (CommandOutcome("make test", 0, ""),)


def card(
    goal: str = "Fix it.",
    passed_tier: str = "t1",
    revision: int = 1,
    approved_attempt: str = "t1",
    outcomes: tuple[CommandOutcome, ...] | None = PASSED,
) -> CardSummary:
    return CardSummary(1, 1, goal, passed_tier, revision, approved_attempt, outcomes)


def item(*cards: CardSummary, files: tuple[str, ...] = ("src/a.py",)) -> ItemSummary:
    return ItemSummary("st-1", "fix it", "lite/st-1", "b" * 7, "c" * 7, cards, files)


def test_the_summary_has_every_section_a_build_summary_draws_on() -> None:
    text = render(item(card()))
    for heading in ("## Summary", "## Intended Behavior", "## Changed Files", "## Verification", "## Remaining Risks"):
        assert f"\n{heading}\n" in text
    assert text.startswith("# Implementation summary: st-1\n") and text.endswith("\n")


def test_a_repaired_card_says_which_revision_passed() -> None:
    text = render(item(card(revision=3, passed_tier="t2", approved_attempt="v3.t2")))
    assert "### passed at t2 on revision 3\n" in text
    assert "### passed at t2 on revision 3: approved attempt v3.t2" in text


def test_command_results_name_passes_exit_codes_and_timeouts_and_escape_pipes() -> None:
    outcomes = (CommandOutcome("a | b", 0, ""), CommandOutcome("c", 2, "x"), CommandOutcome("d", None, ""))
    text = render(item(card(outcomes=outcomes)))
    assert "| `a \\| b` | pass |" in text and "| `c` | exit 2 |" in text and "| `d` | timed out |" in text
    assert "- Card 1: a done_when command did not pass on the approved attempt." in text


def test_missing_records_are_named_as_risks_not_hidden() -> None:
    text = render(item(card(outcomes=None, approved_attempt="", goal=" "), files=()))
    assert "approved attempt not recorded" in text
    assert "No finished done_when run was found" in text
    assert "- Card 1: its done_when results were not found." in text
    assert "(the card has no Goal)" in text and "## Changed Files\n\n(none)" in text
