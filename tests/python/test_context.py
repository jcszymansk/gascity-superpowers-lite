from pathlib import Path

import pytest

from litetools.context import CardRef, Layout, card_at, card_ref, load_env
from litetools.gc import Bead
from litetools.result import Err, Ok


def bead(bead_id: str, **metadata: str) -> Bead:
    return Bead(bead_id, "open", "t", "", "", metadata)


def test_an_anchor_without_lite_cards_has_one_legacy_card() -> None:
    assert card_ref(bead("st-1"), bead("s-1")) == Ok(CardRef(1, 1, True))


def test_the_anchor_names_the_current_card() -> None:
    anchor = bead("st-1", **{"lite.cards": "3", "lite.card": "2"})
    assert card_ref(anchor, bead("s-1")) == Ok(CardRef(2, 3, False))


def test_a_pinned_step_keeps_its_card_after_the_anchor_moves_on() -> None:
    anchor = bead("st-1", **{"lite.cards": "3", "lite.card": "3"})
    assert card_ref(anchor, bead("s-1", **{"lite.card": "2"})) == Ok(CardRef(2, 3, False))


@pytest.mark.parametrize(
    ("cards", "current", "pinned"),
    [("0", "1", ""), ("x", "1", ""), ("2", "", ""), ("2", "3", ""), ("2", "0", ""), ("2", "1", "5"), ("2", "a", "")],
)
def test_invalid_card_metadata_is_refused(cards: str, current: str, pinned: str) -> None:
    anchor = bead("st-1", **{"lite.cards": cards, "lite.card": current})
    step = bead("s-1", **({"lite.card": pinned} if pinned else {}))
    assert isinstance(card_ref(anchor, step), Err)


@pytest.mark.parametrize(
    ("ref", "prefix", "last"),
    [
        (CardRef(1, 1, True), "lite.", True),
        (CardRef(1, 1, False), "lite.", True),
        (CardRef(1, 2, False), "lite.card.1.", False),
        (CardRef(2, 2, False), "lite.card.2.", True),
    ],
)
def test_one_card_keeps_the_plain_keys_and_split_cards_get_their_own(ref: CardRef, prefix: str, last: bool) -> None:
    assert ref.prefix == prefix
    assert ref.is_last is last


def test_layout_puts_numbered_cards_apart_and_a_legacy_card_at_the_root() -> None:
    layout = Layout(Path("/a/st-1"))
    assert layout.draft(2) == Path("/a/st-1/drafts/2.md")
    assert layout.card(CardRef(2, 3, False)).card == Path("/a/st-1/cards/2/card.md")
    assert layout.card(CardRef(1, 1, True)).card == Path("/a/st-1/card.md")
    assert layout.card(CardRef(1, 1, True)).root == Path("/a/st-1")


AGENT_ENV = {"GC_CITY": "/c", "GC_RIG": "st", "GC_RIG_ROOT": "/r", "GC_PACK_DIR": "/p", "GC_SESSION_ID": "s-1"}


def test_load_env_reads_the_slot_the_session_runs_on() -> None:
    env = load_env({**AGENT_ENV, "GC_PROVIDER": " lite-t1 "})
    assert isinstance(env, Ok) and env.value.provider == "lite-t1"


def test_load_env_leaves_the_slot_empty_when_gc_sets_none() -> None:
    env = load_env(AGENT_ENV)
    assert isinstance(env, Ok) and env.value.provider == ""


def test_load_env_keeps_only_the_budget_settings_the_city_sets() -> None:
    env = load_env({**AGENT_ENV, "LITE_T1_ROUNDS": "3", "LITE_T3_ATTEMPTS": "", "LITE_VERIFY_WAIT_SECONDS": "5"})
    assert isinstance(env, Ok) and env.value.budget_env == {"LITE_T1_ROUNDS": "3", "LITE_T3_ATTEMPTS": ""}


def test_each_card_revision_has_its_own_base_run_archive_and_revision_key() -> None:
    card = Layout(Path("/a/st-1")).card(CardRef(2, 3, False))
    assert card.base_dir() == Path("/a/st-1/cards/2/base")
    assert card.base_dir(2) == Path("/a/st-1/cards/2/base.v2")
    assert card.archived(1) == Path("/a/st-1/cards/2/card.v1.md")
    assert CardRef(2, 3, False).revision_key == "lite.card.2.revision"
    assert CardRef(1, 1, False).revision_key == "lite.revision"


def test_card_at_prefers_the_pinned_number_and_names_its_holder_in_errors() -> None:
    anchor = bead("st-1", **{"lite.cards": "3", "lite.card": "3"})
    assert card_at(anchor, "2", "the gate") == Ok(CardRef(2, 3, False))
    assert card_at(anchor, "", "the gate") == Ok(CardRef(3, 3, False))
    assert card_at(anchor, "4", "the gate") == Err("no valid card number for the gate (got '4' of 3)")
    assert card_at(bead("st-1"), "2", "the gate") == Ok(CardRef(1, 1, True))
