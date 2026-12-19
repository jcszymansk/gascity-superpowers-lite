"""End-to-end tests of the pack commands against a fake gc and real git."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from collections.abc import Callable
from typing import Any

import pytest

from litetools import card as cards
from litetools import checks, commands
from litetools.context import load_env
from litetools.gc import Gc
from litetools.ladder import Tier, first_attempt
from litetools.result import Err, Ok

PACK = Path(__file__).resolve().parents[2]
FAKE_GC = Path(__file__).resolve().parent / "fake_gc.py"
ANCHOR, CONVOY, PARENT, ROOT = "st-1", "st-cv-1", "st-cv-0", "st-wf-1"
ME = "lite-session-1"

CARD = """+++
schema = "lite.card.v1"
id = "st-1"
kind = "bugfix"
files = ["src/app.txt", "tests/app_test.txt"]
done_when = ["grep -q fixed src/app.txt"]
+++

## Goal

The app prints fixed.

## Interfaces

None.

## Context

src/app.txt:1 holds broken.

## Steps

1. Replace broken with fixed.

## Out of scope

Everything else.

## Baseline

- `grep -q fixed src/app.txt`: src/app.txt still says broken until the fix.
"""


def with_done_when(command: str, card: str = CARD) -> str:
    """``card`` with its one done_when command, and the Baseline line naming it, replaced by ``command``."""
    return card.replace('done_when = ["grep -q fixed src/app.txt"]', f"done_when = [{json.dumps(command)}]").replace(
        "- `grep -q fixed src/app.txt`:", f"- `{command}`:"
    )


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def attempt_trailer(repo: Path) -> str:
    """Return the ``Lite-Attempt`` trailer of the repository's last commit."""
    return git(repo, "log", "-1", "--format=%(trailers:key=Lite-Attempt,valueonly)")


@dataclass
class World:
    """A city, a rig repository, a fake bead store and a way to run commands."""

    tmp: Path
    city: Path
    rig: Path
    state_path: Path

    @property
    def state(self) -> dict[str, Any]:
        data: dict[str, Any] = json.loads(self.state_path.read_text())
        return data

    def save(self, state: dict[str, Any]) -> None:
        self.state_path.write_text(json.dumps(state))

    def bead(self, bead_id: str) -> dict[str, Any]:
        bead: dict[str, Any] = self.state["beads"][bead_id]
        return bead

    def meta(self, bead_id: str) -> dict[str, str]:
        meta: dict[str, str] = self.bead(bead_id).get("metadata", {})
        return meta

    def add_step(
        self, bead_id: str, step: str, tier: str = "", issue_type: str = "task", round_: str = "", number: str = ""
    ) -> None:
        state = self.state
        meta = {"gc.root_bead_id": ROOT, "lite.step": step}
        if tier:
            meta["lite.tier"] = tier
        if number:
            meta["lite.attempt_number"] = number
        if round_:
            meta["lite.round"] = round_
        state["beads"][bead_id] = {"id": bead_id, "status": "open", "title": f"{step} {tier}", "description": f"Run `gc superpowers-lite {step}`.", "assignee": "", "issue_type": issue_type, "metadata": meta}
        state["claim_queue"] = [bead_id]
        self.save(state)

    def run(self, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        base = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.tmp),
            "GC_CITY": str(self.city),
            "GC_RIG": "st",
            "GC_RIG_ROOT": str(self.rig),
            "GC_SESSION_ID": ME,
            "GC_PACK_DIR": str(PACK),
            "FAKE_GC_STATE": str(self.state_path),
            "LITE_GC_BIN": str(FAKE_GC),
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
        }
        return subprocess.run([sys.executable, str(PACK / "assets" / "lite.py"), *args], env={**base, **(env or {})}, capture_output=True, text=True, check=False)

    def claim_and_run(
        self,
        bead_id: str,
        step: str,
        *args: str,
        tier: str = "",
        round_: str = "",
        number: str = "",
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        self.add_step(bead_id, step, tier, round_=round_, number=number)
        claimed = self.run("claim", env=env)
        assert claimed.returncode == 0, claimed.stderr
        return self.run(*args, env=env)

    @property
    def worktree(self) -> Path:
        return self.city / ".gc" / "worktrees" / "st" / ANCHOR

    @property
    def artifacts(self) -> Path:
        return self.city / ".gc" / "artifacts" / "st" / "superpowers-lite" / ANCHOR

    def card_dir(self, number: int = 1) -> Path:
        return self.artifacts / "cards" / str(number)

    def draft(self, number: int = 1) -> Path:
        path = self.artifacts / "drafts" / f"{number}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        return path


@pytest.fixture
def world(tmp_path: Path) -> World:
    os.chmod(FAKE_GC, 0o755)
    rig = tmp_path / "rig"
    rig.mkdir()
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    os.environ.update(env)
    git(rig, "init", "-q", "-b", "main")
    (rig / "src").mkdir()
    (rig / "tests").mkdir()
    (rig / "src" / "app.txt").write_text("broken\n")
    (rig / "tests" / "app_test.txt").write_text("#[test]\nfn works() {}\n")
    (rig / ".gitignore").write_text("build/\n")
    git(rig, "add", "-A")
    git(rig, "commit", "-q", "-m", "init")
    city = tmp_path / "city"
    city.mkdir()
    beads = {
        ANCHOR: {"id": ANCHOR, "status": "open", "title": "fix the app", "description": "It prints broken.", "assignee": "", "metadata": {}},
        CONVOY: {"id": CONVOY, "status": "open", "title": "unit", "description": "", "assignee": "", "metadata": {"gc.synthetic_kind": "drain-unit-convoy", "gc.drain_member_id": ANCHOR, "gc.parent_convoy_id": PARENT}},
        PARENT: {"id": PARENT, "status": "open", "title": "convoy", "description": "", "assignee": "", "metadata": {}},
        ROOT: {"id": ROOT, "status": "open", "title": "item", "description": "", "assignee": "", "metadata": {"gc.kind": "workflow", "gc.input_convoy_id": CONVOY}},
    }
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps({"beads": beads, "me": ME, "rigs": [{"name": "st", "default_branch": "main"}]}))
    return World(tmp_path, city, rig, state_path)


def prepared(world: World) -> None:
    result = world.claim_and_run("s-prep", "prepare-worktree", "prepare-worktree")
    assert result.returncode == 0, result.stderr


def sealed(world: World, card: str = CARD) -> None:
    prepared(world)
    world.draft().write_text(card)
    result = world.claim_and_run("s-cut", "cut-card", "cut-card-finish")
    assert result.returncode == 0, result.stderr


def attempted(
    world: World,
    tier: str,
    content: str,
    extra: dict[str, str] | None = None,
    round_: str = "",
    name: str = "",
    number: str = "",
) -> None:
    started = world.claim_and_run(
        name or f"s-att-{tier}{number}{round_}", "attempt", "attempt-start", tier=tier, round_=round_, number=number
    )
    assert started.returncode == 0, started.stderr
    (world.worktree / "src" / "app.txt").write_text(content)
    for name, text in (extra or {}).items():
        (world.worktree / name).parent.mkdir(parents=True, exist_ok=True)
        (world.worktree / name).write_text(text)
    finished = world.run("attempt-finish", "--subject", f"make the {tier} change", "--summary", f"{tier} change")
    assert finished.returncode == 0, finished.stderr


def verified(
    world: World, tier: str, round_: str = "", name: str = "", number: str = ""
) -> subprocess.CompletedProcess[str]:
    return world.claim_and_run(
        name or f"s-ver-{tier}{number}{round_}", "verify", "verify", tier=tier, round_=round_, number=number
    )


def nxt(tier: str, attempt: int = 1, round_: int = 1, gate: str = "no") -> dict[str, list[dict[str, str]]]:
    """The gc.output_json a verify or approval step writes for one next step: an attempt at ``tier``,
    the gate in front of it, or ``land``."""
    if tier == "land":
        return {"next": [{"action": "land", "tier": "", "attempt": "1", "round": "1", "gate": "no"}]}
    action = "attempt" if gate == "no" else "gate"
    return {"next": [{"action": action, "tier": tier, "attempt": str(attempt), "round": str(round_), "gate": gate}]}


def output(world: World, step: str) -> Any:
    return json.loads(world.meta(step)["gc.output_json"])


# --- prepare-worktree ----------------------------------------------------------


def test_prepare_worktree_creates_the_worktree_and_records_it(world: World) -> None:
    prepared(world)
    meta = world.meta(ANCHOR)
    base = git(world.rig, "rev-parse", "main")
    assert meta["work_dir"] == str(world.worktree)
    assert meta["target"] == f"lite/{ANCHOR}"
    assert meta["lite.base_commit"] == base
    assert meta["lite.artifact_dir"] == str(world.artifacts)
    assert world.meta(ROOT)["lite.anchor_id"] == ANCHOR
    assert git(world.worktree, "rev-parse", "HEAD") == base
    assert world.bead("s-prep")["status"] == "closed"
    assert world.meta("s-prep")["gc.outcome"] == "pass"
    assert world.state["drained"] == 1


def test_prepare_worktree_uses_the_parent_convoy_target_and_refuses_the_default_branch(world: World) -> None:
    state = world.state
    state["beads"][PARENT]["metadata"]["target"] = "main"
    world.save(state)
    result = world.claim_and_run("s-prep", "prepare-worktree", "prepare-worktree")
    assert result.returncode == 0
    assert world.meta("s-prep")["gc.outcome"] == "fail"
    assert "only a human merges into it" in world.bead("s-prep")["close_reason"]


def test_prepare_worktree_records_the_pack_default_budget(world: World) -> None:
    prepared(world)
    meta = world.meta(ANCHOR)
    assert meta["lite.budget.t1.attempts"] == "1" and meta["lite.budget.t1.rounds"] == "2"
    for tier in ("t2", "t3"):
        assert meta[f"lite.budget.{tier}.attempts"] == "1" and meta[f"lite.budget.{tier}.rounds"] == "1"
    assert {meta[f"lite.budget.{t}.{k}.source"] for t in ("t1", "t2", "t3") for k in ("attempts", "rounds")} == {"pack"}


def test_prepare_worktree_takes_the_budget_from_formula_vars_then_city_env(world: World) -> None:
    state = world.state
    state["beads"][ROOT]["metadata"].update({"gc.var.lite_t1_rounds": "3", "gc.var.lite_t2_attempts": " "})
    world.save(state)
    city_env = {"LITE_T1_ROUNDS": "4", "LITE_T2_ATTEMPTS": "2", "LITE_T3_ROUNDS": "5"}
    result = world.claim_and_run("s-prep", "prepare-worktree", "prepare-worktree", env=city_env)
    assert result.returncode == 0, result.stderr
    meta = world.meta(ANCHOR)
    assert (meta["lite.budget.t1.rounds"], meta["lite.budget.t1.rounds.source"]) == ("3", "var")
    assert (meta["lite.budget.t2.attempts"], meta["lite.budget.t2.attempts.source"]) == ("2", "env")
    assert (meta["lite.budget.t3.rounds"], meta["lite.budget.t3.rounds.source"]) == ("5", "env")
    assert (meta["lite.budget.t3.attempts"], meta["lite.budget.t3.attempts.source"]) == ("1", "pack")


def test_prepare_worktree_fails_an_invalid_budget_before_making_a_worktree(world: World) -> None:
    state = world.state
    state["beads"][ROOT]["metadata"]["gc.var.lite_t1_rounds"] = "30"
    world.save(state)
    result = world.claim_and_run("s-prep", "prepare-worktree", "prepare-worktree", env={"LITE_T3_ATTEMPTS": "0"})
    assert result.returncode == 0
    assert world.meta("s-prep")["gc.outcome"] == "fail"
    reason = world.bead("s-prep")["close_reason"]
    assert "formula var lite_t1_rounds is '30'" in reason
    assert "city env LITE_T3_ATTEMPTS is '0'" in reason
    assert not world.worktree.exists()
    assert not any(key.startswith("lite.budget.") for key in world.meta(ANCHOR))


def test_verify_closes_failed_when_the_checks_cannot_run(world: World) -> None:
    prepared(world)
    result = verified(world, "t1")
    assert result.returncode == 0
    assert world.meta("s-ver-t1")["gc.outcome"] == "fail"
    assert "could not read" in world.bead("s-ver-t1")["close_reason"]


def _blocked_by(world: World, *blockers: dict[str, Any]) -> None:
    state = world.state
    state["beads"][ANCHOR]["dependencies"] = [
        {"id": "st-0", "dependency_type": "parent-child", "status": "open", "metadata": {}},
        *({"dependency_type": "blocks", "metadata": {}, **b} for b in blockers),
    ]
    world.save(state)


@pytest.mark.parametrize(
    "blocker",
    [
        {"id": "st-p", "status": "closed", "metadata": {"lite.result": "landed"}},
        {"id": "st-p", "status": "closed"},
        {"id": "st-p", "status": "closed", "metadata": {"lite.result": "uncuttable"}},
        {"id": "st-p", "status": "closed", "metadata": {"lite.result": "blocked"}},
    ],
    ids=["landed", "closed-by-a-human", "closed-by-a-human-after-uncuttable", "closed-by-a-human-after-blocked"],
)
def test_prepare_worktree_proceeds_when_every_predecessor_is_done(world: World, blocker: dict[str, Any]) -> None:
    _blocked_by(world, blocker)
    prepared(world)
    assert world.meta("s-prep")["gc.outcome"] == "pass"
    assert world.worktree.exists()


@pytest.mark.parametrize(
    ("blocker", "shown"),
    [
        ({"id": "st-p", "status": "open", "metadata": {"lite.result": "uncuttable"}}, "st-p (open, lite.result=uncuttable)"),
        ({"id": "st-p", "status": "open"}, "st-p (open, lite.result=none)"),
        ({"id": "st-p", "status": "in_progress", "metadata": {"lite.result": "landed"}}, "st-p (in_progress, lite.result=landed)"),
    ],
    ids=["failed-item", "never-ran", "not-closed"],
)
def test_prepare_worktree_skips_an_item_whose_predecessor_did_not_land(
    world: World, blocker: dict[str, Any], shown: str
) -> None:
    _blocked_by(world, {"id": "st-q", "status": "closed", "metadata": {"lite.result": "landed"}}, blocker)
    result = world.claim_and_run("s-prep", "prepare-worktree", "prepare-worktree")
    assert result.returncode == 0
    assert world.meta("s-prep")["gc.outcome"] == "fail"
    reason = world.bead("s-prep")["close_reason"]
    assert reason.startswith(f"skipped: {ANCHOR} is blocked by work that did not land")
    assert shown in reason
    assert "st-q" not in reason
    assert world.meta(ANCHOR)["lite.result"] == "skipped"
    assert "work_dir" not in world.meta(ANCHOR)
    assert not world.worktree.exists()


FILE_PROTOCOL = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "protocol.file.allow", "GIT_CONFIG_VALUE_0": "always"}


def _with_submodule(world: World) -> None:
    lib = world.tmp / "lib-src"
    lib.mkdir()
    git(lib, "init", "-q", "-b", "main")
    (lib / "lib.txt").write_text("from the submodule\n")
    git(lib, "add", "-A")
    git(lib, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "lib")
    git(world.rig, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(lib), "lib")
    git(world.rig, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "add lib")


def test_prepare_worktree_checks_out_submodules(world: World) -> None:
    _with_submodule(world)
    result = world.claim_and_run("s-prep", "prepare-worktree", "prepare-worktree", env=FILE_PROTOCOL)
    assert result.returncode == 0, result.stderr
    assert world.meta("s-prep")["gc.outcome"] == "pass"
    assert (world.worktree / "lib" / "lib.txt").read_text() == "from the submodule\n"


def test_prepare_worktree_fails_when_a_submodule_cannot_be_checked_out(world: World) -> None:
    _with_submodule(world)
    missing = "0123456789abcdef0123456789abcdef01234567"
    git(world.rig, "update-index", "--cacheinfo", f"160000,{missing},lib")
    git(world.rig, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "point lib at a missing commit")
    result = world.claim_and_run("s-prep", "prepare-worktree", "prepare-worktree", env=FILE_PROTOCOL)
    assert result.returncode == 0
    assert world.meta("s-prep")["gc.outcome"] == "fail"
    assert "could not check out submodules" in world.bead("s-prep")["close_reason"]


def test_prepare_worktree_bases_on_an_existing_target(world: World) -> None:
    git(world.rig, "branch", "feature/x")
    git(world.rig, "commit", "-q", "--allow-empty", "-m", "later on main")
    state = world.state
    state["beads"][ANCHOR]["metadata"]["target"] = "feature/x"
    world.save(state)
    prepared(world)
    assert world.meta(ANCHOR)["lite.base_commit"] == git(world.rig, "rev-parse", "feature/x")


def _earlier_worktree(world: World, env: dict[str, str] | None = None) -> str:
    """Leave the worktree an earlier, failed item would leave; return its base."""
    prepared_before = world.claim_and_run("s-prep-old", "prepare-worktree", "prepare-worktree", env=env)
    assert prepared_before.returncode == 0, prepared_before.stderr
    assert world.meta("s-prep-old")["gc.outcome"] == "pass"
    return git(world.worktree, "rev-parse", "HEAD")


def _earlier_refs(world: World) -> list[str]:
    listed = git(world.rig, "for-each-ref", "--format=%(refname) %(objectname)", f"refs/lite/earlier/{ANCHOR}")
    return [line for line in listed.splitlines() if line]


def test_prepare_worktree_replaces_an_earlier_worktree_with_one_on_the_current_target(world: World) -> None:
    old_base = _earlier_worktree(world)
    git(world.rig, "commit", "-q", "--allow-empty", "-m", "landed by a sibling")
    new_base = git(world.rig, "rev-parse", "main")
    prepared(world)
    assert world.meta("s-prep")["gc.outcome"] == "pass"
    assert world.meta(ANCHOR)["lite.base_commit"] == new_base != old_base
    assert git(world.worktree, "rev-parse", "HEAD") == new_base
    assert _earlier_refs(world) == []
    listed = git(world.rig, "worktree", "list", "--porcelain")
    assert listed.count(f"worktree {world.worktree}\n") == 1


def test_prepare_worktree_keeps_the_unlanded_commits_of_an_earlier_worktree(world: World) -> None:
    _earlier_worktree(world)
    (world.worktree / "src" / "app.txt").write_text("half fixed\n")
    git(world.worktree, "commit", "-q", "-am", "failed attempt")
    unlanded = git(world.worktree, "rev-parse", "HEAD")
    prepared(world)
    assert world.meta("s-prep")["gc.outcome"] == "pass"
    assert git(world.worktree, "rev-parse", "HEAD") == git(world.rig, "rev-parse", "main")
    refs = _earlier_refs(world)
    assert len(refs) == 1 and refs[0].endswith(f" {unlanded}")


def test_prepare_worktree_refuses_an_earlier_worktree_with_uncommitted_changes(world: World) -> None:
    old_base = _earlier_worktree(world)
    (world.worktree / "notes.txt").write_text("someone's work\n")
    result = world.claim_and_run("s-prep", "prepare-worktree", "prepare-worktree")
    assert result.returncode == 0
    assert world.meta("s-prep")["gc.outcome"] == "fail"
    assert "uncommitted changes" in world.bead("s-prep")["close_reason"]
    assert (world.worktree / "notes.txt").read_text() == "someone's work\n"
    assert git(world.worktree, "rev-parse", "HEAD") == old_base


def test_prepare_worktree_replaces_an_earlier_worktree_with_submodules(world: World) -> None:
    _with_submodule(world)
    _earlier_worktree(world, env=FILE_PROTOCOL)
    assert (world.worktree / "lib" / "lib.txt").is_file()
    git(world.rig, "commit", "-q", "--allow-empty", "-m", "landed by a sibling")
    result = world.claim_and_run("s-prep", "prepare-worktree", "prepare-worktree", env=FILE_PROTOCOL)
    assert result.returncode == 0, result.stderr
    assert world.meta("s-prep")["gc.outcome"] == "pass", world.bead("s-prep").get("close_reason")
    assert git(world.worktree, "rev-parse", "HEAD") == git(world.rig, "rev-parse", "main")
    assert (world.worktree / "lib" / "lib.txt").read_text() == "from the submodule\n"


def test_prepare_worktree_refuses_a_directory_that_is_not_a_worktree_of_the_rig(world: World) -> None:
    world.worktree.mkdir(parents=True)
    (world.worktree / "keep.txt").write_text("not ours\n")
    result = world.claim_and_run("s-prep", "prepare-worktree", "prepare-worktree")
    assert result.returncode == 0
    assert world.meta("s-prep")["gc.outcome"] == "fail"
    assert "is not a worktree of" in world.bead("s-prep")["close_reason"]
    assert (world.worktree / "keep.txt").read_text() == "not ours\n"


# --- claim -------------------------------------------------------------------------


def test_claim_prints_the_step_and_records_it(world: World) -> None:
    world.add_step("s-x", "verify", "t1")
    result = world.run("claim")
    assert result.returncode == 0
    assert "Claimed step s-x" in result.stdout and "Run `gc superpowers-lite verify`" in result.stdout
    claims = world.city / ".gc" / "runtime" / "superpowers-lite" / "claims" / f"{ME}.json"
    assert json.loads(claims.read_text()) == {"bead_id": "s-x"}


def test_claim_with_no_work_says_drained(world: World) -> None:
    result = world.run("claim")
    assert result.returncode == 0 and "you are drained" in result.stdout


def test_claim_releases_a_drain_item_root_instead_of_working_it(world: World) -> None:
    state = world.state
    state["beads"]["wf-root"] = {"id": "wf-root", "status": "open", "title": "root", "description": "", "assignee": "", "metadata": {"gc.kind": "workflow"}}
    state["claim_queue"] = ["wf-root"]
    world.save(state)
    result = world.run("claim")
    assert result.returncode == 0 and "drain item root" in result.stdout
    root = world.bead("wf-root")
    assert root["assignee"] == "" and root["status"] != "closed"
    assert root["metadata"] == {"gc.kind": "workflow"}
    assert world.state["drained"] == 1


def test_claim_refuses_a_bead_routed_elsewhere(world: World) -> None:
    world.add_step("s-x", "verify", "t1")
    state = world.state
    state["beads"]["s-x"]["metadata"]["gc.routed_to"] = "other.agent"
    world.save(state)
    result = world.run("claim", env={"GC_TEMPLATE": "st/superpowers-lite.card-reviewer-t1"})
    assert result.returncode == 1 and "routed to other.agent" in result.stderr


def _in_item_scope(world: World, bead_id: str, *, on_fail: str = "abort_scope") -> None:
    state = world.state
    state["beads"][bead_id]["metadata"] |= {"gc.scope_ref": "item", "gc.scope_role": "member", "gc.on_fail": on_fail}
    world.save(state)


def _sibling(world: World, bead_id: str, outcome: str, *, root: str = ROOT, status: str = "closed") -> None:
    state = world.state
    state["beads"][bead_id] = {
        "id": bead_id, "status": status, "title": f"sibling {outcome}", "description": "", "assignee": "",
        "metadata": {"gc.root_bead_id": root, "gc.scope_ref": "item", "gc.on_fail": "abort_scope", "gc.outcome": outcome},
    }
    world.save(state)


def test_claim_closes_a_step_failed_when_an_earlier_step_of_its_item_failed(world: World) -> None:
    world.add_step("s-att", "attempt", "t1")
    _in_item_scope(world, "s-att")
    _sibling(world, "s-cut", "fail")
    result = world.run("claim")
    assert result.returncode == 0, result.stderr
    assert "Exit now" in result.stdout
    step = world.bead("s-att")
    assert step["status"] == "closed"
    assert step["metadata"]["gc.outcome"] == "fail"
    assert step["close_reason"] == "skipped: an earlier step of this item failed: s-cut (sibling fail)"
    claims = world.city / ".gc" / "runtime" / "superpowers-lite" / "claims" / f"{ME}.json"
    assert not claims.exists()
    assert world.state["drained"] == 1


@pytest.mark.parametrize(
    ("sibling", "outcome", "root", "status", "on_fail"),
    [
        ("s-cut", "pass", ROOT, "closed", "abort_scope"),
        ("s-cut", "fail", "st-wf-other", "closed", "abort_scope"),
        ("s-cut", "fail", ROOT, "in_progress", "abort_scope"),
        ("s-cut", "fail", ROOT, "closed", ""),
    ],
    ids=["sibling-passed", "failure-in-another-item", "sibling-not-closed", "step-outside-an-abort-scope"],
)
def test_claim_works_the_step_when_no_earlier_step_of_its_item_failed(
    world: World, sibling: str, outcome: str, root: str, status: str, on_fail: str
) -> None:
    world.add_step("s-att", "attempt", "t1")
    _in_item_scope(world, "s-att", on_fail=on_fail)
    _sibling(world, sibling, outcome, root=root, status=status)
    result = world.run("claim")
    assert result.returncode == 0, result.stderr
    assert "Claimed step s-att" in result.stdout
    assert world.bead("s-att")["status"] != "closed"


def test_commands_refuse_a_step_of_another_kind(world: World) -> None:
    result = world.claim_and_run("s-x", "land", "verify")
    assert result.returncode == 1
    assert "is a 'land' step; this command handles 'verify' steps" in result.stderr


def test_commands_need_a_claim(world: World) -> None:
    result = world.run("verify")
    assert result.returncode == 1 and "run `gc superpowers-lite claim` first" in result.stderr


def test_missing_environment_is_refused(world: World) -> None:
    result = world.run("claim", env={"GC_RIG_ROOT": ""})
    assert result.returncode == 1 and "missing environment: GC_RIG_ROOT" in result.stderr


# --- cut-card ----------------------------------------------------------------------


def test_cut_card_start_prints_the_bead_and_template(world: World) -> None:
    prepared(world)
    result = world.claim_and_run("s-cut", "cut-card", "cut-card-start")
    assert result.returncode == 0, result.stderr
    assert "fix the app" in result.stdout and "It prints broken." in result.stdout
    assert str(world.artifacts / "drafts" / "1.md") in result.stdout
    assert 'id = "st-1"' in result.stdout
    assert "Example card, from another project" in result.stdout and 'id = "ex-41"' in result.stdout


def test_cut_card_finish_lists_every_error_and_keeps_the_step_open(world: World) -> None:
    prepared(world)
    world.draft().write_text(CARD.replace('kind = "bugfix"', 'kind = "nope"').replace("## Goal", "## Goals"))
    result = world.claim_and_run("s-cut", "cut-card", "cut-card-finish")
    assert result.returncode == 1
    assert "'kind' must be one of" in result.stderr and "missing section '## Goal'" in result.stderr
    assert world.bead("s-cut")["status"] == "in_progress"


def test_cut_card_finish_refuses_a_card_for_another_bead(world: World) -> None:
    prepared(world)
    world.draft().write_text(CARD.replace('id = "st-1"', 'id = "st-9"'))
    result = world.claim_and_run("s-cut", "cut-card", "cut-card-finish")
    assert result.returncode == 1 and "must be st-1" in result.stderr


def test_cut_card_finish_seals_the_card_with_the_kind_checklist(world: World) -> None:
    sealed(world)
    text = (world.card_dir() / "card.md").read_text()
    checklist = (PACK / "assets" / "kinds" / "bugfix.md").read_text().strip()
    assert text.rstrip().endswith(checklist)
    assert world.meta(ANCHOR)["lite.kind"] == "bugfix"
    assert world.meta("s-cut")["gc.outcome"] == "pass"


def test_cut_card_finish_refuses_a_solution_in_steps(world: World) -> None:
    prepared(world)
    world.draft().write_text(CARD.replace("## Steps\n", "## Steps\n\n```\nnew code\n```\n"))
    result = world.claim_and_run("s-cut", "cut-card", "cut-card-finish")
    assert result.returncode == 1 and "'## Steps' holds a code block" in result.stderr
    assert world.bead("s-cut")["status"] == "in_progress"


def _card_quoting(world: World, code: str) -> None:
    world.draft().write_text(CARD.replace("## Context\n", f"## Context\n\n```\n{code}\n```\n"))


def test_cut_card_finish_refuses_context_code_not_in_the_repository(world: World) -> None:
    prepared(world)
    _card_quoting(world, "made up line")
    result = world.claim_and_run("s-cut", "cut-card", "cut-card-finish")
    assert result.returncode == 1 and "must quote the repository exactly" in result.stderr
    assert world.bead("s-cut")["status"] == "in_progress"


def test_cut_card_finish_accepts_context_code_from_the_repository(world: World) -> None:
    prepared(world)
    tracked = next(path for path in world.worktree.iterdir() if path.is_file())
    line = next(text for text in tracked.read_text().splitlines() if text.strip())
    _card_quoting(world, line)
    result = world.claim_and_run("s-cut", "cut-card", "cut-card-finish")
    assert result.returncode == 0, result.stderr


def test_cut_card_finish_refuses_a_worktree_the_cutter_changed(world: World) -> None:
    prepared(world)
    (world.worktree / "written_by_the_cutter.txt").write_text("made up line\n")
    _card_quoting(world, "made up line")
    result = world.claim_and_run("s-cut", "cut-card", "cut-card-finish")
    assert result.returncode == 1 and "the cutter must change nothing" in result.stderr


def test_cut_card_blocked_fails_the_item(world: World) -> None:
    prepared(world)
    result = world.claim_and_run("s-cut", "cut-card", "cut-card-finish", "--blocked", "the bead names no bug")
    assert result.returncode == 0
    assert world.meta("s-cut")["gc.outcome"] == "fail"
    assert world.meta(ANCHOR)["lite.result"] == "uncuttable"


def without_baseline(card: str) -> str:
    return card.split("\n## Baseline\n", 1)[0] + "\n"


def sealed_without_baseline(card: str) -> str:
    """Drop the Baseline section from a sealed card, keeping the Checklist after it."""
    head, _, rest = card.partition("\n## Baseline\n")
    _, _, tail = rest.partition("\n## ")
    return f"{head}\n## {tail}"


def test_cut_card_finish_refuses_a_command_that_fails_at_head_without_a_baseline_line(world: World) -> None:
    prepared(world)
    world.draft().write_text(without_baseline(CARD))
    result = world.claim_and_run("s-cut", "cut-card", "cut-card-finish")
    assert result.returncode == 1
    assert "card 1: done_when at HEAD" in result.stderr
    assert "fails at the base and '## Baseline' does not say why" in result.stderr
    assert "exit 1: grep -q fixed src/app.txt" in result.stderr
    assert world.bead("s-cut")["status"] == "in_progress"
    assert not (world.card_dir() / "card.md").exists()


def test_cut_card_finish_refuses_a_baseline_line_for_a_command_that_passes_at_head(world: World) -> None:
    prepared(world)
    world.draft().write_text(with_done_when("grep -q broken src/app.txt"))
    result = world.claim_and_run("s-cut", "cut-card", "cut-card-finish")
    assert result.returncode == 1
    assert "passes there, so it proves nothing" in result.stderr and "grep -q broken src/app.txt" in result.stderr
    assert world.bead("s-cut")["status"] == "in_progress"


def test_cut_card_finish_accepts_a_command_that_passes_at_head_with_no_baseline(world: World) -> None:
    prepared(world)
    world.draft().write_text(without_baseline(with_done_when("test -f src/app.txt")))
    result = world.claim_and_run("s-cut", "cut-card", "cut-card-finish")
    assert result.returncode == 0, result.stderr
    assert world.meta("s-cut")["gc.outcome"] == "pass"


def test_cut_card_finish_refuses_a_baseline_line_naming_no_done_when_command(world: World) -> None:
    prepared(world)
    world.draft().write_text(CARD + "- `make test`: the target is new.\n")
    result = world.claim_and_run("s-cut", "cut-card", "cut-card-finish")
    assert result.returncode == 1
    assert "with a command exactly as in done_when" in result.stderr


def test_cut_card_finish_waits_for_a_slow_base_run_and_a_second_call_attaches(world: World) -> None:
    prepared(world)
    world.draft().write_text(slow_card(world, ""))
    first = world.claim_and_run("s-cut", "cut-card", "cut-card-finish", env=SHORT_WAIT)
    assert first.returncode == 0, first.stderr
    assert "running at the base" in first.stdout and "cut-card-finish` again" in first.stdout
    assert world.bead("s-cut")["status"] == "in_progress"
    second = world.run("cut-card-finish")
    assert second.returncode == 0, second.stderr
    assert world.meta("s-cut")["gc.outcome"] == "pass"
    assert runs(world) == 1


def test_a_slow_base_run_that_leaves_output_does_not_fail_the_quote_check(world: World) -> None:
    prepared(world)
    world.draft().write_text(slow_card(world, "touch residue.txt && "))
    first = world.claim_and_run("s-cut", "cut-card", "cut-card-finish", env=SHORT_WAIT)
    assert "running at the base" in first.stdout, first.stderr
    attached = world.run("cut-card-finish", env=SHORT_WAIT)
    assert attached.returncode == 0 and "running at the base" in attached.stdout, attached.stderr
    for _ in range(100):
        if (world.card_dir() / "base" / "result.json").exists():
            break
        subprocess.run(["sleep", "0.1"], check=True)
    finished = world.run("cut-card-finish")
    assert finished.returncode == 0, finished.stderr
    assert world.meta("s-cut")["gc.outcome"] == "pass"
    assert not (world.worktree / "residue.txt").exists()


def test_the_base_run_leaves_the_worktree_as_it_found_it(world: World) -> None:
    sealed(world, with_done_when("touch residue.txt && grep -q fixed src/app.txt"))
    assert not (world.worktree / "residue.txt").exists()
    assert git(world.worktree, "status", "--porcelain") == ""


def test_cut_card_finish_checks_only_the_first_card_at_head(world: World) -> None:
    prepared(world)
    world.draft(1).write_text(CARD)
    world.draft(2).write_text(without_baseline(CARD_2))
    result = world.claim_and_run("s-cut", "cut-card", "cut-card-finish")
    assert result.returncode == 0, result.stderr


def test_a_later_card_failing_at_its_base_stops_at_a_card_gate_without_an_executor(world: World) -> None:
    prepared(world)
    world.draft(1).write_text(CARD)
    world.draft(2).write_text(without_baseline(CARD_2))
    assert world.claim_and_run("s-cut", "cut-card", "cut-card-finish").returncode == 0
    commit = pass_first_card(world)
    started = world.claim_and_run("s-att-c2", "attempt", "attempt-start", tier="t1")
    assert started.returncode == 0, started.stderr
    assert f"done_when at its base {commit[:12]}" in started.stdout
    assert "Lite closed this attempt for you" in started.stdout
    assert world.meta("s-att-c2")["lite.attempt_status"] == "blocked"
    report = (world.card_dir(2) / "attempts" / "t1" / "report.md").read_text()
    assert 'blocker = "card"' in report and "grep -q polished src/app.txt" in report
    assert "lite.card.2.attempt.t1.finished_at" in world.meta(ANCHOR)
    verdict = verified(world, "t1", name="s-ver-c2")
    assert verdict.returncode == 0, verdict.stderr
    assert output(world, "s-ver-c2") == nxt("t1", gate="card")
    assert world.meta("s-ver-c2")["gc.outcome"] == "pass"
    anchor = world.meta(ANCHOR)
    assert (anchor["lite.gate"], anchor["lite.gate_card"], anchor["lite.blocked_at"]) == ("card", "2", "t1")
    assert "lite.result" not in anchor and "lite.blocked_on" not in anchor
    assert "grep -q polished src/app.txt" in anchor["lite.blocked_reason"]
    mail = world.state["mail"]
    assert len(mail) == 1 and mail[0]["subject"] == "card gate: st-1"
    assert "no stronger tier was tried" in mail[0]["body"]
    assert str(world.card_dir(2) / "card.md") in mail[0]["body"]


def test_a_later_card_cut_before_baselines_existed_gets_no_base_check(world: World) -> None:
    prepared(world)
    world.draft(1).write_text(CARD)
    world.draft(2).write_text(without_baseline(CARD_2))
    assert world.claim_and_run("s-cut", "cut-card", "cut-card-finish").returncode == 0
    assert world.meta(ANCHOR)["lite.base_checked"] == "true"
    state = world.state
    del state["beads"][ANCHOR]["metadata"]["lite.base_checked"]
    world.save(state)
    pass_first_card(world)
    started = world.claim_and_run("s-att-c2", "attempt", "attempt-start", tier="t1")
    assert started.returncode == 0, started.stderr
    assert "Lite closed this attempt" not in started.stdout
    assert world.meta("s-att-c2")["lite.attempt_started"] == "true"
    assert not (world.card_dir(2) / "base").exists()


def test_a_later_card_explained_by_its_baseline_starts_for_the_executor(world: World) -> None:
    sealed_two(world)
    pass_first_card(world)
    started = world.claim_and_run("s-att-c2", "attempt", "attempt-start", tier="t1")
    assert started.returncode == 0, started.stderr
    assert "Lite closed this attempt" not in started.stdout
    assert world.meta("s-att-c2")["lite.attempt_started"] == "true"
    assert (world.card_dir(2) / "base" / "result.json").exists()


def with_shared_check(card: str, test_command: str, shared: str) -> str:
    """``card`` with ``shared`` (a slow regression check every card runs) before its own test command."""
    return card.replace(f'done_when = ["{test_command}"]', f"done_when = [{json.dumps(shared)}, \"{test_command}\"]")


def test_a_later_card_does_not_rerun_at_its_base_what_the_last_review_saw_pass_there(world: World) -> None:
    shared = f"echo ran >> {world.tmp / 'shared_runs'}"
    prepared(world)
    world.draft(1).write_text(with_shared_check(CARD, "grep -q fixed src/app.txt", shared))
    world.draft(2).write_text(with_shared_check(CARD_2, "grep -q polished src/app.txt", shared))
    assert world.claim_and_run("s-cut", "cut-card", "cut-card-finish").returncode == 0
    counted = lambda: len((world.tmp / "shared_runs").read_text().splitlines())  # noqa: E731
    assert counted() == 1  # card 1's base
    commit = pass_first_card(world)
    assert counted() == 2  # card 1's review, at the commit card 2 starts from
    started = world.claim_and_run("s-att-c2", "attempt", "attempt-start", tier="t1")
    assert started.returncode == 0, started.stderr
    assert "Lite closed this attempt" not in started.stdout
    assert counted() == 2
    base_run = json.loads((world.card_dir(2) / "base" / "result.json").read_text())
    assert base_run["head"] == commit and base_run["commands"] == ["grep -q polished src/app.txt"]


def test_a_remembered_pass_is_judged_against_the_baseline_like_a_run(world: World) -> None:
    shared = f"echo ran >> {world.tmp / 'shared_runs'}"
    prepared(world)
    world.draft(1).write_text(with_shared_check(CARD, "grep -q fixed src/app.txt", shared))
    claims_failure = with_shared_check(CARD_2, "grep -q polished src/app.txt", shared) + f"- `{shared}`: it is new.\n"
    world.draft(2).write_text(claims_failure)
    assert world.claim_and_run("s-cut", "cut-card", "cut-card-finish").returncode == 0
    pass_first_card(world)
    started = world.claim_and_run("s-att-c2", "attempt", "attempt-start", tier="t1")
    assert started.returncode == 0, started.stderr
    assert "Lite closed this attempt" in started.stdout
    assert "passes there, so it proves nothing" in started.stdout


def test_record_proven_keeps_only_passes_and_reads_them_back_for_that_commit(world: World) -> None:
    env = load_env({"GC_CITY": str(world.city), "GC_RIG": "st", "GC_RIG_ROOT": str(world.rig),
                    "GC_PACK_DIR": str(PACK), "GC_SESSION_ID": ME})
    assert isinstance(env, Ok)
    ctx = commands.Ctx(env.value, Gc(str(FAKE_GC), {}, "st"))
    commands._record_proven(ctx, "c0ffee", (
        checks.CommandOutcome("make test", 0, "ok"),
        checks.CommandOutcome("make lint", 1, "bad"),
    ))
    remembered = commands._proven_pass(ctx, "c0ffee", "make test")
    assert remembered is not None and remembered.passed and remembered.output.endswith("ok")
    assert commands._proven_pass(ctx, "c0ffee", "make lint") is None
    assert commands._proven_pass(ctx, "beef", "make test") is None


def card_blocked(world: World) -> None:
    """Run t1 to a card blocker, which opens the card gate before revision 2."""
    sealed(world)
    assert world.claim_and_run("s-att-t1", "attempt", "attempt-start", tier="t1").returncode == 0
    finished = world.run("attempt-finish", "--blocker", "card", "--blocked", "done_when cannot pass")
    assert finished.returncode == 0, finished.stderr
    assert verified(world, "t1").returncode == 0


def repaired(world: World, repair: Callable[[str], str] = lambda card: card, revision: int = 2) -> None:
    """Stand in for resume: apply ``repair`` to the sealed card and move the card to ``revision``."""
    path = world.card_dir() / "card.md"
    path.write_text(repair(path.read_text()))
    state = world.state
    state["beads"][ANCHOR]["metadata"]["lite.revision"] = str(revision)
    world.save(state)


def test_an_attempt_on_a_repaired_card_is_keyed_by_its_revision_after_a_passing_base_check(world: World) -> None:
    card_blocked(world)
    repaired(world)
    started = world.claim_and_run("s-att-v2", "attempt", "attempt-start", tier="t1")
    assert started.returncode == 0, started.stderr
    assert started.stdout.startswith("Attempt V2.T1 for st-1.")
    assert "Lite closed this attempt" not in started.stdout
    assert (world.card_dir() / "base.v2" / "result.json").exists()
    assert world.meta("s-att-v2")["lite.revision"] == "2"
    assert "lite.attempt.v2.t1.started_at" in world.meta(ANCHOR)
    (world.worktree / "src" / "app.txt").write_text("fixed\n")
    assert world.run("attempt-finish", "--subject", "change the app", "--summary", "v2 change").returncode == 0
    assert (world.card_dir() / "attempts" / "v2.t1" / "report.md").exists()
    assert (world.card_dir() / "attempts" / "t1" / "report.md").exists()
    checked = verified(world, "t1", name="s-ver-v2")
    assert "Every check passed" in checked.stdout, checked.stdout + checked.stderr
    assert world.meta("s-ver-v2")["lite.revision"] == "2"
    approved = world.run("verdict", "approve")
    assert approved.returncode == 0, approved.stderr
    assert output(world, "s-ver-v2") == nxt("land")
    assert world.meta(ANCHOR)["lite.passed_tier"] == "t1"


def test_a_repaired_card_failing_at_its_base_opens_the_next_card_gate_without_an_executor(world: World) -> None:
    card_blocked(world)
    repaired(world, sealed_without_baseline)
    started = world.claim_and_run("s-att-v2", "attempt", "attempt-start", tier="t1")
    assert started.returncode == 0, started.stderr
    assert "Lite closed this attempt for you" in started.stdout
    report = (world.card_dir() / "attempts" / "v2.t1" / "report.md").read_text()
    assert 'blocker = "card"' in report
    checked = verified(world, "t1", name="s-ver-v2")
    assert checked.returncode == 0, checked.stderr
    assert "next: a human card gate before v3.t1" in checked.stdout
    assert output(world, "s-ver-v2") == nxt("t1", gate="card")
    assert world.meta(ANCHOR)["lite.blocked_at"] == "v2.t1"


def test_only_the_first_attempt_of_a_revision_gets_the_base_check(world: World) -> None:
    card_blocked(world)
    repaired(world)
    state = world.state
    state["beads"][ANCHOR]["metadata"]["lite.last_rejected"] = "v2.t1"
    world.save(state)
    started = world.claim_and_run("s-att-v2t2", "attempt", "attempt-start", tier="t2")
    assert started.returncode == 0, started.stderr
    assert started.stdout.startswith("Attempt V2.T2 for st-1.")
    assert not (world.card_dir() / "base.v2").exists()


def test_a_step_keeps_the_revision_it_started_on(world: World) -> None:
    card_blocked(world)
    repaired(world)
    assert world.claim_and_run("s-att-v2", "attempt", "attempt-start", tier="t1").returncode == 0
    state = world.state
    state["beads"][ANCHOR]["metadata"]["lite.revision"] = "3"
    world.save(state)
    again = world.run("attempt-start")
    assert again.returncode == 0, again.stderr
    assert "Attempt V2.T1 for st-1." in again.stdout


@pytest.mark.parametrize("bad", ["0", "x", "-1"])
def test_an_invalid_card_revision_is_refused(world: World, bad: str) -> None:
    card_blocked(world)
    repaired(world)
    state = world.state
    state["beads"][ANCHOR]["metadata"]["lite.revision"] = bad
    world.save(state)
    started = world.claim_and_run("s-att-v2", "attempt", "attempt-start", tier="t1")
    assert started.returncode == 1 and "no valid card revision" in started.stderr


# --- attempts, verify and verdict --------------------------------------------------


def test_a_restarted_session_resumes_the_attempt_without_a_reset(world: World) -> None:
    sealed(world)
    first = world.claim_and_run("s-att-t1", "attempt", "attempt-start", tier="t1")
    assert first.returncode == 0, first.stderr
    assert "already started" not in first.stdout
    assert world.meta("s-att-t1")["lite.attempt_started"] == "true"
    (world.worktree / "src" / "app.txt").write_text("half done\n")
    again = world.run("attempt-start")
    assert again.returncode == 0, again.stderr
    assert "already started by a session that was restarted" in again.stdout
    assert (world.worktree / "src" / "app.txt").read_text() == "half done\n"


def test_run_reports_the_exit_status_and_output_from_the_worktree(world: World) -> None:
    sealed(world)
    world.claim_and_run("s-att-t1", "attempt", "attempt-start", tier="t1")
    failed = world.run("run", "pwd && exit 3")
    assert failed.returncode == 0, failed.stderr
    assert failed.stdout.startswith("Exit 3 (failed): pwd && exit 3")
    assert str(world.worktree) in failed.stdout
    passed = world.run("run", "echo fine")
    assert passed.stdout.startswith("Exit 0 (passed): echo fine") and "fine" in passed.stdout


def test_run_attaches_to_a_running_command_and_reports_it_once(world: World) -> None:
    sealed(world)
    world.claim_and_run("s-att-t1", "attempt", "attempt-start", tier="t1")
    counter = world.tmp / "run_count"
    command = f"sleep 2 && echo ran >> {counter} && echo done"
    first = world.run("run", command, env=SHORT_WAIT)
    assert first.returncode == 0, first.stderr
    assert first.stdout.startswith("Still running") and "Do not end your turn" in first.stdout
    second = world.run("run", command)
    assert second.stdout.startswith("Exit 0 (passed)") and "done" in second.stdout
    assert counter.read_text().splitlines() == ["ran"]
    world.run("run", command)
    assert counter.read_text().splitlines() == ["ran", "ran"]


def test_run_needs_a_claimed_attempt_and_a_command(world: World) -> None:
    sealed(world)
    unclaimed = world.run("run", "true")
    assert unclaimed.returncode == 1
    world.claim_and_run("s-att-t1", "attempt", "attempt-start", tier="t1")
    empty = world.run("run", "  ")
    assert empty.returncode == 1 and "run needs a command" in empty.stderr


def test_long_run_needs_no_claim_and_runs_in_the_given_directory(world: World) -> None:
    failed = world.run("long-run", "--dir", str(world.rig), "pwd && exit 3")
    assert failed.returncode == 0, failed.stderr
    assert failed.stdout.startswith("Exit 3 (failed): pwd && exit 3")
    assert str(world.rig) in failed.stdout
    passed = world.run("long-run", "--dir", str(world.rig), "echo fine")
    assert passed.stdout.startswith("Exit 0 (passed): echo fine") and "fine" in passed.stdout


def test_long_run_attaches_across_sessions_and_reports_once(world: World) -> None:
    counter = world.tmp / "long_count"
    command = f"sleep 2 && echo ran >> {counter} && echo done"
    first = world.run("long-run", "--dir", str(world.rig), command, env={**SHORT_WAIT, "GC_SESSION_ID": "first"})
    assert first.returncode == 0, first.stderr
    assert first.stdout.startswith("Still running") and "Do not end your turn" in first.stdout
    second = world.run("long-run", "--dir", str(world.rig), command, env={"GC_SESSION_ID": "restarted"})
    assert second.stdout.startswith("Exit 0 (passed)") and "done" in second.stdout
    assert counter.read_text().splitlines() == ["ran"]
    world.run("long-run", "--dir", str(world.rig), command)
    assert counter.read_text().splitlines() == ["ran", "ran"]


def test_long_run_keeps_runs_in_different_directories_apart(world: World) -> None:
    other = world.tmp / "elsewhere"
    other.mkdir()
    here = world.run("long-run", "--dir", str(world.rig), "pwd")
    there = world.run("long-run", "--dir", str(other), "pwd")
    assert str(world.rig) in here.stdout and str(other) in there.stdout


def test_long_run_needs_a_command_and_a_directory(world: World) -> None:
    empty = world.run("long-run", "--dir", str(world.rig), "  ")
    assert empty.returncode == 1 and "long-run needs a command" in empty.stderr
    missing = world.run("long-run", "--dir", str(world.tmp / "nowhere"), "true")
    assert missing.returncode == 1 and "not a directory" in missing.stderr


def test_attempt_finish_commits_and_reports(world: World) -> None:
    sealed(world)
    attempted(world, "t1", "fixed\n")
    base = world.meta(ANCHOR)["lite.base_commit"]
    head = git(world.worktree, "rev-parse", "HEAD")
    assert head != base
    assert git(world.worktree, "log", "-1", "--format=%s") == "make the t1 change"
    assert attempt_trailer(world.worktree) == "t1"
    report = (world.card_dir() / "attempts" / "t1" / "report.md").read_text()
    assert 'status = "done"' in report and f'commit = "{head}"' in report
    assert world.meta("s-att-t1")["lite.attempt_status"] == "done"


def test_attempt_commit_uses_the_executors_subject_and_carries_the_trailers(world: World) -> None:
    sealed(world)
    assert world.claim_and_run("s-att", "attempt", "attempt-start", tier="t1").returncode == 0
    (world.worktree / "src" / "app.txt").write_text("fixed\n")
    summary = "Added the fix. " + "x" * 100 + "\nsecond line"
    finished = world.run("attempt-finish", "--subject", "  fix the app text  ", "--summary", summary)
    assert finished.returncode == 0, finished.stderr
    assert git(world.worktree, "log", "-1", "--format=%s") == "fix the app text"
    assert summary in git(world.worktree, "log", "-1", "--format=%b")
    assert git(world.worktree, "log", "-1", "--format=%(trailers:key=Bead,valueonly)") == ANCHOR
    assert attempt_trailer(world.worktree) == "t1"
    last_paragraph = git(world.worktree, "log", "-1", "--format=%B").split("\n\n")[-1]
    assert last_paragraph.splitlines() == [f"Bead: {ANCHOR}", "Lite-Attempt: t1"]


def test_attempt_message_puts_the_trailers_together_last() -> None:
    message = commands._attempt_message("st-1", "2/3 t1.2", "add the parser", "Added it.\n\nMore.")
    assert message == "add the parser\n\nAdded it.\n\nMore.\n\nBead: st-1\nLite-Attempt: 2/3 t1.2\n"


@pytest.mark.parametrize(
    ("subject", "reason"),
    [
        ("", "must not be empty"),
        ("   ", "must not be empty"),
        ("add one\nadd two", "one line"),
        ("x" * 73, "73 characters"),
        ("add the parser.", "period"),
    ],
)
def test_check_subject_refuses_what_no_convention_takes(subject: str, reason: str) -> None:
    checked = commands._check_subject(subject)
    assert isinstance(checked, Err) and reason in checked.error


def test_attempt_message_puts_co_authors_after_the_lite_trailers() -> None:
    message = commands._attempt_message("st-1", "t1", "add it", "Added it.", ("A B <a@b.c>", "C <c@d.e>"))
    assert message.endswith("\n\nBead: st-1\nLite-Attempt: t1\nCo-Authored-By: A B <a@b.c>\nCo-Authored-By: C <c@d.e>\n")


def test_attempt_finish_writes_co_authors_as_trailers(world: World) -> None:
    sealed(world)
    assert world.claim_and_run("s-att", "attempt", "attempt-start", tier="t1").returncode == 0
    (world.worktree / "src" / "app.txt").write_text("fixed\n")
    finished = world.run(
        "attempt-finish", "--subject", "fix the app text", "--summary", "Fixed it.",
        "--co-author", " Model One <noreply@one.example> ", "--co-author", "Two <t@two.example>",
    )
    assert finished.returncode == 0, finished.stderr
    trailers = git(world.worktree, "log", "-1", "--format=%(trailers:key=Co-Authored-By,valueonly)")
    assert trailers.splitlines() == ["Model One <noreply@one.example>", "Two <t@two.example>"]
    assert git(world.worktree, "log", "-1", "--format=%(trailers:key=Bead,valueonly)") == ANCHOR
    assert attempt_trailer(world.worktree) == "t1"


@pytest.mark.parametrize("co_author", ["", "Model One", "<a@b.c>", "Model <not-an-email>", "A <a@b.c>\nB <b@c.d>"])
def test_check_co_authors_refuses_what_is_not_one_name_and_email(co_author: str) -> None:
    checked = commands._check_co_authors((co_author,))
    assert isinstance(checked, Err) and "Name <email>" in checked.error


@pytest.mark.parametrize(
    "summary",
    [
        "Fixed it.\nCo-Authored-By: Model <m@x.y>",
        "Fixed it.\n\nco-authored-by: Model <m@x.y>",
        "Fixed it.\nBead: st-1",
        "Fixed it.\n  Signed-off-by: A <a@b.c>",
        "Lite-Attempt: t1",
    ],
)
def test_check_summary_refuses_trailer_lines(summary: str) -> None:
    checked = commands._check_summary(summary)
    assert isinstance(checked, Err) and "--co-author" in checked.error


def test_check_summary_takes_prose_that_mentions_trailers() -> None:
    text = "Kept the Bead: trailer rule. Note: the Co-Authored-By line is the reviewer's concern."
    assert commands._check_summary(f"  {text}  ") == Ok(text)


def test_attempt_finish_refuses_trailers_in_the_summary_and_commits_nothing(world: World) -> None:
    sealed(world)
    assert world.claim_and_run("s-att", "attempt", "attempt-start", tier="t1").returncode == 0
    (world.worktree / "src" / "app.txt").write_text("fixed\n")
    head = git(world.worktree, "rev-parse", "HEAD")
    refused = world.run("attempt-finish", "--subject", "fix the app", "--summary", "Fixed.\nCo-Authored-By: M <m@x.y>")
    assert refused.returncode == 1 and "--co-author" in refused.stderr
    assert git(world.worktree, "rev-parse", "HEAD") == head
    assert not (world.card_dir() / "attempts" / "t1" / "report.md").exists()


def test_attempt_finish_refuses_a_co_author_on_a_blocked_attempt(world: World) -> None:
    sealed(world)
    world.claim_and_run("s-att-t1", "attempt", "attempt-start", tier="t1")
    refused = world.run("attempt-finish", "--blocker", "work", "--blocked", "stuck", "--co-author", "M <m@x.y>")
    assert refused.returncode == 1 and "--co-author" in refused.stderr


def test_check_subject_takes_72_characters_stripped() -> None:
    assert commands._check_subject(" " + "x" * 72 + " ") == Ok("x" * 72)


def test_attempt_finish_refuses_a_bad_subject_and_commits_nothing(world: World) -> None:
    sealed(world)
    assert world.claim_and_run("s-att", "attempt", "attempt-start", tier="t1").returncode == 0
    (world.worktree / "src" / "app.txt").write_text("fixed\n")
    head = git(world.worktree, "rev-parse", "HEAD")
    refused = world.run("attempt-finish", "--subject", "fix the app.", "--summary", "fixed")
    assert refused.returncode == 1 and "period" in refused.stderr + refused.stdout
    assert git(world.worktree, "rev-parse", "HEAD") == head
    assert not (world.card_dir() / "attempts" / "t1" / "report.md").exists()


def test_attempt_finish_pairs_subject_with_summary_only(world: World) -> None:
    sealed(world)
    world.claim_and_run("s-att-t1", "attempt", "attempt-start", tier="t1")
    missing = world.run("attempt-finish", "--summary", "fixed")
    assert missing.returncode == 1 and "--subject" in missing.stderr + missing.stdout
    stray = world.run("attempt-finish", "--subject", "fix it", "--blocker", "work", "--blocked", "stuck")
    assert stray.returncode == 1 and "--subject" in stray.stderr + stray.stdout


def test_attempt_finish_needs_exactly_one_of_summary_or_blocked(world: World) -> None:
    sealed(world)
    world.claim_and_run("s-att-t1", "attempt", "attempt-start", tier="t1")
    assert world.run("attempt-finish").returncode == 1
    assert world.run("attempt-finish", "--subject", "change the app", "--summary", "a", "--blocked", "b").returncode == 1
    assert world.run("attempt-finish", "--subject", "change the app", "--summary", "  ").returncode == 1


def test_clean_t1_attempt_passes_checks_and_approval_lands(world: World) -> None:
    sealed(world)
    attempted(world, "t1", "fixed\n")
    result = verified(world, "t1")
    assert result.returncode == 0, result.stderr
    assert "Every check passed" in result.stdout
    assert world.meta("s-ver-t1")["lite.checks"] == "passed"
    assert world.meta(ANCHOR)["lite.card_overlap.t1"] == "0/0"
    assert (world.card_dir() / "attempts" / "t1" / "attempt.diff").read_text().count("+fixed") == 1
    approved = world.run("verdict", "approve")
    assert approved.returncode == 0, approved.stderr
    assert output(world, "s-ver-t1") == nxt("land")
    assert world.meta("s-ver-t1")["gc.outcome"] == "pass"
    assert world.meta(ANCHOR)["lite.passed_tier"] == "t1"
    assert world.meta(ANCHOR)["lite.attempt.t1"] == "approved"


def test_verify_records_lines_copied_from_the_card(world: World) -> None:
    sealed(world, CARD.replace("1. Replace broken with fixed.", "1. Replace broken with fixed.\n2. Add this line after it:\n\nthe app is fixed now"))
    attempted(world, "t1", "fixed\nthe app is fixed now\nsomething the executor wrote\n")
    result = verified(world, "t1")
    assert result.returncode == 0, result.stderr
    assert world.meta(ANCHOR)["lite.card_overlap.t1"] == "1/2"


SHORT_WAIT = {"LITE_VERIFY_WAIT_SECONDS": "0.2"}


def slow_card(world: World, before: str) -> str:
    """A card whose done_when first runs ``before``, sleeps, then counts its runs."""
    counter = world.tmp / "done_when_runs"
    command = f"{before}sleep 2 && echo ran >> {counter} && grep -q fixed src/app.txt"
    return with_done_when(command)


def runs(world: World) -> int:
    counter = world.tmp / "done_when_runs"
    return len(counter.read_text().splitlines()) if counter.exists() else 0


def checks_dir(world: World, key: str = "t1") -> Path:
    return world.card_dir() / "attempts" / key / "checks"


def test_slow_done_when_leaves_the_step_open_and_a_second_verify_attaches(world: World) -> None:
    sealed(world, slow_card(world, ""))
    at_base = runs(world)
    attempted(world, "t1", "fixed\n")
    first = world.claim_and_run("s-ver-t1", "verify", "verify", tier="t1", env=SHORT_WAIT)
    assert first.returncode == 0, first.stderr
    assert "still running" in first.stdout and "Do not end your turn" in first.stdout
    assert "gc.output_json" not in world.meta("s-ver-t1")
    assert world.meta("s-ver-t1").get("lite.checks") != "passed"
    second = world.run("verify")
    assert second.returncode == 0, second.stderr
    assert world.meta("s-ver-t1")["lite.checks"] == "passed"
    assert "Every check passed" in second.stdout
    assert runs(world) == at_base + 1


def test_build_products_of_a_running_check_do_not_fail_worktree_clean(world: World) -> None:
    sealed(world, slow_card(world, "touch residue.txt && "))
    attempted(world, "t1", "fixed\n")
    first = world.claim_and_run("s-ver-t1", "verify", "verify", tier="t1", env=SHORT_WAIT)
    assert "still running" in first.stdout, first.stderr
    second = world.run("verify")
    assert second.returncode == 0, second.stderr
    assert world.meta("s-ver-t1")["lite.checks"] == "passed"
    assert not (world.worktree / "residue.txt").exists()


def test_a_runner_that_died_without_a_result_is_started_again(world: World) -> None:
    sealed(world, slow_card(world, ""))
    at_base = runs(world)
    attempted(world, "t1", "fixed\n")
    first = world.claim_and_run("s-ver-t1", "verify", "verify", tier="t1", env=SHORT_WAIT)
    assert "still running" in first.stdout, first.stderr
    pid_file = checks_dir(world) / "runner.pid"
    for _ in range(100):
        if pid_file.exists():
            break
        subprocess.run(["sleep", "0.05"], check=True)
    pid = int(pid_file.read_text())
    os.killpg(os.getpgid(pid), 9)
    second = world.run("verify")
    assert second.returncode == 0, second.stderr
    assert world.meta("s-ver-t1")["lite.checks"] == "passed"
    assert runs(world) == at_base + 1


def test_verdict_needs_passing_checks_and_a_reason_to_reject(world: World) -> None:
    sealed(world)
    attempted(world, "t1", "fixed\n")
    world.add_step("s-ver-t1", "verify", "t1")
    assert world.run("claim").returncode == 0
    early = world.run("verdict", "approve")
    assert early.returncode == 1 and "run `gc superpowers-lite verify` first" in early.stderr
    assert world.run("verify").returncode == 0
    no_reason = world.run("verdict", "correct")
    assert no_reason.returncode == 1 and "needs --reason" in no_reason.stderr


def test_failed_checks_retry_t1_without_review(world: World) -> None:
    sealed(world)
    attempted(world, "t1", "still broken\n", extra={"src/other.txt": "x\n"})
    result = verified(world, "t1")
    assert result.returncode == 0, result.stderr
    assert output(world, "s-ver-t1") == nxt("t1", round_=2)
    assert world.meta(ANCHOR)["lite.last_rejected"] == "t1"
    findings = (world.card_dir() / "attempts" / "t1" / "findings.md").read_text()
    assert "## card-done" in findings
    assert "src/other.txt" not in findings
    assert world.meta(ANCHOR)["lite.attempt.t1"] == "correct: failed checks: card-done"


def test_an_unlisted_file_goes_to_the_reviewer_instead_of_failing_the_checks(world: World) -> None:
    sealed(world)
    attempted(world, "t1", "fixed\n", extra={"src/other.txt": "x\n"})
    result = verified(world, "t1")
    assert result.returncode == 0, result.stderr
    assert world.meta("s-ver-t1")["lite.checks"] == "passed"
    assert "The attempt touches files the card does not list:" in result.stdout
    assert "  - src/other.txt" in result.stdout
    assert "Accept a file only when the" in result.stdout
    assert world.meta(ANCHOR)["lite.files_touched.t1"] == "2"


def test_files_matched_by_a_card_pattern_get_no_unlisted_note(world: World) -> None:
    sealed(world, CARD.replace('files = ["src/app.txt", "tests/app_test.txt"]', 'files = ["src/**", "tests/app_test.txt"]'))
    attempted(world, "t1", "fixed\n", extra={"src/deep/other.txt": "x\n"})
    result = verified(world, "t1")
    assert result.returncode == 0, result.stderr
    assert world.meta("s-ver-t1")["lite.checks"] == "passed"
    assert "does not list" not in result.stdout


def test_an_empty_attempt_fails_the_non_empty_diff_check(world: World) -> None:
    sealed(world)
    attempted(world, "t1", "broken\n")
    result = verified(world, "t1")
    assert result.returncode == 0, result.stderr
    findings = (world.card_dir() / "attempts" / "t1" / "findings.md").read_text()
    assert "## non-empty-diff" in findings and "the attempt changed nothing" in findings


def test_deleting_a_test_goes_to_the_reviewer_with_the_removal_listed(world: World) -> None:
    sealed(world)
    world.claim_and_run("s-att-t1", "attempt", "attempt-start", tier="t1")
    (world.worktree / "src" / "app.txt").write_text("fixed\n")
    (world.worktree / "tests" / "app_test.txt").unlink()
    assert world.run("attempt-finish", "--subject", "change the app", "--summary", "drop test").returncode == 0
    result = verified(world, "t1")
    assert result.returncode == 0, result.stderr
    assert world.meta("s-ver-t1")["lite.checks"] == "passed"
    assert "The attempt removes tests:" in result.stdout
    assert "  - deleted test file: tests/app_test.txt" in result.stdout
    assert "Accept a removal only when the card asks for it" in result.stdout


def test_an_attempt_that_removes_no_test_gets_no_removal_note(world: World) -> None:
    sealed(world)
    attempted(world, "t1", "fixed\n")
    result = verified(world, "t1")
    assert result.returncode == 0, result.stderr
    assert "removes tests" not in result.stdout
    assert "does not list" not in result.stdout
    assert world.meta(ANCHOR)["lite.files_touched.t1"] == "1"


def test_adding_a_skip_marker_is_rejected_without_review(world: World) -> None:
    sealed(world)
    attempted(world, "t1", "fixed\n", extra={"tests/app_test.txt": "#[ignore]\n#[test]\nfn works() {}\n"})
    assert verified(world, "t1").returncode == 0
    assert "no-skip-markers" in world.meta(ANCHOR)["lite.attempt.t1"]
    findings = (world.card_dir() / "attempts" / "t1" / "findings.md").read_text()
    assert "added a skip marker in tests/app_test.txt: #[ignore]" in findings


def test_an_attempt_that_changes_nothing_is_rejected(world: World) -> None:
    sealed(world)
    attempted(world, "t1", "broken\n")
    assert verified(world, "t1").returncode == 0
    assert output(world, "s-ver-t1") == nxt("t1", round_=2)


def test_a_blocked_attempt_escalates(world: World) -> None:
    sealed(world)
    world.claim_and_run("s-att-t1", "attempt", "attempt-start", tier="t1")
    assert world.run("attempt-finish", "--blocker", "work", "--blocked", "the file is generated").returncode == 0
    assert verified(world, "t1").returncode == 0
    findings = (world.card_dir() / "attempts" / "t1" / "findings.md").read_text()
    assert "the file is generated" in findings
    assert output(world, "s-ver-t1") == nxt("t2")


def test_a_card_blocker_stops_the_item_at_a_card_gate_and_mails_a_human(world: World) -> None:
    sealed(world)
    world.claim_and_run("s-att-t1", "attempt", "attempt-start", tier="t1")
    finished = world.run("attempt-finish", "--blocker", "card", "--blocked", "done_when needs a main class the card forbids")
    assert finished.returncode == 0, finished.stderr
    checked = verified(world, "t1")
    assert checked.returncode == 0, checked.stderr
    assert "next: a human card gate before v2.t1" in checked.stdout
    findings = (world.card_dir() / "attempts" / "t1" / "findings.md").read_text()
    assert "the card cannot be met as written: done_when needs a main class" in findings
    assert output(world, "s-ver-t1") == nxt("t1", gate="card")
    assert world.meta("s-ver-t1")["gc.outcome"] == "pass"
    anchor = world.meta(ANCHOR)
    assert (anchor["lite.gate"], anchor["lite.gate_card"], anchor["lite.blocked_at"]) == ("card", "1", "t1")
    assert anchor["lite.blocked_reason"] == "done_when needs a main class the card forbids"
    assert "lite.result" not in anchor
    mail = world.state["mail"]
    assert len(mail) == 1 and mail[0]["to"] == "human" and mail[0]["subject"] == "card gate: st-1"
    body = mail[0]["body"]
    assert str(world.card_dir() / "attempts" / "t1" / "findings.md") in body
    assert str(world.card_dir() / "card.md") in body
    assert "Why: done_when needs a main class the card forbids" in body
    assert 'gc superpowers-lite resume --rig st st-1 --reason "<what was wrong with the card>"' in body
    assert "gc superpowers-lite abandon --rig st st-1" in body
    assert 'gc superpowers-lite resume --rig st st-1 --escalate --reason "<why>"' in body


def test_attempt_finish_needs_a_blocker_kind_with_blocked_and_only_then(world: World) -> None:
    sealed(world)
    world.claim_and_run("s-att-t1", "attempt", "attempt-start", tier="t1")
    missing = world.run("attempt-finish", "--blocked", "b")
    assert missing.returncode == 1 and "--blocker" in missing.stderr
    extra = world.run("attempt-finish", "--subject", "change the app", "--summary", "a", "--blocker", "card")
    assert extra.returncode == 1 and "--blocker goes with --blocked only" in extra.stderr
    assert world.bead("s-att-t1")["status"] == "in_progress"


def test_t1_retry_starts_from_the_rejected_attempt_and_sees_its_findings(world: World) -> None:
    sealed(world)
    attempted(world, "t1", "still broken\n", extra={"src/other.txt": "x\n"})
    assert verified(world, "t1").returncode == 0
    assert world.meta(ANCHOR)["lite.attempt.t1"] == "correct: failed checks: card-done"
    rejected = world.meta("s-att-t1")["lite.attempt_commit"]
    started = world.claim_and_run("s-att-t1-2", "attempt", "attempt-start", tier="t1", round_="2")
    assert started.returncode == 0, started.stderr
    assert git(world.worktree, "rev-parse", "HEAD") == rejected
    assert (world.worktree / "src" / "other.txt").exists()
    assert "Attempt T1.R2" in started.stdout and "This is round 2 of the attempt" in started.stdout
    assert str(world.card_dir() / "attempts" / "t1" / "findings.md") in started.stdout


def test_an_approved_retry_lands_with_both_attempts_recorded(world: World) -> None:
    sealed(world)
    attempted(world, "t1", "still broken\n")
    assert verified(world, "t1").returncode == 0
    attempted(world, "t1", "fixed\n", round_="2")
    result = verified(world, "t1", "2")
    assert result.returncode == 0, result.stderr
    assert "Every check passed for the t1.r2 attempt" in result.stdout
    assert world.run("verdict", "approve").returncode == 0
    assert output(world, "s-ver-t12") == nxt("land")
    meta = world.meta(ANCHOR)
    assert meta["lite.attempt.t1"].startswith("correct: failed checks: card-done")
    assert meta["lite.attempt.t1.r2"] == "approved" and meta["lite.passed_tier"] == "t1"
    assert "lite.card_overlap.t1.r2" in meta
    assert (world.card_dir() / "attempts" / "t1.r2" / "report.md").exists()
    assert attempt_trailer(world.worktree) == "t1.r2"


def test_a_rejected_retry_escalates_to_t2_from_the_base(world: World) -> None:
    sealed(world)
    attempted(world, "t1", "still broken\n")
    assert verified(world, "t1").returncode == 0
    attempted(world, "t1", "still broken, again\n", round_="2")
    assert verified(world, "t1", "2").returncode == 0
    assert output(world, "s-ver-t12") == nxt("t2")
    assert world.meta(ANCHOR)["lite.last_rejected"] == "t1.r2"
    started = world.claim_and_run("s-att-t2", "attempt", "attempt-start", tier="t2")
    assert started.returncode == 0, started.stderr
    assert git(world.worktree, "rev-parse", "HEAD") == world.meta(ANCHOR)["lite.base_commit"]
    assert "An earlier attempt, ending with t1.r2, did not pass." in started.stdout
    listed = started.stdout.index(str(world.card_dir() / "attempts" / "t1" / "findings.md"))
    assert listed < started.stdout.index(str(world.card_dir() / "attempts" / "t1.r2" / "findings.md"))
    assert str(world.card_dir() / "attempts" / "t1.r2" / "attempt.diff") in started.stdout


def test_a_later_round_with_no_round_before_it_is_refused(world: World) -> None:
    sealed(world)
    started = world.claim_and_run("s-att-t1-2", "attempt", "attempt-start", tier="t1", round_="2")
    assert started.returncode == 1 and "round t1.r2 needs t1 not approved before it, got none" in started.stderr


@pytest.mark.parametrize(("number", "round_", "key"), [("", "3", "t1.r3"), ("2", "", "t1.a2")])
def test_an_attempt_past_the_budget_is_refused(world: World, number: str, round_: str, key: str) -> None:
    sealed(world)
    started = world.claim_and_run("s-att", "attempt", "attempt-start", tier="t1", round_=round_, number=number)
    assert started.returncode == 1
    assert f"{key} is past the budget of t1: 1 attempts of 2 rounds" in started.stderr


def test_an_attempt_needs_the_recorded_budget(world: World) -> None:
    sealed(world)
    state = world.state
    del state["beads"][ANCHOR]["metadata"]["lite.budget.t1.rounds"]
    world.save(state)
    started = world.claim_and_run("s-att-t1", "attempt", "attempt-start", tier="t1")
    assert started.returncode == 1 and "has no lite.budget.t1.rounds" in started.stderr


def test_t2_starts_from_the_base_and_sees_t1_findings(world: World) -> None:
    sealed(world)
    world.claim_and_run("s-att-t1", "attempt", "attempt-start", tier="t1")
    assert world.run("attempt-finish", "--blocker", "work", "--blocked", "the file is generated").returncode == 0
    assert verified(world, "t1").returncode == 0
    (world.worktree / "build").mkdir()
    (world.worktree / "build" / "cache").write_text("keep")
    (world.worktree / "junk.txt").write_text("drop")
    started = world.claim_and_run("s-att-t2", "attempt", "attempt-start", tier="t2")
    assert started.returncode == 0, started.stderr
    assert git(world.worktree, "rev-parse", "HEAD") == world.meta(ANCHOR)["lite.base_commit"]
    assert not (world.worktree / "junk.txt").exists()
    assert (world.worktree / "build" / "cache").exists()
    assert str(world.card_dir() / "attempts" / "t1" / "findings.md") in started.stdout


def test_review_rejection_at_t2_asks_a_human_for_t3(world: World) -> None:
    sealed(world)
    attempted(world, "t2", "fixed\n")
    assert verified(world, "t2").returncode == 0
    result = world.run("verdict", "correct", "--reason", "src/app.txt:1 wrong casing")
    assert result.returncode == 0, result.stderr
    assert output(world, "s-ver-t2") == nxt("t3", gate="t3")
    mail = world.state["mail"]
    assert len(mail) == 1 and mail[0]["to"] == "human"
    assert "gc superpowers-lite approve --rig st st-1" in mail[0]["body"]
    assert "gc superpowers-lite abandon --rig st st-1" in mail[0]["body"]
    assert 'gc superpowers-lite resume --rig st st-1 --reason "<what was wrong with the card>"' in mail[0]["body"]
    assert "wrong casing" in (world.card_dir() / "attempts" / "t2" / "findings.md").read_text()
    anchor = world.meta(ANCHOR)
    assert (anchor["lite.gate"], anchor["lite.gate_card"], anchor["lite.blocked_at"]) == ("t3", "1", "t2")
    assert "next: a human t3 gate before t3" in result.stdout


def test_rejection_at_t3_blocks_and_fails(world: World) -> None:
    sealed(world)
    attempted(world, "t3", "still broken\n")
    assert verified(world, "t3").returncode == 0
    assert output(world, "s-ver-t3") == {"next": []}
    assert world.meta("s-ver-t3")["gc.outcome"] == "fail"
    assert world.meta(ANCHOR)["lite.result"] == "blocked"
    assert world.meta(ANCHOR)["lite.blocked_on"] == "tiers"
    assert world.meta(ANCHOR)["lite.blocked_reason"] == "failed checks: card-done"
    mail = world.state["mail"]
    assert len(mail) == 1 and mail[0]["to"] == "human" and mail[0]["subject"] == "blocked: st-1"
    assert "failed at every tier" in mail[0]["body"] and "failed checks: card-done" in mail[0]["body"]
    assert str(world.card_dir() / "attempts" / "t3" / "findings.md") in mail[0]["body"]


# --- approve, land, close -----------------------------------------------------------


def test_approve_closes_the_single_open_gate(world: World) -> None:
    state = world.state
    state["beads"][ROOT]["metadata"]["lite.anchor_id"] = ANCHOR
    state["beads"]["g-1"] = {"id": "g-1", "status": "open", "title": "gate", "description": "", "assignee": "", "issue_type": "gate", "metadata": {"gc.root_bead_id": ROOT}}
    world.save(state)
    result = world.run("approve", ANCHOR)
    assert result.returncode == 0, result.stderr
    assert world.bead("g-1")["status"] == "closed"
    assert world.bead("g-1")["metadata"]["gc.outcome"] == "pass"
    again = world.run("approve", ANCHOR)
    assert again.returncode == 1 and "found 0" in again.stderr
    assert world.state.get("drained", 0) == 0


HUMAN_SHELL = {"GC_CITY": "", "GC_RIG": "", "GC_RIG_ROOT": "", "GC_SESSION_ID": ""}


def _open_gate(world: World) -> None:
    state = world.state
    state["beads"][ROOT]["metadata"]["lite.anchor_id"] = ANCHOR
    state["beads"]["g-1"] = {"id": "g-1", "status": "open", "title": "gate", "description": "", "assignee": "", "issue_type": "gate", "metadata": {"gc.root_bead_id": ROOT}}
    world.save(state)


def test_approve_runs_from_a_human_shell_with_an_explicit_rig(world: World) -> None:
    _open_gate(world)
    result = world.run("approve", "--rig", "st", ANCHOR, env=HUMAN_SHELL)
    assert result.returncode == 0, result.stderr
    assert world.bead("g-1")["status"] == "closed"


def test_approve_refuses_another_rig(world: World) -> None:
    _open_gate(world)
    result = world.run("approve", "--rig", "elsewhere", ANCHOR, env=HUMAN_SHELL)
    assert result.returncode == 1 and "unknown rig elsewhere" in result.stderr
    assert world.bead("g-1")["status"] == "open"


def test_approve_refuses_two_open_gates(world: World) -> None:
    _open_gate(world)
    state = world.state
    state["beads"]["g-2"] = {**state["beads"]["g-1"], "id": "g-2"}
    world.save(state)
    result = world.run("approve", ANCHOR)
    assert result.returncode == 1 and "found 2" in result.stderr
    assert world.bead("g-1")["status"] == "open" and world.bead("g-2")["status"] == "open"


def test_approve_refuses_a_card_gate(world: World) -> None:
    _open_gate(world)
    state = world.state
    state["beads"][ANCHOR]["metadata"]["lite.gate"] = "card"
    world.save(state)
    result = world.run("approve", ANCHOR)
    assert result.returncode == 1 and "card gate" in result.stderr and "resume" in result.stderr
    assert world.bead("g-1")["status"] == "open"


def _bead(bead_id: str, meta: dict[str, str], blocked_by: tuple[str, ...] = (), **fields: str) -> dict[str, Any]:
    deps = [{"id": b, "title": b, "status": "open", "dependency_type": "blocks"} for b in blocked_by]
    return {"id": bead_id, "status": "open", "title": bead_id, "description": "", "assignee": "",
            "issue_type": "task", "metadata": meta, "dependencies": deps, **fields}


BUILD_STAGES = ("b-sum", "b-rev", "b-fin", "b-pub")


def _gate_in_build(world: World, formula: str = "superpowers-lite-build", gate: str = "card") -> None:
    """An item stopped at a gate, drained by a build whose later stages wait for the drain."""
    _open_gate(world)
    state = world.state
    beads = state["beads"]
    beads[ANCHOR]["metadata"].update({"lite.gate": gate, "lite.gate_card": "1", "lite.blocked_at": "t1"})
    beads[ROOT]["metadata"]["gc.drain_control_id"] = "b-drain"
    root = {"gc.root_bead_id": "b-root"}
    beads["b-root"] = _bead("b-root", {**root, "gc.kind": "workflow", "gc.formula_name": formula})
    beads["b-drain"] = _bead("b-drain", {**root, "gc.kind": "drain"})
    beads["b-sum"] = _bead("b-sum", {**root, "gc.kind": "ralph"}, ("b-drain",))
    beads["b-rev"] = _bead("b-rev", {**root}, ("b-sum",))
    beads["b-fin"] = _bead("b-fin", {**root, "gc.kind": "ralph"}, ("b-rev",))
    beads["b-pub"] = _bead("b-pub", {**root}, ("b-fin",))
    beads["b-wf"] = _bead("b-wf", {**root, "gc.kind": "workflow-finalize"}, ("b-drain", *BUILD_STAGES))
    beads["b-spec"] = _bead("b-spec", {**root, "gc.kind": "spec"}, issue_type="spec")
    beads["b-done"] = {**_bead("b-done", {**root, "gc.outcome": "pass"}), "status": "closed"}
    world.save(state)


def _closed_order(world: World) -> list[str]:
    return [call[4] for call in world.state["calls"] if call[:4] == ["bd", "--rig", "st", "close"]]


def test_abandon_in_a_lite_build_cancels_its_later_stages_last_first_then_fails_the_item(world: World) -> None:
    _gate_in_build(world)
    result = world.run("abandon", "--rig", "st", "--reason", "the spec is wrong", ANCHOR, env=HUMAN_SHELL)
    assert result.returncode == 0, result.stderr
    assert _closed_order(world) == ["b-pub", "b-fin", "b-rev", "b-sum", "g-1"]
    for stage in BUILD_STAGES:
        assert world.bead(stage)["status"] == "closed" and world.meta(stage)["gc.outcome"] == "skipped"
        assert "st-1 abandoned at its card gate" in world.bead(stage)["close_reason"]
    for kept in ("b-drain", "b-wf", "b-spec", "b-root"):
        assert world.bead(kept)["status"] == "open", kept
    assert world.meta("b-done")["gc.outcome"] == "pass"
    assert world.bead("g-1")["status"] == "closed" and world.meta("g-1")["gc.outcome"] == "fail"
    anchor = world.meta(ANCHOR)
    assert anchor["lite.result"] == "abandoned" and anchor["lite.abandoned_reason"] == "the spec is wrong"
    assert anchor["lite.abandoned_gate"] == "card" and anchor["lite.abandoned_at"]
    assert not {"lite.gate", "lite.gate_card", "lite.blocked_at"} & set(anchor)
    assert "Cancelled build b-root: 4 open stage beads" in result.stdout


def test_abandon_outside_a_lite_build_fails_only_the_item(world: World) -> None:
    _gate_in_build(world, formula="superpowers-lite-work", gate="t3")
    result = world.run("abandon", ANCHOR)
    assert result.returncode == 0, result.stderr
    assert _closed_order(world) == ["g-1"]
    assert world.meta("g-1")["gc.outcome"] == "fail"
    assert world.meta(ANCHOR)["lite.abandoned_reason"] == "no reason given"
    assert world.meta(ANCHOR)["lite.abandoned_gate"] == "t3"
    assert "Cancelled build" not in result.stdout


def test_abandon_without_a_drain_control_fails_only_the_item(world: World) -> None:
    _open_gate(world)
    result = world.run("abandon", ANCHOR)
    assert result.returncode == 0, result.stderr
    assert _closed_order(world) == ["g-1"]


def test_abandon_changes_nothing_when_a_later_stage_is_already_claimed(world: World) -> None:
    _gate_in_build(world)
    state = world.state
    state["beads"]["b-rev"].update({"status": "in_progress", "assignee": "someone"})
    world.save(state)
    result = world.run("abandon", ANCHOR)
    assert result.returncode == 1 and "b-rev" in result.stderr and "already claimed" in result.stderr
    assert _closed_order(world) == []
    assert world.bead("g-1")["status"] == "open"
    assert "lite.result" not in world.meta(ANCHOR) and world.meta(ANCHOR)["lite.gate"] == "card"


def test_abandon_refuses_an_item_without_exactly_one_open_gate(world: World) -> None:
    state = world.state
    state["beads"][ROOT]["metadata"]["lite.anchor_id"] = ANCHOR
    world.save(state)
    result = world.run("abandon", ANCHOR)
    assert result.returncode == 1 and "found 0" in result.stderr
    assert "lite.result" not in world.meta(ANCHOR)


def test_abandon_refuses_stages_waiting_on_each_other_in_a_cycle(world: World) -> None:
    _gate_in_build(world)
    state = world.state
    state["beads"]["b-sum"]["dependencies"].append({"id": "b-pub", "title": "b-pub", "status": "open", "dependency_type": "blocks"})
    world.save(state)
    result = world.run("abandon", ANCHOR)
    assert result.returncode == 1 and "cycle" in result.stderr
    assert _closed_order(world) == [] and world.bead("g-1")["status"] == "open"


def test_every_bd_call_names_the_rig(world: World) -> None:
    sealed(world)
    bd_calls = [call for call in world.state["calls"] if call[:1] == ["bd"]]
    assert bd_calls and all(call[1:3] == ["--rig", "st"] for call in bd_calls)


def _approval_step(world: World, gate: str, tier: str = "t3") -> None:
    world.add_step("s-appr", "approval", tier)
    state = world.state
    state["beads"]["s-appr"]["metadata"]["lite.gate"] = gate
    world.save(state)
    assert world.run("claim").returncode == 0


@pytest.mark.parametrize("gate", ["t3", "yes"])
def test_approval_past_a_t3_gate_bonds_the_t3_attempt(world: World, gate: str) -> None:
    state = world.state
    state["beads"][ANCHOR]["metadata"].update({"lite.gate": "t3", "lite.gate_card": "1", "lite.blocked_at": "t2"})
    world.save(state)
    _approval_step(world, gate)
    result = world.run("approval")
    assert result.returncode == 0, result.stderr
    assert world.meta("s-appr")["gc.outcome"] == "pass"
    assert world.bead("s-appr")["status"] == "closed"
    assert output(world, "s-appr") == nxt("t3")
    assert "next: t3" in result.stdout and world.state["drained"] == 1
    assert not {"lite.gate", "lite.gate_card", "lite.blocked_at"} & set(world.meta(ANCHOR))


@pytest.mark.parametrize("gate", ["", "maybe"])
def test_approval_refuses_a_step_without_a_valid_gate(world: World, gate: str) -> None:
    _approval_step(world, gate)
    result = world.run("approval")
    assert result.returncode == 1 and "is not a gate" in result.stderr
    assert world.bead("s-appr")["status"] != "closed"


def test_approval_refuses_a_step_without_its_attempt(world: World) -> None:
    _approval_step(world, "t3", tier="")
    result = world.run("approval")
    assert result.returncode == 1 and "lite.tier" in result.stderr
    assert world.bead("s-appr")["status"] != "closed"


def fix_goal(card: str) -> str:
    return card.replace("## Goal\n", "## Goal\n\nRepaired by a human. ", 1)


def gated(world: World) -> None:
    """A t1 card blocker, its gate open and the blocked text kept as revision 1."""
    card_blocked(world)
    _open_gate(world)


def resumed(world: World, *args: str) -> subprocess.CompletedProcess[str]:
    return world.run("resume", "--rig", "st", *args, ANCHOR, env={**HUMAN_SHELL, "USER": "owner"})


def test_the_gate_keeps_the_text_that_blocked(world: World) -> None:
    gated(world)
    assert (world.card_dir() / "card.v1.md").read_text() == (world.card_dir() / "card.md").read_text()


def test_a_kept_blocked_text_is_never_overwritten(world: World) -> None:
    sealed(world)
    (world.card_dir() / "card.v1.md").write_text("the text that blocked first\n")
    assert world.claim_and_run("s-att-t1", "attempt", "attempt-start", tier="t1").returncode == 0
    assert world.run("attempt-finish", "--blocker", "card", "--blocked", "no").returncode == 0
    assert verified(world, "t1").returncode == 0
    assert (world.card_dir() / "card.v1.md").read_text() == "the text that blocked first\n"


def test_resume_after_a_repair_moves_the_card_to_its_next_revision_and_closes_the_gate(world: World) -> None:
    gated(world)
    repaired(world, fix_goal, revision=1)
    result = resumed(world, "--reason", "done_when grepped the wrong file")
    assert result.returncode == 0, result.stderr
    assert "next: t1" in result.stdout
    assert world.bead("g-1")["status"] == "closed" and world.meta("g-1")["gc.outcome"] == "pass"
    anchor = world.meta(ANCHOR)
    assert anchor["lite.revision"] == "2" and anchor["lite.resume_tier"] == "t1"
    assert anchor["lite.revision.2.reason"] == "done_when grepped the wrong file"
    assert anchor["lite.revision.2.blocked_reason"] == "done_when cannot pass"
    assert anchor["lite.revision.2.blocked_at"] == "t1"
    assert anchor["lite.revision.2.resumed_by"] == "owner" and anchor["lite.revision.2.resumed_at"]
    assert not {"lite.gate", "lite.gate_card", "lite.blocked_at", "lite.blocked_reason"} & set(anchor)
    _approval_step(world, "card", tier="t1")
    approved = world.run("approval")
    assert approved.returncode == 0, approved.stderr
    assert output(world, "s-appr") == nxt("t1") and "lite.resume_tier" not in world.meta(ANCHOR)
    started = world.claim_and_run("s-att-v2", "attempt", "attempt-start", tier="t1")
    assert started.returncode == 0, started.stderr
    assert started.stdout.startswith("Attempt V2.T1 for st-1.")


def test_the_first_attempt_on_a_repaired_card_sees_the_repair_and_the_work_before_it(world: World) -> None:
    gated(world)
    repaired(world, fix_goal, revision=1)
    assert resumed(world, "--reason", "the goal named the wrong output").returncode == 0
    started = world.claim_and_run("s-att-v2", "attempt", "attempt-start", tier="t1")
    assert started.returncode == 0, started.stderr
    out = started.stdout
    repair = world.card_dir() / "card.v2.diff"
    assert f"The repair, as a diff of the card: {repair}" in out
    assert "This is revision 2 of the card" in out and "Why: the goal named the wrong output" in out
    assert "An earlier attempt, ending with t1, did not pass" in out
    assert str(world.card_dir() / "attempts" / "t1" / "findings.md") in out
    assert f"Its executor's report: {world.card_dir() / 'attempts' / 't1' / 'report.md'}" in out
    assert "reuse what of it meets the repaired card" in out and "Do not reapply" not in out
    diff = repair.read_text()
    assert diff.startswith("--- card.v1.md\n+++ card.md\n")
    assert "+Repaired by a human." in diff
    again = world.run("attempt-start")
    assert "already started" in again.stdout and f"The repair, as a diff of the card: {repair}" in again.stdout
    (world.worktree / "src" / "app.txt").write_text("fixed\n")
    assert world.run("attempt-finish", "--subject", "change the app", "--summary", "v2 change").returncode == 0
    checked = verified(world, "t1", name="s-ver-v2")
    assert "Every check passed" in checked.stdout, checked.stdout + checked.stderr
    assert f"The repair, as a diff of the card: {repair}" in checked.stdout


def test_sessions_on_the_first_revision_see_no_repair(world: World) -> None:
    sealed(world)
    started = world.claim_and_run("s-att-t1", "attempt", "attempt-start", tier="t1")
    assert started.returncode == 0 and "repair" not in started.stdout.lower()
    (world.worktree / "src" / "app.txt").write_text("fixed\n")
    assert world.run("attempt-finish", "--subject", "change the app", "--summary", "change").returncode == 0
    checked = verified(world, "t1")
    assert "Every check passed" in checked.stdout and "repair" not in checked.stdout.lower()
    assert not list(world.card_dir().glob("card.v*.diff"))


def test_a_later_attempt_on_the_same_revision_is_warned_against_reapplying_and_still_sees_the_repair(world: World) -> None:
    gated(world)
    repaired(world, fix_goal, revision=1)
    assert resumed(world, "--reason", "repaired").returncode == 0
    state = world.state
    state["beads"][ANCHOR]["metadata"]["lite.last_rejected"] = "v2.t1"
    world.save(state)
    started = world.claim_and_run("s-att-v2t2", "attempt", "attempt-start", tier="t2")
    assert started.returncode == 0, started.stderr
    assert "Do not reapply that work blindly" in started.stdout
    assert "This is revision 2 of the card" in started.stdout


def test_an_attempt_on_a_repaired_card_refuses_without_the_text_it_was_repaired_from(world: World) -> None:
    gated(world)
    repaired(world, fix_goal)
    (world.card_dir() / "card.v1.md").unlink()
    started = world.claim_and_run("s-att-v2", "attempt", "attempt-start", tier="t1")
    assert started.returncode == 1 and "card.v1.md" in started.stderr
    assert "lite.attempt_started" not in world.meta("s-att-v2")
    assert not (world.card_dir() / "base.v2").exists()


def test_resume_refuses_an_unchanged_card(world: World) -> None:
    gated(world)
    result = resumed(world, "--reason", "looks fine")
    assert result.returncode == 1 and "unchanged since it blocked" in result.stderr and "--escalate" in result.stderr
    assert world.bead("g-1")["status"] == "open"
    assert "lite.revision" not in world.meta(ANCHOR) and "lite.resume_tier" not in world.meta(ANCHOR)


def test_resume_escalate_gives_the_unchanged_card_to_the_next_tier(world: World) -> None:
    gated(world)
    result = resumed(world, "--escalate", "--reason", "t1 misjudged the card")
    assert result.returncode == 0, result.stderr
    anchor = world.meta(ANCHOR)
    assert anchor["lite.resume_tier"] == "t2" and "lite.revision" not in anchor
    assert anchor["lite.escalation.t1.to"] == "t2"
    assert anchor["lite.escalation.t1.reason"] == "t1 misjudged the card"
    assert anchor["lite.escalation.t1.blocked_reason"] == "done_when cannot pass"
    assert world.meta("g-1")["gc.outcome"] == "pass"
    _approval_step(world, "card", tier="t1")
    assert world.run("approval").returncode == 0
    assert output(world, "s-appr") == nxt("t2")


def test_resume_escalate_refuses_a_changed_card(world: World) -> None:
    gated(world)
    repaired(world, fix_goal, revision=1)
    result = resumed(world, "--escalate", "--reason", "both")
    assert result.returncode == 1 and "drop --escalate" in result.stderr
    assert world.bead("g-1")["status"] == "open"


def test_resume_escalate_refuses_a_card_stopped_at_t3(world: World) -> None:
    gated(world)
    state = world.state
    state["beads"][ANCHOR]["metadata"]["lite.blocked_at"] = "t3.a2"
    world.save(state)
    result = resumed(world, "--escalate", "--reason", "try harder")
    assert result.returncode == 1 and "no tier lies above t3" in result.stderr
    assert world.bead("g-1")["status"] == "open"


def test_resume_at_a_t3_gate_runs_the_repaired_card_from_t1(world: World) -> None:
    gated(world)
    state = world.state
    state["beads"][ANCHOR]["metadata"].update({"lite.gate": "t3", "lite.blocked_at": "t2"})
    world.save(state)
    repaired(world, fix_goal, revision=1)
    result = resumed(world, "--reason", "the card named the wrong class")
    assert result.returncode == 0, result.stderr
    assert world.meta(ANCHOR)["lite.resume_tier"] == "t1" and world.meta(ANCHOR)["lite.revision"] == "2"
    _approval_step(world, "t3", tier="t3")
    assert world.run("approval").returncode == 0
    assert output(world, "s-appr") == nxt("t1")


def test_resume_escalate_at_a_t3_gate_gives_the_card_to_t3(world: World) -> None:
    gated(world)
    state = world.state
    state["beads"][ANCHOR]["metadata"].update({"lite.gate": "t3", "lite.blocked_at": "t2.a2"})
    world.save(state)
    result = resumed(world, "--escalate", "--reason", "the card is sound")
    assert result.returncode == 0, result.stderr
    assert world.meta(ANCHOR)["lite.escalation.t2.a2.to"] == "t3"


@pytest.mark.parametrize(
    ("repair", "message"),
    [
        (lambda card: card.split("\n## Checklist\n", 1)[0] + "\n", "no '## Checklist' section"),
        (lambda card: card.replace("st-1", "st-9"), "not st-1"),
    ],
)
def test_resume_refuses_a_repair_that_is_not_a_sealed_card_for_the_bead(
    world: World, repair: Callable[[str], str], message: str
) -> None:
    gated(world)
    repaired(world, repair, revision=1)
    result = resumed(world, "--reason", "bad repair")
    assert result.returncode == 1 and message in result.stderr, result.stderr
    assert world.bead("g-1")["status"] == "open" and "lite.resume_tier" not in world.meta(ANCHOR)


def test_resume_refuses_without_the_kept_blocked_text(world: World) -> None:
    gated(world)
    (world.card_dir() / "card.v1.md").unlink()
    result = resumed(world, "--reason", "repaired")
    assert result.returncode == 1 and "the text that blocked is missing" in result.stderr


def test_resume_refuses_a_blank_reason(world: World) -> None:
    gated(world)
    result = resumed(world, "--reason", "   ")
    assert result.returncode == 1 and "--reason is required" in result.stderr
    assert world.bead("g-1")["status"] == "open"


def test_resume_needs_a_reason_on_the_command_line(world: World) -> None:
    gated(world)
    result = world.run("resume", ANCHOR)
    assert result.returncode != 0 and "--reason" in result.stderr


def test_resume_run_again_after_recording_only_closes_the_gate(world: World) -> None:
    gated(world)
    state = world.state
    state["beads"][ANCHOR]["metadata"].update({"lite.resume_tier": "t1", "lite.revision": "2"})
    world.save(state)
    result = resumed(world, "--reason", "again")
    assert result.returncode == 0, result.stderr
    assert world.meta("g-1")["gc.outcome"] == "pass" and world.meta(ANCHOR)["lite.revision"] == "2"
    assert "lite.revision.3.reason" not in world.meta(ANCHOR)


def test_approval_refuses_a_card_gate_closed_without_resume(world: World) -> None:
    _approval_step(world, "card", tier="t1")
    result = world.run("approval")
    assert result.returncode == 1 and "closed without `gc superpowers-lite resume`" in result.stderr
    assert world.bead("s-appr")["status"] != "closed"


def test_approval_refuses_an_invalid_resume_tier(world: World) -> None:
    state = world.state
    state["beads"][ANCHOR]["metadata"]["lite.resume_tier"] = "t9"
    world.save(state)
    _approval_step(world, "card", tier="t1")
    result = world.run("approval")
    assert result.returncode == 1 and "lite.resume_tier='t9'" in result.stderr


def test_land_and_close_anchor(world: World) -> None:
    sealed(world)
    attempted(world, "t1", "fixed\n")
    assert verified(world, "t1").returncode == 0
    assert world.run("verdict", "approve").returncode == 0
    landed = world.claim_and_run("s-land", "land", "land")
    assert landed.returncode == 0, landed.stderr
    head = git(world.worktree, "rev-parse", "HEAD")
    assert git(world.rig, "rev-parse", f"refs/heads/lite/{ANCHOR}") == head
    assert world.meta(ANCHOR)["lite.landed_commit"] == head
    assert world.meta(ANCHOR)["lite.result"] == "landed"
    closed = world.claim_and_run("s-close", "close-anchor", "close-anchor")
    assert closed.returncode == 0, closed.stderr
    assert world.bead(ANCHOR)["status"] == "closed"
    assert world.meta("s-close")["gc.outcome"] == "pass"
    assert world.meta(ANCHOR)["lite.approved_attempt"] == "t1"
    summary = world.artifacts / "summary.md"
    assert world.meta(ANCHOR)["gc.implementation.summary_path"] == str(summary)
    text = summary.read_text()
    base = world.meta(ANCHOR)["lite.base_commit"]
    assert f"st-1 (fix the app) landed {head} on `lite/st-1`, from {base}." in text
    assert "It was done as 1 card, approved at t1." in text
    assert "### passed at t1\n\nThe app prints fixed." in text
    assert "- `src/app.txt`" in text
    assert "### passed at t1: approved attempt t1" in text
    assert "| `grep -q fixed src/app.txt` | pass |" in text
    assert "Every card's done_when commands passed" in text


def test_close_anchor_still_closes_when_the_summary_cannot_be_written(world: World) -> None:
    sealed(world)
    attempted(world, "t1", "fixed\n")
    assert verified(world, "t1").returncode == 0
    assert world.run("verdict", "approve").returncode == 0
    assert world.claim_and_run("s-land", "land", "land").returncode == 0
    (world.card_dir() / "card.md").unlink()
    closed = world.claim_and_run("s-close", "close-anchor", "close-anchor")
    assert closed.returncode == 0, closed.stderr
    assert world.bead(ANCHOR)["status"] == "closed"
    meta = world.meta(ANCHOR)
    assert "gc.implementation.summary_path" not in meta and "card 1 of 1" in meta["lite.summary_error"]
    assert not (world.artifacts / "summary.md").exists()


def test_verify_restores_the_worktree_that_done_when_dirtied_so_land_succeeds(world: World) -> None:
    messy = "grep -q fixed src/app.txt && mkdir -p cache build && touch cache/residue build/kept && echo noise >> tests/app_test.txt"
    sealed(world, with_done_when(messy))
    attempted(world, "t1", "fixed\n")
    commit = world.meta("s-att-t1")["lite.attempt_commit"]
    result = verified(world, "t1")
    assert result.returncode == 0, result.stderr
    assert world.meta("s-ver-t1")["lite.checks"] == "passed"
    assert git(world.worktree, "rev-parse", "HEAD") == commit
    assert git(world.worktree, "status", "--porcelain") == ""
    assert not (world.worktree / "cache").exists()
    assert (world.worktree / "build" / "kept").exists()
    assert world.run("verdict", "approve").returncode == 0
    landed = world.claim_and_run("s-land", "land", "land")
    assert landed.returncode == 0, landed.stderr
    assert world.meta("s-land")["gc.outcome"] == "pass"
    assert git(world.rig, "rev-parse", f"refs/heads/lite/{ANCHOR}") == commit


def test_land_refuses_without_an_approved_attempt(world: World) -> None:
    prepared(world)
    result = world.claim_and_run("s-land", "land", "land")
    assert result.returncode == 0
    assert world.meta("s-land")["gc.outcome"] == "fail"
    assert "no approved attempt" in world.bead("s-land")["close_reason"]


def test_land_refuses_when_a_sibling_moved_the_target(world: World) -> None:
    sealed(world)
    attempted(world, "t1", "fixed\n")
    assert verified(world, "t1").returncode == 0
    assert world.run("verdict", "approve").returncode == 0
    git(world.rig, "branch", f"lite/{ANCHOR}", "main")
    git(world.rig, "checkout", "-q", f"lite/{ANCHOR}")
    git(world.rig, "commit", "-q", "--allow-empty", "-m", "sibling")
    git(world.rig, "checkout", "-q", "main")
    result = world.claim_and_run("s-land", "land", "land")
    assert result.returncode == 0
    assert world.meta("s-land")["gc.outcome"] == "fail"
    assert "a sibling landed first" in world.bead("s-land")["close_reason"]
    assert world.meta(ANCHOR)["lite.result"] == "land-refused"
    assert world.bead(ANCHOR)["status"] == "open"


def test_close_anchor_fails_when_close_is_refused(world: World) -> None:
    state = world.state
    state["beads"][ANCHOR]["metadata"].update({"lite.landed_commit": git(world.rig, "rev-parse", "main"), "target": "main"})
    state["refuse_close"] = [ANCHOR]
    world.save(state)
    result = world.claim_and_run("s-close", "close-anchor", "close-anchor")
    assert result.returncode == 0
    assert world.meta("s-close")["gc.outcome"] == "fail"
    assert world.bead(ANCHOR)["status"] == "open"


# --- several cards ------------------------------------------------------------------

CARD_2 = (
    CARD.replace('kind = "bugfix"', 'kind = "tdd-feature"')
    .replace("grep -q fixed src/app.txt", "grep -q polished src/app.txt")
    .replace("The app prints fixed.", "The app prints fixed and polished.")
    .replace("1. Replace broken with fixed.", "1. Add polished after fixed.")
)


def sealed_two(world: World) -> None:
    prepared(world)
    world.draft(1).write_text(CARD)
    world.draft(2).write_text(CARD_2)
    result = world.claim_and_run("s-cut", "cut-card", "cut-card-finish")
    assert result.returncode == 0, result.stderr


def pass_first_card(world: World) -> str:
    """Pass card 1 at t1 and return its commit."""
    attempted(world, "t1", "fixed\n", name="s-att-c1")
    assert verified(world, "t1", name="s-ver-c1").returncode == 0
    approved = world.run("verdict", "approve")
    assert approved.returncode == 0, approved.stderr
    return world.meta("s-att-c1")["lite.attempt_commit"]


def test_a_landed_item_of_two_cards_is_summarised_card_by_card(world: World) -> None:
    sealed_two(world)
    pass_first_card(world)
    attempted(world, "t1", "fixed polished\n", name="s-att-c2")
    assert verified(world, "t1", name="s-ver-c2").returncode == 0
    assert world.run("verdict", "approve").returncode == 0
    assert world.claim_and_run("s-land", "land", "land").returncode == 0
    assert world.claim_and_run("s-close", "close-anchor", "close-anchor").returncode == 0
    text = (world.artifacts / "summary.md").read_text()
    assert "It was done as 2 cards, approved at t1, t1." in text
    assert "### Card 1 of 2: passed at t1\n\nThe app prints fixed." in text
    assert "### Card 2 of 2: passed at t1\n\nThe app prints fixed and polished." in text
    assert "| `grep -q polished src/app.txt` | pass |" in text
    assert world.meta(ANCHOR)["lite.card.2.approved_attempt"] == "t1"


def test_cut_card_finish_seals_several_drafts_in_order(world: World) -> None:
    sealed_two(world)
    meta = world.meta(ANCHOR)
    assert meta["lite.cards"] == "2" and meta["lite.card"] == "1"
    assert meta["lite.kind"] == "bugfix,tdd-feature"
    assert meta["lite.card.1.kind"] == "bugfix" and meta["lite.card.2.kind"] == "tdd-feature"
    assert "grep -q fixed src/app.txt" in (world.card_dir(1) / "card.md").read_text()
    second = (world.card_dir(2) / "card.md").read_text()
    assert "grep -q polished src/app.txt" in second
    assert second.rstrip().endswith((PACK / "assets" / "kinds" / "tdd-feature.md").read_text().strip())
    assert "sealed 2 cards" in world.bead("s-cut")["close_reason"]


def test_one_card_of_one_kind_records_the_plain_kind(world: World) -> None:
    sealed(world)
    meta = world.meta(ANCHOR)
    assert meta["lite.cards"] == "1" and meta["lite.kind"] == "bugfix"
    assert not any(key.startswith("lite.card.") for key in meta)


def test_cut_card_finish_reports_the_errors_of_every_card_by_number(world: World) -> None:
    prepared(world)
    world.draft(1).write_text(CARD.replace("## Goal", "## Goals"))
    world.draft(2).write_text(CARD_2.replace('id = "st-1"', 'id = "st-9"'))
    result = world.claim_and_run("s-cut", "cut-card", "cut-card-finish")
    assert result.returncode == 1
    assert "card 1: missing section '## Goal'" in result.stderr
    assert "card 2: the card id must be st-1, not st-9" in result.stderr
    assert world.bead("s-cut")["status"] == "in_progress"
    assert "lite.cards" not in world.meta(ANCHOR)


def test_cut_card_finish_checks_context_quotes_in_every_card(world: World) -> None:
    prepared(world)
    world.draft(1).write_text(CARD)
    world.draft(2).write_text(CARD_2.replace("## Context\n", "## Context\n\n```\nmade up line\n```\n"))
    result = world.claim_and_run("s-cut", "cut-card", "cut-card-finish")
    assert result.returncode == 1 and "card 2: '## Context' code must quote the repository" in result.stderr


def test_cut_card_finish_refuses_a_gap_in_the_numbering(world: World) -> None:
    prepared(world)
    world.draft(1).write_text(CARD)
    world.draft(3).write_text(CARD_2)
    result = world.claim_and_run("s-cut", "cut-card", "cut-card-finish")
    assert result.returncode == 1 and "missing 2.md" in result.stderr
    assert world.bead("s-cut")["status"] == "in_progress"


def test_cut_card_finish_refuses_a_stray_file_among_the_drafts(world: World) -> None:
    prepared(world)
    world.draft(1).write_text(CARD)
    (world.artifacts / "drafts" / "notes.md").write_text("thinking")
    result = world.claim_and_run("s-cut", "cut-card", "cut-card-finish")
    assert result.returncode == 1 and "notes.md is not a card draft" in result.stderr


def test_cut_card_finish_needs_a_draft(world: World) -> None:
    prepared(world)
    result = world.claim_and_run("s-cut", "cut-card", "cut-card-finish")
    assert result.returncode == 1 and "no card drafts in" in result.stderr


def test_cut_card_finish_refuses_more_cards_than_the_cap(world: World) -> None:
    prepared(world)
    for number in range(1, 12):
        world.draft(number).write_text(CARD)
    result = world.claim_and_run("s-cut", "cut-card", "cut-card-finish")
    assert result.returncode == 1 and "11 cards; the cap is 10" in result.stderr


def test_cut_card_start_offers_several_cards(world: World) -> None:
    prepared(world)
    result = world.claim_and_run("s-cut", "cut-card", "cut-card-start")
    assert result.returncode == 0, result.stderr
    assert "1.md, 2.md, ... (at most 10)" in result.stdout


def test_approving_a_card_with_cards_left_moves_to_the_next_card_at_t1(world: World) -> None:
    sealed_two(world)
    commit = pass_first_card(world)
    assert output(world, "s-ver-c1") == nxt("t1")
    assert world.meta("s-ver-c1")["gc.outcome"] == "pass"
    assert "card 1 of 2 t1 approve" in world.bead("s-ver-c1")["close_reason"]
    meta = world.meta(ANCHOR)
    assert meta["lite.card"] == "2"
    assert meta["lite.card.2.base_commit"] == commit
    assert meta["lite.card.1.attempt.t1"] == "approved" and meta["lite.card.1.passed_tier"] == "t1"
    assert "lite.passed_tier" not in meta and "lite.attempt.t1" not in meta
    assert "lite.card.1.card_overlap.t1" in meta and "lite.card.1.files_touched.t1" in meta
    assert world.meta("s-att-c1")["lite.card"] == "1" and world.meta("s-ver-c1")["lite.card"] == "1"
    assert git(world.worktree, "log", "-1", "--format=%s") == "make the t1 change"
    assert attempt_trailer(world.worktree) == "1/2 t1"
    assert (world.card_dir(1) / "attempts" / "t1" / "report.md").exists()


def test_land_refuses_an_item_whose_last_card_has_not_passed(world: World) -> None:
    sealed_two(world)
    pass_first_card(world)
    result = world.claim_and_run("s-land", "land", "land")
    assert result.returncode == 0
    assert world.meta("s-land")["gc.outcome"] == "fail"
    assert "no approved attempt" in world.bead("s-land")["close_reason"]


def test_the_next_card_starts_from_the_previous_card_and_says_so(world: World) -> None:
    sealed_two(world)
    commit = pass_first_card(world)
    started = world.claim_and_run("s-att-c2", "attempt", "attempt-start", tier="t1")
    assert started.returncode == 0, started.stderr
    assert git(world.worktree, "rev-parse", "HEAD") == commit
    assert "Attempt T1 for st-1, card 2 of 2." in started.stdout
    assert str(world.card_dir(2) / "card.md") in started.stdout
    assert "Cards 1 to 1 are" in started.stdout
    assert "did not pass" not in started.stdout and "not approved" not in started.stdout


def test_the_last_card_lands_every_card_and_records_the_highest_tier(world: World) -> None:
    sealed_two(world)
    first = pass_first_card(world)
    attempted(world, "t1", "fixed\n", name="s-att-c2")
    assert verified(world, "t1", name="s-ver-c2").returncode == 0
    assert output(world, "s-ver-c2") == nxt("t1", round_=2)
    assert world.meta(ANCHOR)["lite.card.2.last_rejected"] == "t1"
    findings = world.card_dir(2) / "attempts" / "t1" / "findings.md"
    assert "## card-done" in findings.read_text()
    attempted(world, "t1", "fixed\n", round_="2", name="s-att-c2r")
    assert verified(world, "t1", "2", name="s-ver-c2r").returncode == 0
    assert output(world, "s-ver-c2r") == nxt("t2")
    started = world.claim_and_run("s-att-c2t2", "attempt", "attempt-start", tier="t2")
    assert started.returncode == 0, started.stderr
    assert git(world.worktree, "rev-parse", "HEAD") == first
    assert "reset to where card 2 of 2 starts" in started.stdout
    (world.worktree / "src" / "app.txt").write_text("fixed\npolished\n")
    assert world.run("attempt-finish", "--subject", "change the app", "--summary", "t2 polish").returncode == 0
    result = verified(world, "t2", name="s-ver-c2t2")
    assert result.returncode == 0, result.stderr
    assert "This is card 2 of 2" in result.stdout
    diff = (world.card_dir(2) / "attempts" / "t2" / "attempt.diff").read_text()
    assert "+polished" in diff and "+fixed" not in diff
    assert world.run("verdict", "approve").returncode == 0
    assert output(world, "s-ver-c2t2") == nxt("land")
    meta = world.meta(ANCHOR)
    assert meta["lite.card.2.passed_tier"] == "t2" and meta["lite.passed_tier"] == "t2"
    landed = world.claim_and_run("s-land", "land", "land")
    assert landed.returncode == 0, landed.stderr
    branch = f"refs/heads/lite/{ANCHOR}"
    assert git(world.rig, "rev-parse", branch) == git(world.worktree, "rev-parse", "HEAD")
    subjects = git(world.rig, "log", "--format=%s", f"main..{branch}").splitlines()
    assert subjects == ["change the app", "make the t1 change"]
    trailers = git(world.rig, "log", "--format=%(trailers:key=Lite-Attempt,valueonly)", f"main..{branch}")
    assert [line for line in trailers.splitlines() if line] == ["2/2 t2", "1/2 t1"]


def test_the_last_card_refuses_to_land_when_an_earlier_card_never_passed(world: World) -> None:
    sealed_two(world)
    pass_first_card(world)
    state = world.state
    del state["beads"][ANCHOR]["metadata"]["lite.card.1.passed_tier"]
    world.save(state)
    attempted(world, "t1", "fixed\npolished\n", name="s-att-c2")
    assert verified(world, "t1", name="s-ver-c2").returncode == 0
    result = world.run("verdict", "approve")
    assert result.returncode == 1 and "card 1 never passed" in result.stderr
    assert world.bead("s-ver-c2")["status"] != "closed"
    assert "lite.passed_tier" not in world.meta(ANCHOR)


def test_a_verify_step_retried_after_the_anchor_moved_on_keeps_its_card(world: World) -> None:
    sealed_two(world)
    attempted(world, "t1", "fixed\n", name="s-att-c1")
    assert verified(world, "t1", name="s-ver-c1").returncode == 0
    state = world.state
    state["beads"][ANCHOR]["metadata"].update({"lite.card": "2", "lite.card.2.base_commit": "0" * 40})
    world.save(state)
    approved = world.run("verdict", "approve")
    assert approved.returncode == 0, approved.stderr
    meta = world.meta(ANCHOR)
    assert meta["lite.card.1.attempt.t1"] == "approved"
    assert meta["lite.card.2.base_commit"] == world.meta("s-att-c1")["lite.attempt_commit"]


def test_t3_mail_names_the_card(world: World) -> None:
    sealed_two(world)
    attempted(world, "t2", "fixed\n", name="s-att-c1")
    assert verified(world, "t2", name="s-ver-c1").returncode == 0
    assert world.run("verdict", "correct", "--reason", "src/app.txt:1 wrong").returncode == 0
    assert "failed at t1 and t2 on card 1 of 2" in world.state["mail"][0]["body"]


def test_an_item_cut_before_cards_were_numbered_keeps_its_root_card(world: World) -> None:
    prepared(world)
    sealed_text = cards.seal(CARD, (PACK / "assets" / "kinds" / "bugfix.md").read_text())
    assert isinstance(sealed_text, Ok)
    (world.artifacts / "card.md").write_text(sealed_text.value)
    attempted(world, "t1", "fixed\n")
    assert verified(world, "t1").returncode == 0
    assert world.run("verdict", "approve").returncode == 0
    assert output(world, "s-ver-t1") == nxt("land")
    meta = world.meta(ANCHOR)
    assert meta["lite.passed_tier"] == "t1" and meta["lite.attempt.t1"] == "approved"
    assert (world.artifacts / "attempts" / "t1" / "report.md").exists()
    assert not (world.artifacts / "cards").exists()
    assert "lite.card" not in world.meta("s-ver-t1")


def test_cut_card_start_clears_drafts_of_an_earlier_run_but_not_its_own(world: World) -> None:
    prepared(world)
    world.draft(2).write_text("left by an earlier run")
    started = world.claim_and_run("s-cut", "cut-card", "cut-card-start")
    assert started.returncode == 0, started.stderr
    assert not (world.artifacts / "drafts").exists()
    assert world.meta("s-cut")["lite.cut_started"] == "true"
    world.draft(1).write_text(CARD)
    again = world.run("cut-card-start")
    assert again.returncode == 0, again.stderr
    assert world.draft(1).read_text() == CARD
    finished = world.run("cut-card-finish")
    assert finished.returncode == 0, finished.stderr
    assert world.meta(ANCHOR)["lite.cards"] == "1"


def test_cut_card_start_moves_an_earlier_runs_cards_aside_and_keeps_its_own(world: World) -> None:
    prepared(world)
    old_attempt = world.artifacts / "cards" / "3" / "attempts" / "t1" / "report.md"
    old_attempt.parent.mkdir(parents=True)
    old_attempt.write_text("an earlier run's report")
    started = world.claim_and_run("s-cut", "cut-card", "cut-card-start")
    assert started.returncode == 0, started.stderr
    assert not (world.artifacts / "cards").exists()
    kept = list((world.artifacts / "earlier").glob("*/cards/3/attempts/t1/report.md"))
    assert len(kept) == 1 and kept[0].read_text() == "an earlier run's report"
    world.draft(1).write_text(CARD)
    finished = world.run("cut-card-finish")
    assert finished.returncode == 0, finished.stderr
    assert (world.card_dir(1) / "card.md").exists() and not world.card_dir(3).exists()


# --- profiling records ---------------------------------------------------------

STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
T1_SLOT = {"GC_PROVIDER": "lite-t1"}
REVIEW_SLOT = {"GC_PROVIDER": "lite-card-review-t1"}


def restarted_session(world: World, step: str, name: str) -> dict[str, str]:
    """Put ``step`` back in the claim queue and claim it as session ``name``, as gc does after a restart."""
    state = world.state
    state["claim_queue"] = [step]
    world.save(state)
    env = {"GC_SESSION_ID": name, "BEADS_ACTOR": ME}
    claimed = world.run("claim", env=env)
    assert claimed.returncode == 0, claimed.stderr
    return env


def test_an_attempt_records_its_session_slot_and_times(world: World) -> None:
    sealed(world)
    started = world.claim_and_run("s-att-t1", "attempt", "attempt-start", tier="t1", env=T1_SLOT)
    assert started.returncode == 0, started.stderr
    meta = world.meta(ANCHOR)
    assert meta["lite.attempt.t1.executor_sessions"] == ME
    assert meta["lite.attempt.t1.executor_provider"] == "lite-t1"
    assert STAMP.fullmatch(meta["lite.attempt.t1.started_at"])
    assert "lite.attempt.t1.finished_at" not in meta
    (world.worktree / "src" / "app.txt").write_text("fixed\n")
    assert world.run("attempt-finish", "--subject", "change the app", "--summary", "fixed it", env=T1_SLOT).returncode == 0
    meta = world.meta(ANCHOR)
    assert STAMP.fullmatch(meta["lite.attempt.t1.finished_at"])
    assert meta["lite.attempt.t1.finished_at"] >= meta["lite.attempt.t1.started_at"]


def test_a_blocked_attempt_records_when_it_finished(world: World) -> None:
    sealed(world)
    world.claim_and_run("s-att-t1", "attempt", "attempt-start", tier="t1")
    assert world.run("attempt-finish", "--blocker", "work", "--blocked", "the file is generated").returncode == 0
    assert STAMP.fullmatch(world.meta(ANCHOR)["lite.attempt.t1.finished_at"])


def test_a_session_without_a_slot_records_no_provider(world: World) -> None:
    sealed(world)
    attempted(world, "t1", "fixed\n")
    assert verified(world, "t1").returncode == 0
    meta = world.meta(ANCHOR)
    assert meta["lite.attempt.t1.executor_sessions"] == ME
    assert meta["lite.attempt.t1.reviewer_sessions"] == ME
    assert not any(key.endswith("_provider") for key in meta)


def test_a_restarted_executor_is_listed_and_keeps_the_start_time(world: World) -> None:
    sealed(world)
    assert world.claim_and_run("s-att-t1", "attempt", "attempt-start", tier="t1").returncode == 0
    started_at = world.meta(ANCHOR)["lite.attempt.t1.started_at"]
    env = restarted_session(world, "s-att-t1", "lite-session-2")
    again = world.run("attempt-start", env={**env, **T1_SLOT})
    assert again.returncode == 0, again.stderr
    assert "already started" in again.stdout
    meta = world.meta(ANCHOR)
    assert meta["lite.attempt.t1.executor_sessions"] == f"{ME},lite-session-2"
    assert meta["lite.attempt.t1.executor_provider"] == "lite-t1"
    assert meta["lite.attempt.t1.started_at"] == started_at


def test_a_session_that_runs_attempt_start_twice_is_listed_once(world: World) -> None:
    sealed(world)
    assert world.claim_and_run("s-att-t1", "attempt", "attempt-start", tier="t1").returncode == 0
    assert world.run("attempt-start").returncode == 0
    assert world.meta(ANCHOR)["lite.attempt.t1.executor_sessions"] == ME


def test_a_review_records_its_session_slot_done_when_time_and_verdict_time(world: World) -> None:
    sealed(world)
    attempted(world, "t1", "fixed\n")
    result = world.claim_and_run("s-ver-t1", "verify", "verify", tier="t1", env=REVIEW_SLOT)
    assert result.returncode == 0, result.stderr
    meta = world.meta(ANCHOR)
    assert meta["lite.attempt.t1.reviewer_sessions"] == ME
    assert meta["lite.attempt.t1.reviewer_provider"] == "lite-card-review-t1"
    assert STAMP.fullmatch(meta["lite.attempt.t1.review_started_at"])
    assert meta["lite.attempt.t1.done_when_seconds"] == "0"
    assert "lite.attempt.t1.verified_at" not in meta
    assert world.run("verdict", "approve").returncode == 0
    meta = world.meta(ANCHOR)
    assert STAMP.fullmatch(meta["lite.attempt.t1.verified_at"])
    assert meta["lite.attempt.t1.verified_at"] >= meta["lite.attempt.t1.review_started_at"]


def test_a_slow_done_when_records_its_wall_time_and_the_first_review_start(world: World) -> None:
    sealed(world, slow_card(world, ""))
    attempted(world, "t1", "fixed\n")
    first = world.claim_and_run("s-ver-t1", "verify", "verify", tier="t1", env=SHORT_WAIT)
    assert "still running" in first.stdout
    meta = world.meta(ANCHOR)
    review_started_at = meta["lite.attempt.t1.review_started_at"]
    assert "lite.attempt.t1.done_when_seconds" not in meta
    env = restarted_session(world, "s-ver-t1", "lite-session-2")
    second = world.run("verify", env=env)
    assert second.returncode == 0, second.stderr
    assert "Every check passed" in second.stdout
    meta = world.meta(ANCHOR)
    assert int(meta["lite.attempt.t1.done_when_seconds"]) >= 2
    assert meta["lite.attempt.t1.review_started_at"] == review_started_at
    assert meta["lite.attempt.t1.reviewer_sessions"] == f"{ME},lite-session-2"


def test_failed_checks_record_the_verdict_time_without_a_review(world: World) -> None:
    sealed(world)
    attempted(world, "t1", "broken\n")
    assert verified(world, "t1").returncode == 0
    meta = world.meta(ANCHOR)
    assert meta["lite.attempt.t1"].startswith("correct: failed checks")
    assert STAMP.fullmatch(meta["lite.attempt.t1.verified_at"])


def test_a_blocked_attempt_records_no_done_when_time(world: World) -> None:
    sealed(world)
    world.claim_and_run("s-att-t1", "attempt", "attempt-start", tier="t1")
    assert world.run("attempt-finish", "--blocker", "work", "--blocked", "the file is generated").returncode == 0
    assert verified(world, "t1").returncode == 0
    meta = world.meta(ANCHOR)
    assert "lite.attempt.t1.done_when_seconds" not in meta
    assert STAMP.fullmatch(meta["lite.attempt.t1.verified_at"])


def test_a_retry_keeps_its_own_records(world: World) -> None:
    sealed(world)
    attempted(world, "t1", "broken\n")
    assert verified(world, "t1").returncode == 0
    attempted(world, "t1", "fixed\n", round_="2")
    assert verified(world, "t1", round_="2").returncode == 0
    meta = world.meta(ANCHOR)
    for key in ("t1", "t1.r2"):
        assert STAMP.fullmatch(meta[f"lite.attempt.{key}.started_at"])
        assert STAMP.fullmatch(meta[f"lite.attempt.{key}.finished_at"])
        assert meta[f"lite.attempt.{key}.executor_sessions"] == ME
    assert meta["lite.attempt.t1.r2.done_when_seconds"] == "0"


def test_a_split_item_records_each_card_under_its_number(world: World) -> None:
    sealed_two(world)
    pass_first_card(world)
    meta = world.meta(ANCHOR)
    for suffix in ("started_at", "finished_at", "review_started_at", "verified_at", "done_when_seconds"):
        assert f"lite.card.1.attempt.t1.{suffix}" in meta
        assert f"lite.attempt.t1.{suffix}" not in meta
    assert meta["lite.card.1.attempt.t1.executor_sessions"] == ME


# --- budgets, corrections and restarts ----------------------------------------------


def budgeted(world: World, **settings: str) -> None:
    """Seal the standard card for an item slung with ``--var lite_<tier>_<kind>=<n>`` for each setting."""
    state = world.state
    state["beads"][ROOT]["metadata"].update({f"gc.var.lite_{name}": value for name, value in settings.items()})
    world.save(state)
    sealed(world)


def reviewed(world: World, tier: str, content: str, verdict: str, number: str = "", round_: str = "") -> str:
    """Run one attempt and its review to ``verdict``; return the verify step's id."""
    attempted(world, tier, content, number=number, round_=round_)
    step = f"s-ver-{tier}{number}{round_}"
    result = verified(world, tier, number=number, round_=round_)
    assert "Every check passed" in result.stdout, result.stdout + result.stderr
    args = ["verdict", verdict] + ([] if verdict == "approve" else ["--reason", f"src/app.txt:1 {verdict} please"])
    recorded = world.run(*args)
    assert recorded.returncode == 0, recorded.stderr
    return step


def test_restart_starts_the_next_attempt_from_the_base_with_every_rounds_findings(world: World) -> None:
    budgeted(world, t1_attempts="2")
    attempted(world, "t1", "broken\n", extra={"src/other.txt": "x\n"})
    assert verified(world, "t1").returncode == 0
    assert output(world, "s-ver-t1") == nxt("t1", round_=2)
    step = reviewed(world, "t1", "fixed\nwrong idea\n", "restart", round_="2")
    assert output(world, step) == nxt("t1", attempt=2)
    meta = world.meta(ANCHOR)
    assert meta["lite.attempt.t1.r2"] == "restart: review: src/app.txt:1 restart please"
    assert meta["lite.last_rejected"] == "t1.r2"
    assert world.meta(step)["lite.verdict"] == "restart"
    started = world.claim_and_run("s-att-t1a2", "attempt", "attempt-start", tier="t1", number="2")
    assert started.returncode == 0, started.stderr
    assert "Attempt T1.A2 for st-1." in started.stdout
    assert git(world.worktree, "rev-parse", "HEAD") == meta["lite.base_commit"]
    assert not (world.worktree / "src" / "other.txt").exists()
    for key in ("t1", "t1.r2"):
        assert str(world.card_dir() / "attempts" / key / "findings.md") in started.stdout
    assert "restart please" in (world.card_dir() / "attempts" / "t1.r2" / "findings.md").read_text()


def test_correct_runs_every_round_the_budget_allows_before_restarting(world: World) -> None:
    budgeted(world, t1_rounds="3", t1_attempts="2")
    step = reviewed(world, "t1", "fixed\none\n", "correct")
    assert output(world, step) == nxt("t1", round_=2)
    step = reviewed(world, "t1", "fixed\ntwo\n", "correct", round_="2")
    assert output(world, step) == nxt("t1", round_=3)
    step = reviewed(world, "t1", "fixed\nthree\n", "correct", round_="3")
    assert output(world, step) == nxt("t1", attempt=2)
    assert world.meta(ANCHOR)["lite.attempt.t1.r3"] == "correct: review: src/app.txt:1 correct please"


def test_the_same_check_failing_twice_in_a_row_restarts_the_attempt(world: World) -> None:
    budgeted(world, t1_rounds="3", t1_attempts="2")
    attempted(world, "t1", "still broken\n")
    assert verified(world, "t1").returncode == 0
    assert world.meta(ANCHOR)["lite.attempt.t1.failed_checks"] == "card-done"
    attempted(world, "t1", "still broken, again\n", round_="2")
    assert verified(world, "t1", round_="2").returncode == 0
    assert output(world, "s-ver-t12") == nxt("t1", attempt=2)
    record = world.meta(ANCHOR)["lite.attempt.t1.r2"]
    assert record == "restart: failed checks: card-done (again after the previous round: card-done)"


def test_a_different_check_failing_in_the_next_round_asks_for_another_correction(world: World) -> None:
    budgeted(world, t1_rounds="3")
    attempted(world, "t1", "still broken\n")
    assert verified(world, "t1").returncode == 0
    attempted(world, "t1", "fixed\n", extra={"tests/app_test.txt": "#[test]\n#[ignore]\nfn works() {}\n"}, round_="2")
    assert verified(world, "t1", round_="2").returncode == 0
    assert world.meta(ANCHOR)["lite.attempt.t1.r2.failed_checks"] == "no-skip-markers"
    assert output(world, "s-ver-t12") == nxt("t1", round_=3)


def test_a_blocker_escalates_past_the_attempts_left(world: World) -> None:
    budgeted(world, t1_attempts="3", t1_rounds="3")
    world.claim_and_run("s-att-t1", "attempt", "attempt-start", tier="t1")
    assert world.run("attempt-finish", "--blocker", "work", "--blocked", "the file is generated").returncode == 0
    assert verified(world, "t1").returncode == 0
    assert output(world, "s-ver-t1") == nxt("t2")
    assert world.meta(ANCHOR)["lite.attempt.t1"] == "restart: failed checks: executor"


def test_later_t3_sessions_open_no_second_gate_and_mail_nobody(world: World) -> None:
    budgeted(world, t3_rounds="2", t3_attempts="2")
    step = reviewed(world, "t3", "fixed\nclose\n", "correct")
    assert output(world, step) == nxt("t3", round_=2)
    step = reviewed(world, "t3", "fixed\nfar\n", "restart", round_="2")
    assert output(world, step) == nxt("t3", attempt=2)
    assert "mail" not in world.state


def test_the_end_of_a_wider_t3_budget_blocks_and_mails_once(world: World) -> None:
    budgeted(world, t3_attempts="2")
    reviewed(world, "t3", "fixed\na\n", "restart")
    step = reviewed(world, "t3", "fixed\nb\n", "correct", number="2")
    assert output(world, step) == {"next": []}
    assert world.meta(step)["gc.outcome"] == "fail"
    mail = world.state["mail"]
    assert [m["subject"] for m in mail] == ["blocked: st-1"]
    assert "Last finding (t3.a2): review: src/app.txt:1 correct please" in mail[0]["body"]


@pytest.mark.parametrize("choice", ["correct", "restart"])
def test_correct_and_restart_need_a_reason(world: World, choice: str) -> None:
    sealed(world)
    attempted(world, "t1", "fixed\n")
    assert verified(world, "t1").returncode == 0
    refused = world.run("verdict", choice)
    assert refused.returncode == 1 and f"{choice} needs --reason" in refused.stderr
    blank = world.run("verdict", choice, "--reason", "  ")
    assert blank.returncode == 1
    assert "gc.output_json" not in world.meta("s-ver-t1")


def test_reject_is_no_longer_a_verdict(world: World) -> None:
    sealed(world)
    attempted(world, "t1", "fixed\n")
    assert verified(world, "t1").returncode == 0
    refused = world.run("verdict", "reject", "--reason", "x")
    assert refused.returncode == 2


def test_verify_offers_the_three_verdicts(world: World) -> None:
    sealed(world)
    attempted(world, "t1", "fixed\n")
    result = verified(world, "t1")
    for choice in ("approve", "correct --reason", "restart --reason"):
        assert f"gc superpowers-lite verdict {choice}" in result.stdout
    assert "reject" not in result.stdout
