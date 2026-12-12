"""Consistency of the lite v2 pack files: formulas, step texts, agents, slots and commands."""

import re
import tomllib
from pathlib import Path
from typing import Any

import pytest

from litetools import budget

PACK = Path(__file__).resolve().parents[2]
V2_FORMULAS = ("superpowers-lite-work", "superpowers-lite-work-item", "superpowers-lite-next")
TIERS = ("t1", "t2", "t3")
AGENTS = ("operator", "card-cutter", *(f"executor-{t}" for t in TIERS), *(f"card-reviewer-{t}" for t in TIERS))
SLOTS = (
    "lite-t1", "lite-t2", "lite-t3", "lite-plan", "lite-review", "lite-review-cross", "lite-ops",
    *(f"lite-card-review-{t}" for t in TIERS),
)
STEP_COMMANDS = {
    "prepare-worktree": {"prepare-worktree"},
    "cut-card": {"cut-card-start", "cut-card-finish"},
    "attempt": {"attempt-start", "attempt-finish", "run"},
    "verify": {"verify", "verdict"},
    "approval": {"approval"},
    "land": {"land"},
    "close-anchor": {"close-anchor"},
}
COMMAND_RE = re.compile(r"gc superpowers-lite ([a-z-]+)")


def _toml(path: Path) -> dict[str, Any]:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def _all_steps(name: str) -> list[dict[str, Any]]:
    data = _toml(PACK / "formulas" / f"{name}.formula.toml")
    steps: list[dict[str, Any]] = data.get("steps", []) + data.get("template", [])
    return steps


def _steps(name: str) -> list[dict[str, Any]]:
    """The steps an agent runs: everything but scope bodies, which gc closes itself."""
    return [s for s in _all_steps(name) if s.get("metadata", {}).get("gc.kind") != "scope"]


def _commands() -> set[str]:
    return {path.name for path in (PACK / "commands").iterdir() if path.is_dir()}


@pytest.mark.parametrize("name", V2_FORMULAS)
def test_every_step_routes_to_a_lite_agent(name: str) -> None:
    for step in _steps(name):
        target = step["metadata"]["gc.run_target"]
        assert target.startswith("superpowers-lite."), step["id"]
        for tier in TIERS:
            assert target.removeprefix("superpowers-lite.").replace("{tier}", tier) in AGENTS, step["id"]


def test_attempts_and_verifies_route_to_the_agent_of_their_tier() -> None:
    for name in V2_FORMULAS[1:]:
        for step in _steps(name):
            meta = step["metadata"]
            role = {"attempt": "executor", "verify": "card-reviewer"}.get(meta["lite.step"])
            if role:
                assert meta["gc.run_target"] == f"superpowers-lite.{role}-{meta['lite.tier']}", step["id"]


def test_card_review_slots_sit_one_model_up_from_t1_and_on_t3_for_t3() -> None:
    providers = _toml(PACK / "pack.toml")["providers"]
    bases = {t: providers[f"lite-card-review-{t}"]["base"] for t in TIERS}
    assert bases == {"t1": "provider:lite-t2", "t2": "provider:lite-t2", "t3": "provider:lite-t3"}
    for tier in TIERS:
        assert _toml(PACK / "agents" / f"card-reviewer-{tier}" / "agent.toml")["provider"] == f"lite-card-review-{tier}"


@pytest.mark.parametrize("name", V2_FORMULAS[1:])
def test_every_step_text_exists_and_names_its_commands(name: str) -> None:
    formula_dir = PACK / "formulas"
    for step in _steps(name):
        kind = step["metadata"]["lite.step"]
        text = (formula_dir / step["description_file"]).resolve().read_text(encoding="utf-8")
        assert set(COMMAND_RE.findall(text)) == STEP_COMMANDS[kind], step["id"]
        assert len(text.encode()) < 4096, step["id"]


def test_step_kinds_match_the_commands_that_check_them() -> None:
    source = (PACK / "assets" / "litetools" / "commands.py").read_text(encoding="utf-8")
    expected = set(re.findall(r'_claimed_step\(ctx, "([a-z-]+)"\)', source))
    used = {step["metadata"]["lite.step"] for name in V2_FORMULAS[1:] for step in _steps(name)}
    assert used == expected == set(STEP_COMMANDS)


def test_tiered_steps_carry_their_tier_attempt_and_round() -> None:
    for name in V2_FORMULAS[1:]:
        for step in _steps(name):
            if step["metadata"]["lite.step"] in {"attempt", "verify"}:
                assert step["metadata"]["lite.tier"] in {"t1", "{tier}"}, step["id"]
                if step["metadata"]["lite.tier"] == "{tier}":
                    assert step["metadata"]["lite.attempt_number"] == "{attempt}", step["id"]
                    assert step["metadata"]["lite.round"] == "{round}", step["id"]


def test_every_bond_passes_the_whole_decision() -> None:
    bonding = {(name, step["metadata"]["lite.step"]) for name in V2_FORMULAS[1:] for step in _steps(name) if "on_complete" in step}
    assert bonding == {
        ("superpowers-lite-work-item", "verify"),
        ("superpowers-lite-next", "verify"),
        ("superpowers-lite-next", "approval"),
    }
    bonds = [step["on_complete"] for name in V2_FORMULAS[1:] for step in _steps(name) if "on_complete" in step]
    for bond in bonds:
        assert bond["bond"] == "superpowers-lite-next" and bond["for_each"] == "output.next"
        assert bond["sequential"] is True
        for var in ("action", "tier", "attempt", "round", "gate"):
            assert bond["vars"][var] == f"{{item.{var}}}", var
    declared = _toml(PACK / "formulas" / "superpowers-lite-next.formula.toml")["vars"]
    assert (declared["attempt"]["default"], declared["round"]["default"], declared["gate"]["default"]) == ("1", "1", "no")
    assert declared["tier"]["default"] == "" and declared["action"]["required"] is True


def test_each_fragment_action_selects_its_steps() -> None:
    steps = {s["metadata"]["lite.step"]: s for s in _steps("superpowers-lite-next")}
    assert set(steps) == {"approval", "attempt", "verify", "land", "close-anchor"}
    assert {k: s["condition"] for k, s in steps.items()} == {
        "approval": "{{action}} == gate",
        "attempt": "{{action}} == attempt",
        "verify": "{{action}} == attempt",
        "land": "{{action}} == land",
        "close-anchor": "{{action}} == land",
    }
    assert steps["approval"]["gate"]["type"] == "human"
    assert "gate" not in steps["attempt"] and "needs" not in steps["attempt"]


def test_the_approval_step_carries_its_gate_and_the_attempt_it_guards() -> None:
    meta = next(s for s in _steps("superpowers-lite-next") if s["metadata"]["lite.step"] == "approval")["metadata"]
    assert (meta["lite.gate"], meta["lite.tier"], meta["lite.attempt_number"], meta["lite.round"]) == (
        "{gate}", "{tier}", "{attempt}", "{round}"
    )


def test_every_item_step_aborts_the_item_scope_when_it_fails() -> None:
    steps = _all_steps("superpowers-lite-work-item")
    bodies = [s for s in steps if s.get("metadata", {}).get("gc.kind") == "scope"]
    assert len(bodies) == 1
    body = bodies[0]
    assert body["metadata"]["gc.scope_role"] == "body"
    members = _steps("superpowers-lite-work-item")
    assert sorted(body["needs"]) == sorted(m["id"] for m in members)
    for member in members:
        meta = member["metadata"]
        assert meta["gc.scope_ref"] == body["id"], member["id"]
        assert meta["gc.scope_role"] == "member", member["id"]
        assert meta["gc.on_fail"] == "abort_scope", member["id"]


def test_fragment_steps_inherit_the_scope_instead_of_naming_one() -> None:
    # gc copies gc.scope_ref and gc.on_fail from the verify fanout onto bonded
    # steps only when they carry none, so a fragment that named a scope would
    # escape the item's.
    for step in _all_steps("superpowers-lite-next"):
        assert not {"gc.scope_ref", "gc.scope_role", "gc.on_fail", "gc.kind"} & set(step["metadata"]), step["id"]


def test_every_command_has_a_runner_and_a_cli_subcommand() -> None:
    cli = (PACK / "assets" / "litetools" / "cli.py").read_text(encoding="utf-8")
    for command in _commands():
        run = (PACK / "commands" / command / "run.sh").read_text(encoding="utf-8")
        assert f"assets/lite.py\" {command} " in run, command
        assert f'"{command}"' in cli, command
    named = {c for path in (PACK / "assets" / "workflows" / "superpowers-lite-work-item").glob("*.md")
             for c in COMMAND_RE.findall(path.read_text(encoding="utf-8"))}
    prompts = {c for path in (PACK / "agents").glob("*/prompt.template.md")
               for c in COMMAND_RE.findall(path.read_text(encoding="utf-8"))}
    fragment = COMMAND_RE.findall((PACK / "template-fragments" / "lite-step-worker.template.md").read_text(encoding="utf-8"))
    assert named | prompts | set(fragment) <= _commands()


def test_agents_use_only_slots() -> None:
    assert sorted(path.name for path in (PACK / "agents").iterdir()) == sorted(AGENTS)
    for agent in AGENTS:
        config = _toml(PACK / "agents" / agent / "agent.toml")
        assert config["scope"] == "rig"
        assert config["provider"] in SLOTS
        assert "option_defaults" not in config
        prompt = (PACK / "agents" / agent / "prompt.template.md").read_text(encoding="utf-8")
        assert '{{ template "lite-step-worker" . }}' in prompt


def test_slots_set_model_and_effort_or_inherit() -> None:
    providers = _toml(PACK / "pack.toml")["providers"]
    assert sorted(providers) == sorted(SLOTS)
    for name, slot in providers.items():
        if slot["base"].startswith("provider:"):
            assert slot["base"].removeprefix("provider:") in SLOTS, name
        else:
            assert set(slot["option_defaults"]) >= {"model", "effort"}, name
            assert slot["option_defaults"]["model"].startswith("claude-"), name


@pytest.mark.parametrize("name", ["superpowers-lite-work", "superpowers-lite-build"])
def test_each_entry_formula_declares_every_budget_var_unset(name: str) -> None:
    declared = _toml(PACK / "formulas" / f"{name}.formula.toml")["vars"]
    for setting in budget.SETTINGS:
        assert declared[setting.var_name]["default"] == ""
        assert "1 to 10" in declared[setting.var_name]["description"]


def test_executor_prompts_allow_unlisted_files_as_the_attempt_step_does() -> None:
    step = (PACK / "assets" / "workflows" / "superpowers-lite-work-item" / "attempt.md").read_text(encoding="utf-8")
    assert "say in your summary which file and" in step
    for tier in TIERS:
        prompt = (PACK / "agents" / f"executor-{tier}" / "prompt.template.md").read_text(encoding="utf-8")
        assert "only the files" not in prompt, tier
        assert "say in your summary which" in prompt and "the reviewer judges it" in prompt, tier


def test_lite_build_implements_through_the_tiered_loop_in_separate_sessions() -> None:
    build = _toml(PACK / "formulas" / "superpowers-lite-build.formula.toml")
    work = _toml(PACK / "formulas" / "superpowers-lite-work.formula.toml")
    steps = {step["id"]: step for step in build["steps"]}
    implement, drain = steps["implement"], work["steps"][0]
    assert implement["drain"] == drain["drain"] == {
        "context": "separate", "formula": "superpowers-lite-work-item", "member_access": "exclusive",
    }
    assert implement["metadata"] == drain["metadata"] == {"gc.run_target": "superpowers-lite.operator"}
    assert implement["condition"] == "{{drain_policy}} == separate"
    assert "implement-same-session" not in steps
    assert build["metadata"]["gc"]["methodology"]["allowed_drain_policies"] == ["separate"]
    assert build["vars"]["implementation_item_formula"]["default"] == "superpowers-lite-work-item"
    assert build["vars"]["implementation_formula"]["default"] == "superpowers-lite-work"
    text = (PACK / "formulas" / implement["description_file"]).resolve().read_text(encoding="utf-8")
    assert "superpowers-lite-work-item" in text and "Superpowers implementation skill" not in text
    for command in COMMAND_RE.findall(text):
        assert command in _commands(), command
