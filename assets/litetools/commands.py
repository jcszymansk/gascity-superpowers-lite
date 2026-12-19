"""The pack commands, one function per ``gc superpowers-lite <name>``.

Agents never manage beads themselves. Each command checks that the claimed
step is the kind it expects (``lite.step``), does its deterministic work, and
closes only that step. Per-item state lives on the source anchor.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import logging
import re
import shutil
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path

from litetools import card as cards
from litetools import budget, checks, donewhen, gitops
from litetools import summary as summaries
from litetools import report as reports
from litetools.context import (
    CardLayout,
    CardRef,
    Env,
    Item,
    Layout,
    card_at,
    card_ref,
    claimed_bead_id,
    forget_claim,
    layout_for,
    resolve_item,
    save_claim,
    step_attempt,
)
from litetools.gc import Bead, Gc
from litetools.ladder import (
    Action,
    Attempt,
    Blocker,
    Decision,
    Gate,
    Tier,
    TierLimits,
    Verdict,
    attempt_of,
    decide,
    escalated,
    first_attempt,
    highest,
    parse_attempt,
    parse_gate,
    past_gate,
)
from litetools.result import Err, Ok, Result

log = logging.getLogger(__name__)

DONE_WHEN_TIMEOUT_SECONDS = 15 * 60
BASE_CHECKED = "lite.base_checked"
"""Set when the item's cards were cut knowing ``## Baseline``. A card cut
before it has no way to explain a command that fails at its base, so its
base check would block a sound card."""
OPEN_STATUSES = ("open", "in_progress")
GATE = "lite.gate"
"""The kind of the human gate the item waits at (``t3`` or ``card``), set when
verify opens it and removed when the gate is passed or the item abandoned."""
GATE_RECORDS = (GATE, "lite.gate_card", "lite.blocked_at")
"""What the anchor records about the open gate: its kind, the card it stopped
and the attempt that stopped it."""
RESUME_TIER = "lite.resume_tier"
"""The tier ``resume`` chose for the attempt after the gate, read by the
approval step and removed by it."""
LITE_BUILD = "superpowers-lite-build"
_DRAFT_NAME = re.compile(r"(?P<number>[1-9][0-9]*)\.md")


@dataclass(frozen=True, slots=True)
class Ctx:
    """What every command runs with.

    Attributes:
        env: The agent environment.
        gc: The gc CLI.
    """

    env: Env
    gc: Gc


@dataclass(frozen=True, slots=True)
class Done:
    """A command's successful result.

    Attributes:
        message: Printed to stdout for the agent.
        drain: True when the command closed the session's step, so the CLI
            acknowledges the drain after printing.
    """

    message: str
    drain: bool = False


Outcome = Result[Done, str]


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write(path: Path, text: str) -> Result[None, str]:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    except OSError as error:
        return Err(f"could not write {path}: {error}")
    return Ok(None)


def _read(path: Path) -> Result[str, str]:
    try:
        return Ok(path.read_text(encoding="utf-8"))
    except OSError as error:
        return Err(f"could not read {path}: {error}")


def _claimed_step(ctx: Ctx, expected: str) -> Result[Item, str]:
    bead_id = claimed_bead_id(ctx.env)
    if isinstance(bead_id, Err):
        return bead_id
    step = ctx.gc.show(bead_id.value)
    if isinstance(step, Err):
        return step
    bead = step.value
    if bead.status not in OPEN_STATUSES:
        return Err(f"claimed step {bead.bead_id} is {bead.status}; claim again")
    if bead.assignee and bead.assignee not in ctx.env.identities:
        return Err(f"claimed step {bead.bead_id} is assigned to {bead.assignee}, not to this session")
    if bead.meta("lite.step") != expected:
        return Err(
            f"claimed step {bead.bead_id} is a '{bead.meta('lite.step') or 'non-lite'}' step; "
            f"this command handles '{expected}' steps"
        )
    return resolve_item(ctx.gc, bead)


def _close_step(
    ctx: Ctx, step: Bead, outcome: str, reason: str, extra: dict[str, str] | None = None
) -> Result[None, str]:
    values = {"gc.outcome": outcome, **(extra or {})}
    updated = ctx.gc.set_metadata(step.bead_id, values)
    if isinstance(updated, Err):
        return updated
    closed = ctx.gc.close(step.bead_id, reason)
    if isinstance(closed, Err):
        return closed
    after = ctx.gc.show(step.bead_id)
    if isinstance(after, Err):
        return after
    if after.value.status != "closed":
        return Err(f"step {step.bead_id} is still {after.value.status} after closing")
    forget_claim(ctx.env)
    log.info("closed step %s with gc.outcome=%s: %s", step.bead_id, outcome, reason)
    return Ok(None)


class Role(Enum):
    """Who works on an attempt, as named in its records."""

    EXECUTOR = "executor"
    REVIEWER = "reviewer"


def _attempt_records(ref: CardRef, attempt: Attempt) -> str:
    """Return the anchor key an attempt's records start with: ``lite.attempt.t1``, ``lite.card.2.attempt.t1``."""
    return f"{ref.prefix}attempt.{attempt.key}"


def _session_records(ctx: Ctx, anchor: Bead, records: str, role: Role) -> dict[str, str]:
    """Return what the anchor learns about this session working ``role`` on an attempt.

    ``<records>.<role>_sessions`` lists every session that worked the role, in
    order, so a session gc restarted shows up as a second entry, and
    ``<records>.<role>_provider`` names the slot, which ties the attempt to a model.
    """
    key = f"{records}.{role.value}_sessions"
    known = [name for name in anchor.meta(key).split(",") if name]
    values = {} if ctx.env.session in known else {key: ",".join([*known, ctx.env.session])}
    if ctx.env.provider:
        values[f"{records}.{role.value}_provider"] = ctx.env.provider
    return values


def _record(ctx: Ctx, anchor: Bead, values: dict[str, str]) -> Result[None, str]:
    """Write profiling records on the anchor, if there are any."""
    if not values:
        return Ok(None)
    log.debug("recording on %s: %s", anchor.bead_id, values)
    return ctx.gc.set_metadata(anchor.bead_id, values)


def _layout(ctx: Ctx, item: Item) -> Layout:
    return layout_for(ctx.env, item.anchor.bead_id)


def _workdir(item: Item) -> Result[Path, str]:
    raw = item.anchor.meta("work_dir")
    if not raw:
        return Err(f"source anchor {item.anchor.bead_id} has no work_dir; prepare-worktree did not run")
    path = Path(raw)
    return Ok(path) if path.is_dir() else Err(f"worktree {path} does not exist")


@dataclass(frozen=True, slots=True)
class CardScope:
    """The card a claimed attempt or verify step serves.

    Attributes:
        ref: Which card, of how many.
        files: The card's artifact files.
        base: The commit the card's work starts from: the item's base for the
            first card, the previous card's approved attempt for the others.
        card: The sealed card.
        revision: The card's revision the step works on, from 1.
    """

    ref: CardRef
    files: CardLayout
    base: str
    card: cards.Card
    revision: int = 1


def _card_base_key(number: int) -> str:
    return "lite.base_commit" if number == 1 else f"lite.card.{number}.base_commit"


def _card_scope(ctx: Ctx, item: Item) -> Result[CardScope, str]:
    """Resolve the claimed step's card and its revision, and pin both on the step.

    Pinning keeps the step on its card when it runs again after the anchor
    moved on to the next card, as a verify step does when its close fails
    after its decision was recorded, and on the revision it started with.
    """
    ref = card_ref(item.anchor, item.step)
    if isinstance(ref, Err):
        return ref
    base = item.anchor.meta(_card_base_key(ref.value.number))
    if not base:
        return Err(f"source anchor {item.anchor.bead_id} has no {_card_base_key(ref.value.number)}")
    files = _layout(ctx, item).card(ref.value)
    card = _sealed_card(files.card, item.anchor.bead_id)
    if isinstance(card, Err):
        return card
    raw_revision = item.step.meta("lite.revision") or item.anchor.meta(ref.value.revision_key) or "1"
    revision = _revision(raw_revision)
    if isinstance(revision, Err):
        return Err(f"step {item.step.bead_id} has {revision.error}")
    pins: dict[str, str] = {}
    if not ref.value.legacy and item.step.meta("lite.card") != str(ref.value.number):
        pins["lite.card"] = str(ref.value.number)
    if item.step.meta("lite.revision") != raw_revision:
        pins["lite.revision"] = raw_revision
    pinned = ctx.gc.set_metadata(item.step.bead_id, pins)
    if isinstance(pinned, Err):
        return pinned
    log.info("step %s works on %s of %s, revision %d", item.step.bead_id, ref.value.label, item.anchor.bead_id, revision.value)
    return Ok(CardScope(ref.value, files, base, card.value, revision.value))


def _revision(raw: str) -> Result[int, str]:
    if not raw.isascii() or not raw.isdigit() or int(raw) < 1:
        return Err(f"no valid card revision (got {raw!r})")
    return Ok(int(raw))


def _sealed_card(path: Path, anchor_id: str) -> Result[cards.Card, str]:
    text = _read(path)
    if isinstance(text, Err):
        return text
    parsed = cards.parse(text.value, require_checklist=True)
    if isinstance(parsed, Err):
        return Err("the sealed card is invalid: " + "; ".join(parsed.error))
    if parsed.value.card_id != anchor_id:
        return Err(f"the card is for {parsed.value.card_id}, not {anchor_id}")
    return parsed


# --- claim -------------------------------------------------------------------


def _release_drain_root(ctx: Ctx, bead: Bead) -> Result[None, str]:
    out = ctx.gc.bd(
        "update", bead.bead_id, f"--if-assignee={bead.assignee}", "--assignee=",
        "--unset-metadata=gc.claimed_at", "--unset-metadata=gc.session_id", "--unset-metadata=gc.session_name",
    )
    return out if isinstance(out, Err) else Ok(None)


def claim(ctx: Ctx) -> Outcome:
    """Claim one routed step and print what to do with it."""
    data = ctx.gc.claim()
    if isinstance(data, Err):
        return data
    action = data.value.get("action")
    if action == "drain":
        forget_claim(ctx.env)
        return Ok(Done("No work: you are drained. Exit now."))
    bead_id = data.value.get("bead_id")
    if action != "work" or not isinstance(bead_id, str) or not bead_id:
        return Err(f"gc hook --claim returned no work: {json.dumps(data.value)[:300]}")
    bead = ctx.gc.show(bead_id)
    if isinstance(bead, Err):
        return bead
    step = bead.value
    if step.meta("gc.kind") == "workflow" and not step.meta("gc.root_bead_id"):
        released = _release_drain_root(ctx, step)
        detail = "released it" if isinstance(released, Ok) else f"could not release it: {released.error}"
        return Ok(Done(f"Claimed {bead_id}, a drain item root, which is not work; {detail}. Exit now.", drain=True))
    if step.status not in OPEN_STATUSES or (step.assignee and step.assignee not in ctx.env.identities):
        return Err(f"claim verification failed for {bead_id}: status {step.status}, assignee {step.assignee}")
    routed = step.meta("gc.routed_to")
    if ctx.env.route and routed and routed != ctx.env.route:
        return Err(f"claim verification failed for {bead_id}: routed to {routed}, not {ctx.env.route}")
    saved = save_claim(ctx.env, bead_id)
    if isinstance(saved, Err):
        return saved
    failed = _failed_scope_member(ctx, step)
    if isinstance(failed, Err):
        return failed
    if failed.value:
        reason = f"skipped: an earlier step of this item failed: {failed.value}"
        closed = _close_step(ctx, step, "fail", reason)
        if isinstance(closed, Err):
            return closed
        return Ok(Done(f"Claimed {bead_id}, but {reason}. Closed it failed so gc aborts the item. Exit now.", drain=True))
    return Ok(Done(f"Claimed step {bead_id}: {step.title}\n\n{step.description.strip()}\n"))


def _failed_scope_member(ctx: Ctx, step: Bead) -> Result[str, str]:
    """Name a member of ``step``'s abort scope that already closed failed, or return "".

    gc's scope check aborts the rest of an item when a member closes with
    ``gc.outcome=fail``, but it reads the member once, when it closes, and has
    been seen to read it without the outcome (2026-11-18: a cut step closed
    uncuttable, the abort never ran, and executors claimed and refused the
    attempt for an hour). A step claimed after a failed sibling closes itself
    failed instead of working, which gives the scope check a second chance.
    """
    root_id, scope = step.meta("gc.root_bead_id"), step.meta("gc.scope_ref")
    if not root_id or not scope or step.meta("gc.on_fail") != "abort_scope":
        return Ok("")
    listed = ctx.gc.bd(
        "list", "--metadata-field", f"gc.root_bead_id={root_id}", "--metadata-field", f"gc.scope_ref={scope}",
        "--metadata-field", "gc.outcome=fail", "--status", "closed", "--include-ephemeral", "--limit", "0", "--json",
    )
    if isinstance(listed, Err):
        return listed
    try:
        failed = [(b["id"], b.get("title", "")) for b in json.loads(listed.value) if b["id"] != step.bead_id]
    except (json.JSONDecodeError, KeyError, TypeError):
        return Err("gc bd list printed unexpected JSON")
    if not failed:
        return Ok("")
    log.warning("step %s: scope %s of %s already failed at %s", step.bead_id, scope, root_id, failed[0][0])
    return Ok(f"{failed[0][0]} ({failed[0][1]})")


# --- prepare-worktree --------------------------------------------------------


def _default_branch(ctx: Ctx) -> Result[str, str]:
    rig = ctx.env.rig_root
    if gitops.git_ok(rig, "remote", "get-url", "origin"):
        head = gitops.git(rig, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
        if isinstance(head, Err):
            gitops.git(rig, "remote", "set-head", "origin", "--auto")
            head = gitops.git(rig, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
        if isinstance(head, Err):
            return Err("origin has no HEAD; run `git remote set-head origin --auto` in the rig")
        branch = head.value.strip().removeprefix("origin/")
        fetched = gitops.git(rig, "fetch", "--prune", "origin", branch)
        if isinstance(fetched, Err):
            return Err(f"fetching origin/{branch} failed: {fetched.error}")
        return Ok(branch)
    listing = ctx.gc.run("--city", str(ctx.env.city), "rig", "list", "--json")
    if isinstance(listing, Err):
        return listing
    try:
        rigs = json.loads(listing.value).get("rigs", [])
    except (json.JSONDecodeError, AttributeError):
        return Err("gc rig list printed unexpected JSON")
    branch = next((r.get("default_branch", "") for r in rigs if r.get("name") == ctx.env.rig), "")
    if not branch:
        return Err(f"rig {ctx.env.rig} has no origin remote and no default_branch")
    return Ok(str(branch))


def prepare_worktree(ctx: Ctx) -> Outcome:
    """Create the item's worktree on its target branch and record it on the anchor.

    Any failure closes the step as failed, so the item fails instead of stalling.
    """
    found = _claimed_step(ctx, "prepare-worktree")
    if isinstance(found, Err):
        return found
    prepared = _prepare(ctx, found.value)
    if isinstance(prepared, Err):
        return _fail(ctx, found.value.step, prepared.error)
    closed = _close_step(ctx, found.value.step, "pass", prepared.value)
    return closed if isinstance(closed, Err) else Ok(Done(f"Prepared: {prepared.value}.", drain=True))


def _resolve_budget(ctx: Ctx, item: Item) -> Result[budget.Budget, str]:
    """Resolve the item's ladder budget from its formula vars, the city env and the pack defaults."""
    formula_vars = {s.var_name: item.root.meta(f"gc.var.{s.var_name}") for s in budget.SETTINGS}
    resolved = budget.resolve(formula_vars, ctx.env.budget_env)
    if isinstance(resolved, Err):
        return Err("invalid ladder budget: " + "; ".join(resolved.error))
    log.info("item %s budget: %s", item.anchor.bead_id, resolved.value.summary())
    return Ok(resolved.value)


def _unlanded_blockers(anchor: Bead) -> list[str]:
    """Describe each ``blocks`` predecessor of ``anchor`` that is not done.

    A closed predecessor is done. Lite closes a work bead only once it has
    landed (``close_anchor``) and leaves a failed one open, so a closed bead
    whose ``lite.result`` is not ``landed`` was closed by a human after its
    item failed: that human decided the chain goes on without it. The drain
    starts an item only after its predecessors' items finish, so an open
    predecessor here is one whose item failed.
    """
    return [
        f"{b.bead_id} ({b.status}, lite.result={b.meta('lite.result') or 'none'})"
        for b in anchor.blocked_by
        if b.status != "closed"
    ]


def _discard_earlier_worktree(rig: Path, worktree: Path, anchor_id: str) -> Result[None, str]:
    """Remove the worktree an earlier item of ``anchor_id`` left, so the new item starts on the current target.

    An item that failed leaves its worktree behind, based on the target as it
    was then. Reusing it would build on a stale base, and land refuses an item
    whose target moved after it started. Uncommitted changes are never
    discarded: they stop the item. Commits no branch holds are kept under
    ``refs/lite/earlier/<anchor>/<time>``, as the cards of an earlier cut are.
    """
    common = gitops.git(worktree, "rev-parse", "--path-format=absolute", "--git-common-dir")
    rig_common = gitops.git(rig, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if isinstance(common, Err) or isinstance(rig_common, Err) or common.value != rig_common.value:
        return Err(f"{worktree} exists and is not a worktree of {rig}")
    clean = gitops.is_clean(worktree)
    if isinstance(clean, Err):
        return clean
    if not clean.value:
        return Err(f"{worktree} is left from an earlier run and has uncommitted changes; save or remove them")
    head = gitops.rev(worktree, "HEAD")
    if isinstance(head, Err):
        return head
    if not gitops.on_a_branch(rig, head.value):
        keep_ref = f"refs/lite/earlier/{anchor_id}/{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}"
        kept = gitops.git(rig, "update-ref", "-m", f"lite: earlier run of {anchor_id}", keep_ref, head.value, "")
        if isinstance(kept, Err):
            return kept
        log.info("kept the unlanded HEAD %s of %s as %s", head.value[:12], worktree, keep_ref)
    removed = gitops.remove_worktree(rig, worktree)
    if isinstance(removed, Err):
        return removed
    log.info("removed the worktree %s of an earlier run", worktree)
    return Ok(None)


def _prepare(ctx: Ctx, item: Item) -> Result[str, str]:
    rig = ctx.env.rig_root
    anchor = item.anchor
    unlanded = _unlanded_blockers(anchor)
    if unlanded:
        log.warning("item %s: predecessors did not land: %s", anchor.bead_id, ", ".join(unlanded))
        marked = ctx.gc.set_metadata(anchor.bead_id, {"lite.result": "skipped"})
        if isinstance(marked, Err):
            return marked
        return Err(f"skipped: {anchor.bead_id} is blocked by work that did not land: {', '.join(unlanded)}")
    resolved = _resolve_budget(ctx, item)
    if isinstance(resolved, Err):
        return resolved
    default = _default_branch(ctx)
    if isinstance(default, Err):
        return default
    target = anchor.meta("target")
    if not target and item.parent_convoy_id:
        parent = ctx.gc.show(item.parent_convoy_id)
        if isinstance(parent, Err):
            return parent
        target = parent.value.meta("target")
    target = target or f"lite/{anchor.bead_id}"
    if target == default.value:
        return Err(f"target {target} is the default branch; only a human merges into it")
    has_remote = gitops.git_ok(rig, "remote", "get-url", "origin")
    base_ref = (
        f"refs/heads/{target}"
        if gitops.git_ok(rig, "rev-parse", "--verify", "-q", f"refs/heads/{target}")
        else (f"origin/{default.value}" if has_remote else f"refs/heads/{default.value}")
    )
    base = gitops.rev(rig, base_ref)
    if isinstance(base, Err):
        return base
    worktree = ctx.env.city / ".gc" / "worktrees" / ctx.env.rig / anchor.bead_id
    if worktree.exists():
        discarded = _discard_earlier_worktree(rig, worktree, anchor.bead_id)
        if isinstance(discarded, Err):
            return discarded
    worktree.parent.mkdir(parents=True, exist_ok=True)
    added = gitops.git(rig, "worktree", "add", str(worktree), "--detach", base.value)
    if isinstance(added, Err):
        return added
    base_commit = base.value
    submodules = gitops.init_submodules(worktree)
    if isinstance(submodules, Err):
        return submodules
    log.info("item %s: target %s, base %s (%s)", anchor.bead_id, target, base_ref, base_commit)
    layout = _layout(ctx, item)
    recorded_meta = {
        "work_dir": str(worktree),
        "target": target,
        "lite.base_commit": base_commit,
        "lite.artifact_dir": str(layout.root),
        **resolved.value.metadata(),
    }
    for bead_id, values in ((anchor.bead_id, recorded_meta), (item.root.bead_id, {"lite.anchor_id": anchor.bead_id})):
        updated = ctx.gc.set_metadata(bead_id, values)
        if isinstance(updated, Err):
            return updated
    check = ctx.gc.show(anchor.bead_id)
    if isinstance(check, Err):
        return check
    if any(check.value.meta(k) != v for k, v in recorded_meta.items()):
        return Err(f"metadata on {anchor.bead_id} did not read back as written")
    layout.root.mkdir(parents=True, exist_ok=True)
    return Ok(f"worktree {worktree} on {target} at {base_commit}")


# --- base check --------------------------------------------------------------


def _proven_file(ctx: Ctx, commit: str, command: str) -> Path:
    key = hashlib.sha256(f"{commit}\0{command}".encode()).hexdigest()[:32]
    return ctx.env.city / ".gc" / "runtime" / "superpowers-lite" / "proven" / ctx.env.rig / f"{key}.json"


def _record_proven(ctx: Ctx, commit: str, outcomes: tuple[checks.CommandOutcome, ...]) -> None:
    """Remember which ``done_when`` commands passed at ``commit``, run by lite on a clean worktree.

    A later card starts where the card before it was approved, at the very
    commit its review just checked, and cards share their slow regression
    commands (the full test suite, the package build). Remembering the passes
    lets that card's base check skip them. Failures are never remembered: a
    failing command always runs again. A lost record only costs a rerun, so
    a write that fails is logged and ignored.
    """
    for outcome in outcomes:
        if not outcome.passed:
            continue
        path = _proven_file(ctx, commit, outcome.command)
        record = {"commit": commit, "command": outcome.command, "output": outcome.output, "proven_at": _now()}
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(record) + "\n", encoding="utf-8")
            tmp.replace(path)
        except OSError as error:
            log.warning("could not remember that %r passed at %s: %s", outcome.command, commit[:12], error)
            continue
        log.info("remembered that %r passed at %s", outcome.command, commit[:12])


def _proven_pass(ctx: Ctx, commit: str, command: str) -> checks.CommandOutcome | None:
    """Return ``command``'s remembered pass at ``commit``, or None when lite never saw it pass there."""
    path = _proven_file(ctx, commit, command)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        log.warning("unreadable proven record %s, running the command instead: %s", path, error)
        return None
    if not isinstance(data, dict) or data.get("commit") != commit or data.get("command") != command:
        log.warning("proven record %s names another commit or command; running the command instead", path)
        return None
    output = data.get("output")
    note = f"(passed at {commit[:12]} in an earlier lite check, {data.get('proven_at', '?')}; not run again)"
    return checks.CommandOutcome(command, 0, f"{note}\n{output if isinstance(output, str) else ''}")


def _base_plan(
    ctx: Ctx, workdir: Path, head: str, card: cards.Card
) -> tuple[dict[str, checks.CommandOutcome | None], donewhen.Spec | None]:
    """Split ``card``'s ``done_when`` at ``head`` into remembered passes and the run of the rest.

    Returns:
        Each command's remembered pass, or None for one that must run, and the
        run of those (None when every command already passed at ``head``).
    """
    proven = {command: _proven_pass(ctx, head, command) for command in card.done_when}
    remaining = tuple(command for command in card.done_when if proven[command] is None)
    if len(remaining) < len(card.done_when):
        log.info(
            "base %s: %d of %d done_when commands already passed there",
            head[:12], len(card.done_when) - len(remaining), len(card.done_when),
        )
    spec = donewhen.Spec(head, remaining, workdir, DONE_WHEN_TIMEOUT_SECONDS) if remaining else None
    return proven, spec


def _base_check(
    ctx: Ctx, workdir: Path, head: str, card: cards.Card, state: donewhen.State
) -> Result[checks.CheckResult | None, str]:
    """Run ``card``'s ``done_when`` at ``head``, before any work on it, and judge it against its Baseline.

    The run happens in the item worktree, which must sit at ``head`` and be
    clean; it is reset to ``head`` afterwards, since builds leave products.
    A command lite already saw pass at ``head`` is not run again.

    Returns:
        The base check, or None while the commands still run (a later call attaches).
    """
    proven, spec = _base_plan(ctx, workdir, head, card)
    ran: dict[str, checks.CommandOutcome] = {}
    if spec is not None:
        waited = donewhen.await_outcomes(state, spec, ctx.env.verify_wait_seconds)
        if isinstance(waited, Err):
            return waited
        if waited.value is None:
            log.info("done_when at the base %s still running in %s", head[:12], state.root)
            return Ok(None)
        restored = gitops.reset_to(workdir, head)
        if isinstance(restored, Err):
            return restored
        _record_proven(ctx, head, waited.value)
        ran = {outcome.command: outcome for outcome in waited.value}
    outcomes = tuple(proven[command] or ran[command] for command in card.done_when)
    result = checks.base_check(outcomes, card.baseline(), DONE_WHEN_TIMEOUT_SECONDS)
    log.info("base check at %s: %s", head[:12], "pass" if result.passed else "; ".join(result.details))
    return Ok(result)


def _base_running_text(state: donewhen.State, again: str) -> str:
    return "\n".join(
        [
            "The card's done_when commands are running at the base, in a process that survives this session.",
            f"Its log: {state.log_file}",
            f"Run `gc superpowers-lite {again}` again now, and keep doing so until it reports a result.",
            "Do not end your turn meanwhile: gc restarts a session that sits idle while it holds this step.",
        ]
    )


# --- cut-card ----------------------------------------------------------------


def cut_card_start(ctx: Ctx) -> Outcome:
    """Print the work bead and where to write its cards."""
    found = _claimed_step(ctx, "cut-card")
    if isinstance(found, Err):
        return found
    item = found.value
    workdir = _workdir(item)
    if isinstance(workdir, Err):
        return workdir
    template = _read(ctx.env.pack_dir / "assets" / "templates" / "card.md")
    if isinstance(template, Err):
        return template
    example = _read(ctx.env.pack_dir / "assets" / "templates" / "card-example.md")
    if isinstance(example, Err):
        return example
    layout = _layout(ctx, item)
    # The artifact directory belongs to the work bead, so a bead slung again
    # finds the drafts of its earlier run there. A restarted cutter session runs
    # this again on the same step and must keep the drafts it already wrote.
    if item.step.meta("lite.cut_started") != "true":
        cleared = _clear_drafts(layout)
        if isinstance(cleared, Err):
            return cleared
        archived = _archive_cards(layout)
        if isinstance(archived, Err):
            return archived
        marked = ctx.gc.set_metadata(item.step.bead_id, {"lite.cut_started": "true"})
        if isinstance(marked, Err):
            return marked
    kinds = ", ".join(kind.value for kind in cards.Kind)
    return Ok(
        Done(
            "\n".join(
                [
                    f"Work bead {item.anchor.bead_id}: {item.anchor.title}",
                    "",
                    item.anchor.description.strip() or "(no description)",
                    "",
                    f"Repository worktree (read it, change nothing): {workdir.value}",
                    f"Write the cards to: {layout.drafts}/",
                    f"  one card: {layout.draft(1)}",
                    f"  several, in the order they must be done: {layout.draft(1).name}, "
                    f"{layout.draft(2).name}, ... (at most {cards.MAX_CARDS})",
                    f"Kinds: {kinds}",
                    "",
                    "Card template:",
                    "",
                    template.value.replace("{id}", item.anchor.bead_id).strip(),
                    "",
                    "Example card, from another project. Copy its shape and level of detail, not its content:",
                    "",
                    example.value.strip(),
                ]
            )
        )
    )


def _clear_drafts(layout: Layout) -> Result[None, str]:
    """Remove the drafts an earlier run of the same work bead left behind."""
    try:
        if layout.drafts.is_dir():
            stale = sorted(layout.drafts.iterdir())
            if stale:
                log.info("removing %d stale drafts from %s", len(stale), layout.drafts)
            shutil.rmtree(layout.drafts)
    except OSError as error:
        return Err(f"could not clear the old drafts in {layout.drafts}: {error}")
    return Ok(None)


def _archive_cards(layout: Layout) -> Result[None, str]:
    """Move an earlier run's cards aside, so a new cut neither mixes with them nor loses their attempts.

    A bead dispatched again keeps its artifact directory. Without this, a cut
    into fewer cards left the old higher-numbered cards beside the new ones,
    and the new cards' attempts landed among the old attempts of the same key.
    """
    if not layout.cards.is_dir():
        return Ok(None)
    target = layout.earlier(datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"))
    try:
        target.mkdir(parents=True)
        layout.cards.rename(target / "cards")
    except OSError as error:
        return Err(f"could not move the earlier cards in {layout.cards} aside: {error}")
    log.info("moved the cards of an earlier run to %s", target)
    return Ok(None)


def _draft_paths(layout: Layout) -> Result[list[Path], list[str]]:
    """Return the cutter's drafts in card order, or every problem with the drafts directory.

    The drafts must be named ``1.md`` to ``<n>.md`` with no gap, because their
    numbers are the order the cards are done in.
    """
    try:
        entries = sorted(layout.drafts.iterdir()) if layout.drafts.is_dir() else []
    except OSError as error:
        return Err([f"could not list {layout.drafts}: {error}"])
    numbered: dict[int, Path] = {}
    errors: list[str] = []
    for entry in entries:
        match = _DRAFT_NAME.fullmatch(entry.name)
        if match is None or not entry.is_file():
            errors.append(f"{entry} is not a card draft; name the drafts 1.md, 2.md, ... and remove anything else")
        else:
            numbered[int(match.group("number"))] = entry
    if not numbered and not errors:
        errors.append(f"no card drafts in {layout.drafts}; write the first card to {layout.draft(1)}")
    if len(numbered) > cards.MAX_CARDS:
        errors.append(
            f"{len(numbered)} cards; the cap is {cards.MAX_CARDS}. A bead this large needs lite-build, "
            "so report it with --blocked"
        )
    gaps = sorted(set(range(1, max(numbered, default=0) + 1)) - set(numbered))
    if gaps:
        errors.append("the drafts must be numbered from 1 with no gap; missing " + ", ".join(f"{n}.md" for n in gaps))
    return Err(errors) if errors else Ok([numbered[n] for n in sorted(numbered)])


def _context_quote_errors(item: Item, drafts: list[cards.Card]) -> Result[list[str], str]:
    """Check every card's quoted code against the worktree, which must be untouched.

    A dirty worktree would let code the cutter wrote pass as existing code.
    """
    workdir = _workdir(item)
    if isinstance(workdir, Err):
        return workdir
    clean = gitops.is_clean(workdir.value)
    if isinstance(clean, Err):
        return clean
    if not clean.value:
        return Err(f"the cutter must change nothing, but {workdir.value} has changes; remove them and run this again")
    known = gitops.tracked_lines(workdir.value)
    if isinstance(known, Err):
        return known
    return Ok(
        [
            f"card {number}: {error}"
            for number, card in enumerate(drafts, start=1)
            for error in cards.unquoted_context_lines(card, known.value)
        ]
    )


def _fix_cards(errors: list[str]) -> Outcome:
    return Err("fix the cards and run this again:\n- " + "\n- ".join(errors))


def _kinds_metadata(sealed: list[cards.Card]) -> dict[str, str]:
    """The kind metadata of an item: ``lite.kind`` lists each kind once, in card order."""
    kinds = list(dict.fromkeys(card.kind.value for card in sealed))
    values = {"lite.kind": ",".join(kinds)}
    if len(sealed) > 1:
        values |= {f"lite.card.{n}.kind": card.kind.value for n, card in enumerate(sealed, start=1)}
    return values


def cut_card_finish(ctx: Ctx, blocked: str | None) -> Outcome:
    """Validate and seal the cutter's cards, then close the step.

    Returns an error listing every problem in every card when any is invalid;
    the step stays open so the cutter can fix the cards and run this again.
    """
    found = _claimed_step(ctx, "cut-card")
    if isinstance(found, Err):
        return found
    item = found.value
    if blocked is not None:
        if not blocked.strip():
            return Err("--blocked needs a reason")
        recorded = ctx.gc.set_metadata(item.anchor.bead_id, {"lite.result": "uncuttable"})
        if isinstance(recorded, Err):
            return recorded
        closed = _close_step(ctx, item.step, "fail", f"the work bead cannot become cards: {blocked.strip()}")
        return closed if isinstance(closed, Err) else Ok(Done("Closed: the item fails as uncuttable.", drain=True))
    layout = _layout(ctx, item)
    paths = _draft_paths(layout)
    if isinstance(paths, Err):
        return _fix_cards(paths.error)
    texts: list[str] = []
    parsed: list[cards.Card] = []
    errors: list[str] = []
    for number, path in enumerate(paths.value, start=1):
        text = _read(path)
        if isinstance(text, Err):
            return text
        card = cards.parse(text.value, require_checklist=False)
        if isinstance(card, Err):
            errors += [f"card {number}: {error}" for error in card.error]
            continue
        if card.value.card_id != item.anchor.bead_id:
            errors.append(f"card {number}: the card id must be {item.anchor.bead_id}, not {card.value.card_id}")
        texts.append(text.value)
        parsed.append(card.value)
    if errors:
        return _fix_cards(errors)
    # Only the first card's base exists now; a later card is checked when its
    # first attempt starts, on the commit the cards before it left.
    workdir = _workdir(item)
    if isinstance(workdir, Err):
        return workdir
    head = gitops.rev(workdir.value, "HEAD")
    if isinstance(head, Err):
        return head
    base_state = donewhen.State(layout.card(CardRef(1, len(parsed), False)).base_dir())
    _, base_spec = _base_plan(ctx, workdir.value, head.value, parsed[0])
    # The base run leaves build output in the worktree, which the quote check
    # would take for the cutter's writes. A run in progress is waited for, and
    # quotes are checked once it has finished and the worktree is reset; what
    # a finished run left is cleared before the check.
    in_progress = base_spec is not None and donewhen.running(base_state, base_spec, time.time())
    if not in_progress:
        if base_spec is not None and donewhen.started(base_state, base_spec):
            cleared = gitops.reset_to(workdir.value, head.value)
            if isinstance(cleared, Err):
                return cleared
        quoted = _context_quote_errors(item, parsed)
        if isinstance(quoted, Err):
            return quoted
        if quoted.value:
            return _fix_cards(quoted.value)
    based = _base_check(ctx, workdir.value, head.value, parsed[0], base_state)
    if isinstance(based, Err):
        return based
    if based.value is None:
        return Ok(Done(_base_running_text(base_state, "cut-card-finish")))
    if in_progress:
        quoted = _context_quote_errors(item, parsed)
        if isinstance(quoted, Err):
            return quoted
        if quoted.value:
            return _fix_cards(quoted.value)
    if not based.value.passed:
        return _fix_cards(
            [f"card 1: done_when at HEAD {head.value[:12]}: {detail}" for detail in based.value.details]
            + [
                "a command that fails at HEAD only because the card's work is missing needs a '## Baseline' "
                "line saying so; fix any other command, leave out a test that already fails, or, when the "
                "fix belongs to another change, report the bead with --blocked"
            ]
        )
    sealed_texts: list[str] = []
    for number, (draft_text, draft_card) in enumerate(zip(texts, parsed, strict=True), start=1):
        checklist = _read(cards.checklist_path(ctx.env.pack_dir, draft_card.kind))
        if isinstance(checklist, Err):
            return checklist
        sealed = cards.seal(draft_text, checklist.value)
        if isinstance(sealed, Err):
            return _fix_cards([f"card {number}: {error}" for error in sealed.error])
        sealed_texts.append(sealed.value)
    total = len(sealed_texts)
    for number, sealed_text in enumerate(sealed_texts, start=1):
        written = _write(layout.card(CardRef(number, total, False)).card, sealed_text)
        if isinstance(written, Err):
            return written
    recorded = ctx.gc.set_metadata(
        item.anchor.bead_id,
        {"lite.cards": str(total), "lite.card": "1", BASE_CHECKED: "true", **_kinds_metadata(parsed)},
    )
    if isinstance(recorded, Err):
        return recorded
    log.info("item %s: sealed %d cards in %s", item.anchor.bead_id, total, layout.root / "cards")
    what = "1 card" if total == 1 else f"{total} cards"
    closed = _close_step(ctx, item.step, "pass", f"sealed {what} ({_kinds_metadata(parsed)['lite.kind']}) in {layout.root / 'cards'}")
    return closed if isinstance(closed, Err) else Ok(Done(f"Sealed {what} in {layout.root / 'cards'}.", drain=True))


# --- attempt -----------------------------------------------------------------

MAX_SUBJECT_LENGTH = 72

CO_AUTHOR_PATTERN = re.compile(r"[^<>\n]*[^<>\s] <[^<>\s@]+@[^<>\s@]+>")
"""``Name <email>``, as git's ``Co-Authored-By`` trailer takes it."""

SUMMARY_TRAILER_PATTERN = re.compile(
    r"^\s*(co-authored-by|signed-off-by|bead|lite-attempt)\s*:", re.IGNORECASE | re.MULTILINE
)
"""A trailer line written into the summary, where git does not read it as a trailer."""


def _rejected_attempt(item: Item, ref: CardRef) -> Result[Attempt | None, str]:
    """Return the card's last attempt that was not approved, or None before the first."""
    key = item.anchor.meta(f"{ref.prefix}last_rejected")
    if not key:
        return Ok(None)
    parsed = parse_attempt(key)
    return parsed if isinstance(parsed, Err) else Ok(parsed.value)


def _tier_limits(item: Item, tier: Tier) -> Result[TierLimits, str]:
    """Return the attempts and rounds the item's recorded budget gives ``tier``."""
    recorded = budget.recorded(item.anchor.metadata)
    return recorded if isinstance(recorded, Err) else Ok(recorded.value.tier_limits(tier))


def _start_commit(layout: CardLayout, attempt: Attempt, previous: Attempt | None, base: str) -> Result[str, str]:
    """Return the commit a round starts from: the previous round's for a later round, else the card's base."""
    if attempt.round == 1:
        return Ok(base)
    expected = Attempt(attempt.tier, attempt.number, attempt.round - 1, attempt.revision)
    if previous != expected:
        return Err(f"round {attempt.key} needs {expected.key} not approved before it, got {previous.key if previous else 'none'}")
    text = _read(layout.report(previous))
    if isinstance(text, Err):
        return text
    report = reports.parse(text.value)
    if isinstance(report, Err):
        return Err(f"the report of {previous.key} is invalid: {report.error}")
    return Ok(report.value.commit or base)


def attempt_start(ctx: Ctx) -> Outcome:
    """Prepare the worktree and print the card and what earlier sessions on it left.

    An attempt's first round starts from the card's base and sees the
    findings and final diff of the attempt before it; a later round continues
    from the previous round's commit and sees its findings.
    """
    found = _claimed_step(ctx, "attempt")
    if isinstance(found, Err):
        return found
    item = found.value
    attempt_result = step_attempt(item.step)
    if isinstance(attempt_result, Err):
        return attempt_result
    attempt = attempt_result.value
    workdir = _workdir(item)
    if isinstance(workdir, Err):
        return workdir
    scope = _card_scope(ctx, item)
    if isinstance(scope, Err):
        return scope
    attempt = attempt.at_revision(scope.value.revision)
    ref, files = scope.value.ref, scope.value.files
    limits = _tier_limits(item, attempt.tier)
    if isinstance(limits, Err):
        return limits
    if not limits.value.allows(attempt):
        return Err(
            f"{attempt.key} is past the budget of {attempt.tier.value}: "
            f"{limits.value.attempts} attempts of {limits.value.rounds} rounds"
        )
    records = _attempt_records(ref, attempt)
    sessions = _session_records(ctx, item.anchor, records, Role.EXECUTOR)
    previous = _rejected_attempt(item, ref)
    if isinstance(previous, Err):
        return previous
    start = _start_commit(files, attempt, previous.value, scope.value.base)
    if isinstance(start, Err):
        return start
    repair = _repair_lines(item.anchor, ref, files, attempt.revision)
    if isinstance(repair, Err):
        return repair
    lines = [
        f"Attempt {attempt.key.upper()} for {item.anchor.bead_id}" + ("." if ref.total == 1 else f", {ref.label}."),
        f"Worktree (work only here): {workdir.value}",
        f"Card (your whole task): {files.card}",
        f"Files the card expects you to change: {', '.join(scope.value.card.files)}",
    ]
    if ref.number > 1:
        lines += [
            "",
            f"The work bead was cut into {ref.total} cards, done in order. Cards 1 to {ref.number - 1} are",
            "done and committed in the worktree: build on them, and change their work only where",
            "your card says so.",
        ]
    # gc restarts a session that sits idle while it holds this step, and the
    # new session starts here again: resetting would discard its work.
    if item.step.meta("lite.attempt_started") == "true":
        log.info("resuming %s %s without a reset", item.anchor.bead_id, attempt.key)
        recorded = _record(ctx, item.anchor, sessions)
        if isinstance(recorded, Err):
            return recorded
        lines += [
            "",
            "This attempt was already started by a session that was restarted. The worktree is",
            "not reset: it holds that session's uncommitted work. Read `git status` and `git diff`",
            "in it, then continue from there.",
        ]
        lines += repair.value
        lines += _attempt_finish_lines()
        return Ok(Done("\n".join(lines)))
    reset = gitops.reset_to(workdir.value, start.value)
    if isinstance(reset, Err):
        return reset
    if _needs_base_check(item, ref, attempt):
        base_state = donewhen.State(files.base_dir(attempt.revision))
        based = _base_check(ctx, workdir.value, start.value, scope.value.card, base_state)
        if isinstance(based, Err):
            return based
        if based.value is None:
            return Ok(Done(_base_running_text(base_state, "attempt-start")))
        if not based.value.passed:
            return _card_fails_at_base(ctx, item, scope.value, attempt, start.value, based.value)
    marked = ctx.gc.set_metadata(item.step.bead_id, {"lite.attempt_started": "true"})
    if isinstance(marked, Err):
        return marked
    recorded = _record(ctx, item.anchor, {**sessions, f"{records}.started_at": _now()})
    if isinstance(recorded, Err):
        return recorded
    where = "the base commit" if ref.number == 1 else f"where {ref.label} starts"
    if attempt.round > 1 and previous.value is not None:
        lines += [
            "",
            f"This is round {attempt.round} of the attempt. Round {previous.value.key} was not approved, and the",
            f"worktree holds it (commit {start.value[:12]}). Read why: {files.findings(previous.value)}",
            "Fix what the findings name and keep what already works; do not start over.",
        ]
    elif previous.value is not None:
        lines += ["", f"An earlier attempt, ending with {previous.value.key}, did not pass. The worktree is reset to {where}."]
        lines += _earlier_attempt_lines(files, previous.value, repaired=previous.value.revision < attempt.revision)
    lines += repair.value
    lines += _attempt_finish_lines()
    return Ok(Done("\n".join(lines)))


def _needs_base_check(item: Item, ref: CardRef, attempt: Attempt) -> bool:
    """True when ``attempt`` is the first on a card whose base ``cut-card-finish`` could not check.

    That is a later card cut knowing the Baseline, whose base exists only once
    the cards before it passed, and every repaired revision of any card.
    """
    if attempt != first_attempt(Tier.T1, attempt.revision):
        return False
    return attempt.revision > 1 or (ref.number > 1 and item.anchor.meta(BASE_CHECKED) == "true")


def _card_fails_at_base(
    ctx: Ctx, item: Item, scope: CardScope, attempt: Attempt, base: str, result: checks.CheckResult
) -> Outcome:
    """Close the attempt as blocked by the card, without the executor: the card cannot be met as written."""
    summary = (
        f"Lite ran the card's done_when at its base {base[:12]} before this attempt, and the card cannot be "
        "met as written:\n" + "\n".join(f"- {detail}" for detail in result.details)
    )
    log.info("%s %s: %s fails at its base; closing the attempt as blocked by the card",
             item.anchor.bead_id, attempt.key, scope.ref.label)
    report = reports.Report(item.anchor.bead_id, attempt.tier, reports.Status.BLOCKED, "", summary, Blocker.CARD)
    recorded = _record_attempt(ctx, item, scope, attempt, report)
    if isinstance(recorded, Err):
        return recorded
    return Ok(Done(f"{summary}\n\nLite closed this attempt for you; there is nothing to do. Exit.", drain=True))


def _earlier_attempt_lines(files: CardLayout, previous: Attempt, repaired: bool) -> list[str]:
    """Point a fresh attempt at every round's findings of the attempt before it, and at its last diff.

    After a card repair (``repaired``) that attempt worked on the old card,
    and it often did most of the work right: only the card stopped it. Its
    report is shown too, and its work is offered for reuse instead of being
    warned against.
    """
    findings = [files.findings(r) for r in previous.earlier_rounds() if files.findings(r).exists()]
    lines = ["Why its rounds were not approved, in order:", *(f"  {path}" for path in findings)]
    if files.diff(previous).exists():
        lines.append(f"Its last diff, for reference only: {files.diff(previous)}")
    if repaired and files.report(previous).exists():
        lines.append(f"Its executor's report: {files.report(previous)}")
    if repaired:
        lines.append("It worked on the card before the repair below: reuse what of it meets the repaired card.")
    else:
        lines.append("Do not reapply that work blindly; fix what the findings name, or take another approach.")
    return lines


def _repair_lines(anchor: Bead, ref: CardRef, files: CardLayout, revision: int) -> Result[list[str], str]:
    """Tell a session on a repaired card how and why a human changed it; nothing on revision 1.

    The repair is written as a diff of the card from the revision before,
    from the kept text that blocked, each time, so it shows the card as it
    stands.
    """
    if revision == 1:
        return Ok([])
    before = _read(files.archived(revision - 1))
    if isinstance(before, Err):
        return before
    after = _read(files.card)
    if isinstance(after, Err):
        return after
    diff = difflib.unified_diff(
        before.value.splitlines(keepends=True), after.value.splitlines(keepends=True),
        fromfile=files.archived(revision - 1).name, tofile=files.card.name,
    )
    written = _write(files.repair_diff(revision), "".join(diff))
    if isinstance(written, Err):
        return written
    reason = anchor.meta(f"{ref.prefix}revision.{revision}.reason") or "no reason recorded"
    return Ok(
        [
            "",
            f"This is revision {revision} of the card: a human repaired it after revision {revision - 1} stopped.",
            f"Why: {reason}",
            f"The repair, as a diff of the card: {files.repair_diff(revision)}",
        ]
    )


def _attempt_finish_lines() -> list[str]:
    return [
        "",
        "Run builds and tests through `gc superpowers-lite run '<command>'`.",
        "When every done_when command passes, run:",
        '  gc superpowers-lite attempt-finish --subject "<commit subject>" --summary "<one paragraph: what you changed and why>"',
        "Write the subject as the repository's documented commit convention says (CONTRIBUTING,",
        "AGENTS.md, CLAUDE.md or the like). If it documents none: imperative mood, first word",
        "lowercase, at most 72 characters, no period at the end, e.g. \"add the row view to the fill\".",
        "A later round commits only what it changes: its subject names that fix, not the earlier round's.",
        "To credit a co-author your instructions name, add --co-author 'Name <email>' (repeat for more);",
        "never write trailers into --summary: attempt-finish writes Bead and Lite-Attempt itself.",
        "If the card cannot be met as written (a done_when command fails without your change or",
        "cannot pass, the card contradicts itself or the code, or it leaves a decision open), run:",
        '  gc superpowers-lite attempt-finish --blocker card --blocked "<what in the card cannot be met>"',
        "A stronger model would get the same card, so the item then stops for a human.",
        "If the card is sound but you cannot make the change work, run:",
        '  gc superpowers-lite attempt-finish --blocker work --blocked "<what stops you>"',
        "Do not commit, push or touch beads yourself; attempt-finish does it.",
    ]


def run(ctx: Ctx, command: str) -> Outcome:
    """Run a build or test command for the claimed attempt in a runner that outlives the session.

    The command runs in the item worktree. A call waits under two minutes; when
    the command is still running it says so, and the same call again attaches
    to that run. A finished run is reported once; the next call starts afresh.
    """
    if not command.strip():
        return Err("run needs a command")
    found = _claimed_step(ctx, "attempt")
    if isinstance(found, Err):
        return found
    item = found.value
    attempt = step_attempt(item.step)
    if isinstance(attempt, Err):
        return attempt
    workdir = _workdir(item)
    if isinstance(workdir, Err):
        return workdir
    scope = _card_scope(ctx, item)
    if isinstance(scope, Err):
        return scope
    key = hashlib.sha256(command.encode()).hexdigest()[:16]
    state = donewhen.State(scope.value.files.attempt_dir(attempt.value) / "runs" / key)
    spec = donewhen.Spec("", (command,), workdir.value, DONE_WHEN_TIMEOUT_SECONDS)
    waited = donewhen.await_outcomes(state, spec, ctx.env.verify_wait_seconds)
    if isinstance(waited, Err):
        return waited
    if waited.value is None:
        return Ok(Done(_run_still_running_text(command, state)))
    outcome = waited.value[0]
    donewhen.forget(state)
    if outcome.exit_code is None:
        head = f"Timed out after {DONE_WHEN_TIMEOUT_SECONDS}s: {command}"
    else:
        head = f"Exit {outcome.exit_code}{' (passed)' if outcome.passed else ' (failed)'}: {command}"
    return Ok(Done("\n".join([head, "", outcome.output])))


LONG_RUN_TIMEOUT_SECONDS = 60 * 60
"""A long-run command may chain a whole verification (tests, package build, flake checks)."""


def long_run_state(ctx: Ctx, workdir: Path, command: str) -> donewhen.State:
    """Return where the runs of ``command`` in ``workdir`` keep their state, whichever session asks."""
    key = hashlib.sha256(f"{workdir}\0{command}".encode()).hexdigest()[:16]
    return donewhen.State(ctx.env.city / ".gc" / "runtime" / "superpowers-lite" / "long-runs" / key)


def long_run(ctx: Ctx, command: str, workdir: Path) -> Outcome:
    """Run a long command in ``workdir`` in a runner that outlives the session, for any agent.

    ``run`` serves an executor's claimed attempt. Every other agent (a finisher,
    a branch reviewer) that runs a build or a test suite longer than its shell
    tool waits needs the same protection: gc restarts a session that sits idle
    at its prompt while it holds a step, and the restart killed whatever the
    session left in the background. A call waits under two minutes; a later
    call with the same command in the same directory, from any session,
    attaches to the run instead of starting another. The run is keyed to the
    directory's ``HEAD`` too, so a new commit starts afresh. A finished run is
    reported once; the next call starts afresh.
    """
    if not command.strip():
        return Err("long-run needs a command")
    if not workdir.is_dir():
        return Err(f"long-run: {workdir} is not a directory")
    head = gitops.git(workdir, "rev-parse", "HEAD")
    state = long_run_state(ctx, workdir, command)
    spec = donewhen.Spec(head.value if isinstance(head, Ok) else "", (command,), workdir, LONG_RUN_TIMEOUT_SECONDS)
    log.info("long-run in %s at %s: %s", workdir, spec.head[:12] or "no commit", command)
    waited = donewhen.await_outcomes(state, spec, ctx.env.verify_wait_seconds)
    if isinstance(waited, Err):
        return waited
    if waited.value is None:
        return Ok(Done(_long_run_still_running_text(command, state)))
    outcome = waited.value[0]
    donewhen.forget(state)
    if outcome.exit_code is None:
        head_line = f"Timed out after {LONG_RUN_TIMEOUT_SECONDS}s: {command}"
    else:
        head_line = f"Exit {outcome.exit_code}{' (passed)' if outcome.passed else ' (failed)'}: {command}"
    return Ok(Done("\n".join([head_line, "", outcome.output])))


def _long_run_still_running_text(command: str, state: donewhen.State) -> str:
    return "\n".join(
        [
            f"Still running in the background, and it survives this session: {command}",
            f"Its log: {state.log_file}",
            "Run the same `gc superpowers-lite long-run` again now, from the same directory, and keep",
            "doing so until it prints the exit status. Do not end your turn while it runs: gc restarts",
            "a session that sits idle at its prompt while it holds a step, and a restarted session",
            "that runs the same line attaches to this run instead of starting over.",
        ]
    )


def _run_still_running_text(command: str, state: donewhen.State) -> str:
    return "\n".join(
        [
            f"Still running in the background, and it survives this session: {command}",
            f"Its log: {state.log_file}",
            "Run the same `gc superpowers-lite run` again now, and keep doing so until it prints",
            "the exit status. Do not end your turn while it runs: gc restarts a session that sits",
            "idle at its prompt while it holds this step. If you changed files after it started,",
            "run it once more after it finishes.",
        ]
    )


def _attempt_label(ref: CardRef, attempt: Attempt) -> str:
    """Name an attempt in its commit's trailer: ``t1.2``, or ``2/3 t1.2`` on a split item."""
    return attempt.key if ref.total == 1 else f"{ref.number}/{ref.total} {attempt.key}"


def _check_subject(subject: str) -> Result[str, str]:
    """Return the executor's commit subject stripped, or why git history would not take it.

    Only what holds in every commit convention is checked here; the mood and
    case of the words are the convention's, which the step text tells the
    executor to follow.
    """
    text = subject.strip()
    if not text:
        return Err("--subject must not be empty")
    if "\n" in text:
        return Err("--subject must be one line; put the detail in --summary")
    if len(text) > MAX_SUBJECT_LENGTH:
        return Err(f"--subject is {len(text)} characters; keep it to {MAX_SUBJECT_LENGTH}")
    if text.endswith("."):
        return Err("--subject must not end with a period")
    return Ok(text)


def _check_co_authors(co_authors: tuple[str, ...]) -> Result[tuple[str, ...], str]:
    """Return the ``--co-author`` values stripped, or why one is not ``Name <email>``."""
    checked: list[str] = []
    for raw in co_authors:
        text = raw.strip()
        if not CO_AUTHOR_PATTERN.fullmatch(text):
            return Err(f"--co-author {raw!r} must be one 'Name <email>', for example 'Claude <noreply@anthropic.com>'")
        checked.append(text)
    return Ok(tuple(checked))


def _check_summary(summary: str) -> Result[str, str]:
    """Return the summary stripped, or why it holds a trailer that belongs elsewhere.

    A trailer typed into the summary lands mid-message, where git does not
    read it, and the card reviewer rightly sends the attempt back for it.
    """
    text = summary.strip()
    if not text:
        return Err("the summary or blocker must not be empty")
    found = SUMMARY_TRAILER_PATTERN.search(text)
    if found is not None:
        key = found.group(1)
        return Err(
            f"--summary holds a '{key}:' line, which git would not read as a trailer there. "
            "Pass co-authors with --co-author 'Name <email>'; attempt-finish writes Bead and Lite-Attempt itself"
        )
    return Ok(text)


def _attempt_message(bead_id: str, label: str, subject: str, summary: str, co_authors: tuple[str, ...] = ()) -> str:
    """Build an attempt's commit message: the executor's subject, the summary, the trailers.

    The ``Bead:`` trailer ties the code to the task's evidence, so the trailers
    sit together in the last paragraph, where git reads them.
    """
    credits = "".join(f"Co-Authored-By: {who}\n" for who in co_authors)
    return f"{subject}\n\n{summary.strip()}\n\nBead: {bead_id}\nLite-Attempt: {label}\n{credits}"


def attempt_finish(
    ctx: Ctx,
    summary: str | None,
    subject: str | None,
    blocked: str | None,
    blocker: Blocker | None,
    co_authors: tuple[str, ...] = (),
) -> Outcome:
    """Commit the attempt, write its report and close the attempt step.

    Args:
        summary: What the attempt changed, when it is done.
        subject: The commit subject, required with ``summary``.
        blocked: Why the attempt stopped, when it is blocked.
        blocker: Whether the card or the work blocked it; required with ``blocked``.
        co_authors: ``Name <email>`` values for ``Co-Authored-By`` trailers, with ``summary`` only.
    """
    if (summary is None) == (blocked is None):
        return Err("pass exactly one of --summary or --blocked")
    if summary is not None and subject is None:
        return Err("--summary needs --subject: the commit subject, in the repository's commit convention")
    if blocked is not None and subject is not None:
        return Err("--subject goes with --summary only; a blocked attempt commits nothing")
    if blocked is not None and blocker is None:
        return Err(
            "say what blocks you with --blocker: card when the card cannot be met as written, "
            "work when the card is sound but you cannot make the change work"
        )
    if summary is not None and blocker is not None:
        return Err("--blocker goes with --blocked only")
    if blocked is not None and co_authors:
        return Err("--co-author goes with --summary only; a blocked attempt commits nothing")
    if summary is not None:
        summary_checked = _check_summary(summary)
        if isinstance(summary_checked, Err):
            return summary_checked
    credits = _check_co_authors(co_authors)
    if isinstance(credits, Err):
        return credits
    text = (summary if summary is not None else blocked) or ""
    if not text.strip():
        return Err("the summary or blocker must not be empty")
    found = _claimed_step(ctx, "attempt")
    if isinstance(found, Err):
        return found
    item = found.value
    attempt_result = step_attempt(item.step)
    if isinstance(attempt_result, Err):
        return attempt_result
    attempt = attempt_result.value
    workdir = _workdir(item)
    if isinstance(workdir, Err):
        return workdir
    scope = _card_scope(ctx, item)
    if isinstance(scope, Err):
        return scope
    attempt = attempt.at_revision(scope.value.revision)
    status = reports.Status.DONE if summary is not None else reports.Status.BLOCKED
    commit = ""
    if status is reports.Status.DONE:
        checked = _check_subject(subject or "")
        if isinstance(checked, Err):
            return checked
        label = _attempt_label(scope.value.ref, attempt)
        message = _attempt_message(item.anchor.bead_id, label, checked.value, text, credits.value)
        made = gitops.commit_all(workdir.value, message)
        if isinstance(made, Err):
            return made
        commit = made.value or ""
    report = reports.Report(item.anchor.bead_id, attempt.tier, status, commit, text, blocker)
    recorded = _record_attempt(ctx, item, scope.value, attempt, report)
    return recorded if isinstance(recorded, Err) else Ok(Done(f"Attempt recorded ({status.value}).", drain=True))


def _record_attempt(ctx: Ctx, item: Item, scope: CardScope, attempt: Attempt, report: reports.Report) -> Result[None, str]:
    """Write the attempt's report, record when it finished and close the attempt step."""
    written = _write(scope.files.report(attempt), reports.render(report))
    if isinstance(written, Err):
        return written
    finished = _record(ctx, item.anchor, {f"{_attempt_records(scope.ref, attempt)}.finished_at": _now()})
    if isinstance(finished, Err):
        return finished
    kind = f" ({report.blocker.value})" if report.blocker is not None else ""
    closed = _close_step(
        ctx, item.step, "pass", f"{attempt.key} attempt {report.status.value}{kind}",
        {"lite.attempt_status": report.status.value, "lite.attempt_commit": report.commit},
    )
    return closed if isinstance(closed, Err) else Ok(None)


# --- verify and verdict ------------------------------------------------------


def _item_passed_tier(item: Item, ref: CardRef, tier: Tier) -> Result[str, str]:
    """Return the tier an item passed at: the most expensive tier any of its cards needed."""
    tiers = [tier]
    for number in range(1, ref.number):
        key = f"lite.card.{number}.passed_tier"
        earlier = next((t for t in Tier if t.value == item.anchor.meta(key)), None)
        if earlier is None:
            return Err(f"{item.anchor.bead_id} has no valid {key}, so card {number} never passed")
        tiers.append(earlier)
    top = highest(tiers)
    return top if isinstance(top, Err) else Ok(top.value.value)


def _approved_commit(files: CardLayout, attempt: Attempt) -> Result[str, str]:
    """Return the commit of an approved attempt, where the next card starts."""
    text = _read(files.report(attempt))
    if isinstance(text, Err):
        return text
    report = reports.parse(text.value)
    if isinstance(report, Err):
        return Err(f"the report of {attempt.key} is invalid: {report.error}")
    if not report.value.commit:
        return Err(f"the approved {attempt.key} attempt has no commit")
    return Ok(report.value.commit)


def _keep_blocked_revision(files: CardLayout, revision: int) -> Result[None, str]:
    """Copy the card as it stood when its gate opened, which ``resume`` compares the repair against.

    A copy already there is kept: a verify run again after the human started
    editing the card must not overwrite the text that blocked.
    """
    archive = files.archived(revision)
    if archive.exists():
        return Ok(None)
    text = _read(files.card)
    if isinstance(text, Err):
        return text
    log.info("keeping revision %d of the card as %s", revision, archive)
    return _write(archive, text.value)


def _decision_metadata(
    item: Item, scope: CardScope, attempt: Attempt, verdict: Verdict, decision: Decision, why: str, blocked_why: str
) -> Result[dict[str, str], str]:
    """Return what the anchor records about a verified attempt.

    An approval that leaves cards to do moves the anchor to the next card and
    records where that card starts; the last card's approval records the
    tier the whole item passed at, which ``land`` requires. A blocked item,
    or one stopped at a card gate, records ``blocked_why`` whole as
    ``lite.blocked_reason``, so whoever repairs or redoes the item reads the
    reason without opening the artifacts. An open gate is recorded in
    ``GATE_RECORDS``.
    """
    ref = scope.ref
    approved = verdict is Verdict.APPROVE
    records = _attempt_records(ref, attempt)
    values = {records: "approved" if approved else f"{verdict.value}: {why}", f"{records}.verified_at": _now()}
    if approved:
        values[f"{ref.prefix}approved_attempt"] = attempt.key
    if not approved:
        values[f"{ref.prefix}last_rejected"] = attempt.key
    elif ref.is_last:
        values[f"{ref.prefix}passed_tier"] = attempt.tier.value
        passed = _item_passed_tier(item, ref, attempt.tier)
        if isinstance(passed, Err):
            return passed
        values["lite.passed_tier"] = passed.value
    else:
        commit = _approved_commit(scope.files, attempt)
        if isinstance(commit, Err):
            return commit
        following = ref.number + 1
        values |= {
            f"{ref.prefix}passed_tier": attempt.tier.value,
            "lite.card": str(following),
            _card_base_key(following): commit.value,
        }
    if decision.action is Action.BLOCKED:
        values["lite.result"] = "blocked"
        values["lite.blocked_on"] = "tiers"
        values["lite.blocked_reason"] = blocked_why
    if decision.gate is not Gate.NO:
        values |= {GATE: decision.gate.value, "lite.gate_card": str(ref.number), "lite.blocked_at": attempt.key}
    if decision.gate is Gate.CARD:
        values["lite.blocked_reason"] = blocked_why
    return Ok(values)


def _record_decision(
    ctx: Ctx, item: Item, scope: CardScope, attempt: Attempt, verdict: Verdict, decision: Decision, why: str,
    blocked_why: str,
) -> Result[None, str]:
    values = _decision_metadata(item, scope, attempt, verdict, decision, why, blocked_why)
    if isinstance(values, Err):
        return values
    if decision.gate is not Gate.NO:
        kept = _keep_blocked_revision(scope.files, attempt.revision)
        if isinstance(kept, Err):
            return kept
    recorded = ctx.gc.set_metadata(item.anchor.bead_id, values.value)
    if isinstance(recorded, Err):
        return recorded
    which = "" if scope.ref.total == 1 else f" on {scope.ref.label}"
    anchor_id, rig = item.anchor.bead_id, ctx.env.rig
    if decision.gate is Gate.T3:
        _mail_human(
            ctx,
            f"t3 approval needed: {anchor_id}",
            f"{anchor_id} ({item.anchor.title}) failed at t1 and t2{which}: {why}\n"
            f"Findings: {scope.files.findings(attempt)}\n"
            f"Approve a t3 attempt with: gc superpowers-lite approve --rig {rig} {anchor_id}\n"
            f"If the card is at fault, repair {scope.files.card} and run:\n"
            f'  gc superpowers-lite resume --rig {rig} {anchor_id} --reason "<what was wrong with the card>"\n'
            f"Or give the item up with: gc superpowers-lite abandon --rig {rig} {anchor_id}\n"
            f"{_abandon_note()}\n"
            "Leave it to keep the item waiting.",
        )
    elif decision.gate is Gate.CARD:
        _mail_human(
            ctx,
            f"card gate: {anchor_id}",
            f"{anchor_id} ({item.anchor.title}) stopped at {attempt.key}{which}: the card cannot be met as written,\n"
            "so no stronger tier was tried. The item waits, with its worktree and its place in the drain.\n"
            f"Why: {blocked_why}\n"
            f"Card: {scope.files.card}\n"
            f"Findings: {scope.files.findings(attempt)}\n"
            f"Every attempt's findings, diff and report: {scope.files.root}\n"
            "Repair the card file, then run:\n"
            f'  gc superpowers-lite resume --rig {rig} {anchor_id} --reason "<what was wrong with the card>"\n'
            "If the card is sound and the executor misjudged it, give it unchanged to the next tier:\n"
            f'  gc superpowers-lite resume --rig {rig} {anchor_id} --escalate --reason "<why>"\n'
            "Or give the item up:\n"
            f"  gc superpowers-lite abandon --rig {rig} {anchor_id}\n"
            f"{_abandon_note()}",
        )
    elif decision.action is Action.BLOCKED:
        _mail_human(
            ctx,
            f"blocked: {item.anchor.bead_id}",
            f"{item.anchor.bead_id} ({item.anchor.title}) failed at every tier{which}, and the item has failed.\n"
            f"Last finding ({attempt.key}): {why}\n"
            f"Findings: {scope.files.findings(attempt)}\n"
            f"Every attempt's findings, diff and report: {scope.files.root}",
        )
    return Ok(None)


def _abandon_note() -> str:
    return (
        "Abandoning fails the item; in a superpowers-lite-build it also cancels the build's stages "
        "after implement, and the build fails."
    )


def _mail_human(ctx: Ctx, subject: str, body: str) -> None:
    """Mail ``human``; a mail that cannot be sent is logged, since the step's outcome is already recorded."""
    sent = ctx.gc.run("mail", "send", "human", "-s", subject, "-m", body)
    if isinstance(sent, Err):
        log.warning("could not mail human (%s): %s", subject, sent.error)


def _close_verify(
    ctx: Ctx, item: Item, scope: CardScope, attempt: Attempt, verdict: Verdict, why: str, blocked_why: str,
    blocker: Blocker | None = None,
) -> Outcome:
    """Record the verdict on the anchor and close the verify step.

    Args:
        why: The verdict's short reason, for the attempt record and the step's close reason.
        blocked_why: The full reason recorded as ``lite.blocked_reason`` when the verdict blocks the item.
        blocker: What the executor reported as blocking it, or None when it reported a change.
    """
    limits = _tier_limits(item, attempt.tier)
    if isinstance(limits, Err):
        return limits
    decision = decide(attempt, verdict, blocker, scope.ref.is_last, limits.value)
    recorded = _record_decision(ctx, item, scope, attempt, verdict, decision, why, blocked_why)
    if isinstance(recorded, Err):
        return recorded
    which = "" if scope.ref.total == 1 else f"{scope.ref.label} "
    closed = _close_step(
        ctx, item.step, decision.outcome, f"{which}{attempt.key} {verdict.value}: {why}"[:500],
        {"gc.output_json": decision.output_json, "lite.verdict": verdict.value},
    )
    if isinstance(closed, Err):
        return closed
    if verdict is Verdict.APPROVE and not scope.ref.is_last:
        next_name = f"t1 on card {scope.ref.number + 1} of {scope.ref.total}"
    elif decision.gate is not Gate.NO and decision.next_attempt is not None:
        next_name = f"a human {decision.gate.value} gate before {decision.next_attempt.key}"
    else:
        next_name = decision.next_attempt.key if decision.next_attempt is not None else decision.action.value
    return Ok(Done(f"Verdict recorded: {verdict.value}; next: {next_name}.", drain=True))


def _report_check(layout: CardLayout, attempt: Attempt, card_id: str) -> tuple[checks.CheckResult, reports.Report | None]:
    text = _read(layout.report(attempt))
    if isinstance(text, Err):
        return checks.CheckResult("report-valid", False, (text.error,)), None
    parsed = reports.parse(text.value)
    if isinstance(parsed, Err):
        return checks.CheckResult("report-valid", False, (parsed.error,)), None
    if parsed.value.tier is not attempt.tier or parsed.value.card_id != card_id:
        return checks.CheckResult("report-valid", False, ("the report is for another tier or card",)), None
    return checks.CheckResult("report-valid", True, ()), parsed.value


def _findings_text(attempt: Attempt, results: list[checks.CheckResult], extra: str = "") -> str:
    lines = [f"# Why {attempt.key} was not approved", ""]
    for result in results:
        if not result.passed:
            lines.append(f"## {result.name}")
            lines += [f"- {d}" for d in result.details]
            lines.append("")
    if extra:
        lines += ["## review", extra.strip(), ""]
    return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class QuickChecks:
    """The checks that take seconds, run once per attempt commit.

    Attributes:
        results: Every quick check's result.
        removed: The tests the attempt removes, for the reviewer.
        outside: The files the attempt touches that the card does not list, for the reviewer.
        report: The executor's report, when it parsed.
        blocker: What the executor reported as blocking it instead of a change,
            or None when it reported a change.
    """

    results: tuple[checks.CheckResult, ...]
    removed: tuple[str, ...]
    outside: tuple[str, ...]
    report: reports.Report | None
    blocker: Blocker | None


def _quick_checks(
    ctx: Ctx, item: Item, attempt: Attempt, scope: CardScope, workdir: Path, head: str, state: donewhen.State
) -> Result[QuickChecks, str]:
    """Run the quick checks, or reuse what an earlier verify of this commit saved.

    They are saved because they must see the worktree as the attempt left it:
    once done_when runs, its build products would fail worktree-clean on a
    second verify.
    """
    layout, card, prefix = scope.files, scope.card, scope.ref.prefix
    report_result, report = _report_check(layout, attempt, item.anchor.bead_id)
    blocker = _blocker_of(report)
    saved = _load_quick(state, head)
    if saved is not None:
        log.info("reusing the quick checks of %s %s at %s", item.anchor.bead_id, attempt.key, head)
        return Ok(QuickChecks(saved[0], saved[1], saved[2], report, blocker))
    results = [report_result]
    removed: tuple[str, ...] = ()
    outside: tuple[str, ...] = ()
    if blocker is not None and report is not None:
        what = "the card cannot be met as written" if blocker is Blocker.CARD else "the executor reported a blocker"
        results.append(checks.CheckResult("executor", False, (f"{what}: {report.summary}",)))
    else:
        clean = gitops.is_clean(workdir)
        if isinstance(clean, Err):
            return clean
        if not clean.value:
            results.append(checks.CheckResult("worktree-clean", False, ("the attempt left uncommitted changes",)))
        changes = gitops.diff(workdir, scope.base)
        if isinstance(changes, Err):
            return changes
        saved_diff = _write(layout.diff(attempt), changes.value.full)
        if isinstance(saved_diff, Err):
            return saved_diff
        shared = cards.overlap(card, checks.added_lines(changes.value.unified))
        log.info("card overlap for %s %s: %s lines copied from the card", item.anchor.bead_id, attempt.key, shared)
        parsed = checks.parse_name_status(changes.value.name_status)
        touched = len(checks.touched_paths(parsed))
        log.info("%s %s touches %d files", item.anchor.bead_id, attempt.key, touched)
        recorded = ctx.gc.set_metadata(
            item.anchor.bead_id,
            {f"{prefix}card_overlap.{attempt.key}": str(shared), f"{prefix}files_touched.{attempt.key}": str(touched)},
        )
        if isinstance(recorded, Err):
            return recorded
        results.append(checks.non_empty_diff(parsed))
        results.append(checks.no_skip_markers(changes.value.unified))
        removed = checks.removed_tests(parsed, changes.value.unified)
        if removed:
            log.info("%s %s removes tests: %s", item.anchor.bead_id, attempt.key, "; ".join(removed))
        outside = checks.outside_files(parsed, card.files)
        if outside:
            log.info("%s %s touches files the card does not list: %s", item.anchor.bead_id, attempt.key, ", ".join(outside))
    stored = _store_quick(state, head, results, removed, outside)
    if isinstance(stored, Err):
        return stored
    return Ok(QuickChecks(tuple(results), removed, outside, report, blocker))


def _blocker_of(report: reports.Report | None) -> Blocker | None:
    """What blocked the attempt; a blocked report from before blockers had a kind counts as the work."""
    if report is None or report.status is not reports.Status.BLOCKED:
        return None
    return report.blocker or Blocker.WORK


def _quick_file(state: donewhen.State) -> Path:
    return state.root / "quick.json"


def _load_quick(
    state: donewhen.State, head: str
) -> tuple[tuple[checks.CheckResult, ...], tuple[str, ...], tuple[str, ...]] | None:
    try:
        data = json.loads(_quick_file(state).read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("head") != head:
        return None
    raw_results, raw_removed = data.get("results"), data.get("removed")
    # Saved before files outside the card became review input: those runs failed such files
    # in the checks instead, so there is nothing to show the reviewer.
    raw_outside = data.get("outside", [])
    if not isinstance(raw_results, list) or not isinstance(raw_removed, list) or not isinstance(raw_outside, list):
        return None
    results: list[checks.CheckResult] = []
    for entry in raw_results:
        if not isinstance(entry, dict):
            return None
        name, passed, details = entry.get("name"), entry.get("passed"), entry.get("details")
        if not isinstance(name, str) or not isinstance(passed, bool) or not isinstance(details, list):
            return None
        results.append(checks.CheckResult(name, passed, tuple(str(d) for d in details)))
    return tuple(results), tuple(str(r) for r in raw_removed), tuple(str(o) for o in raw_outside)


def _store_quick(
    state: donewhen.State,
    head: str,
    results: list[checks.CheckResult],
    removed: tuple[str, ...],
    outside: tuple[str, ...],
) -> Result[None, str]:
    data = {
        "head": head,
        "results": [{"name": r.name, "passed": r.passed, "details": list(r.details)} for r in results],
        "removed": list(removed),
        "outside": list(outside),
    }
    try:
        state.root.mkdir(parents=True, exist_ok=True)
        _quick_file(state).write_text(json.dumps(data, indent=2) + "\n")
    except OSError as error:
        return Err(f"could not save the quick checks in {state.root}: {error}")
    return Ok(None)


def _still_running_text(state: donewhen.State) -> str:
    return "\n".join(
        [
            "The done_when checks are still running in the background; they survive this session.",
            f"Their log: {state.log_file}",
            "Run `gc superpowers-lite verify` again now, and keep doing so until it prints a",
            "result. Do not end your turn while they run:",
            "gc restarts a session that sits idle at its prompt while it holds this step.",
        ]
    )


def verify(ctx: Ctx) -> Outcome:
    """Run the checks on an attempt; reject it outright or hand it to review.

    An error that stops the checks from running closes the step as failed.
    """
    found = _claimed_step(ctx, "verify")
    if isinstance(found, Err):
        return found
    result = _verify(ctx, found.value)
    return _fail(ctx, found.value.step, result.error) if isinstance(result, Err) else result


def _verify(ctx: Ctx, item: Item) -> Outcome:
    attempt_result = step_attempt(item.step)
    if isinstance(attempt_result, Err):
        return attempt_result
    attempt = attempt_result.value
    workdir = _workdir(item)
    if isinstance(workdir, Err):
        return workdir
    scope = _card_scope(ctx, item)
    if isinstance(scope, Err):
        return scope
    attempt = attempt.at_revision(scope.value.revision)
    layout = scope.value.files
    records = _attempt_records(scope.value.ref, attempt)
    reviewer = _session_records(ctx, item.anchor, records, Role.REVIEWER)
    if not item.anchor.meta(f"{records}.review_started_at"):
        reviewer[f"{records}.review_started_at"] = _now()
    recorded = _record(ctx, item.anchor, reviewer)
    if isinstance(recorded, Err):
        return recorded
    head = gitops.rev(workdir.value, "HEAD")
    if isinstance(head, Err):
        return head
    state = donewhen.State(layout.attempt_dir(attempt) / "checks")
    quick = _quick_checks(ctx, item, attempt, scope.value, workdir.value, head.value, state)
    if isinstance(quick, Err):
        return quick
    results = list(quick.value.results)
    removed = quick.value.removed
    outside = quick.value.outside
    report = quick.value.report
    if quick.value.blocker is None:
        spec = donewhen.Spec(head.value, scope.value.card.done_when, workdir.value, DONE_WHEN_TIMEOUT_SECONDS)
        waited = donewhen.await_result(state, spec, ctx.env.verify_wait_seconds)
        if isinstance(waited, Err):
            return waited
        if waited.value is None:
            log.info("done_when for %s %s still running", item.anchor.bead_id, attempt.key)
            return Ok(Done(_still_running_text(state)))
        results.append(waited.value)
        finished = donewhen.outcomes(state, spec)
        if finished is not None:
            _record_proven(ctx, head.value, finished)
        timed = _record_done_when_time(ctx, item.anchor, records, state, spec)
        if isinstance(timed, Err):
            return timed
        # done_when commands leave build products (__pycache__, coverage files)
        # that would make land refuse the worktree as dirty.
        residue = gitops.is_clean(workdir.value)
        if isinstance(residue, Ok) and not residue.value:
            log.info("done_when left changes in %s; restoring %s", workdir.value, head.value)
        restored = gitops.reset_to(workdir.value, head.value)
        if isinstance(restored, Err):
            return restored
    summary = {r.name: ("pass" if r.passed else "fail") for r in results}
    log.info("checks for %s %s: %s", item.anchor.bead_id, attempt.key, summary)
    failed = [r for r in results if not r.passed]
    if failed:
        written = _write(layout.findings(attempt), _findings_text(attempt, results))
        if isinstance(written, Err):
            return written
        names = [r.name for r in failed]
        recorded_failed = _record(ctx, item.anchor, {f"{records}.failed_checks": ",".join(names)})
        if isinstance(recorded_failed, Err):
            return recorded_failed
        repeated = _repeated_checks(item.anchor, scope.value.ref, attempt, names)
        why = "failed checks: " + ", ".join(names)
        if repeated:
            log.info("%s %s failed %s again; restarting the attempt", item.anchor.bead_id, attempt.key, ", ".join(repeated))
            why += f" (again after the previous round: {', '.join(repeated)})"
        # A blocker escalates from the card's base, so it is recorded as the restart it is.
        choice = Verdict.RESTART if repeated or quick.value.blocker is not None else Verdict.CORRECT
        blocked_why = report.summary if quick.value.blocker is not None and report is not None else why
        return _close_verify(ctx, item, scope.value, attempt, choice, why, blocked_why, blocker=quick.value.blocker)
    marked = ctx.gc.set_metadata(item.step.bead_id, {"lite.checks": "passed", "lite.checks_at": _now()})
    if isinstance(marked, Err):
        return marked
    ref = scope.value.ref
    split = (
        []
        if ref.total == 1
        else [f"This is {ref.label}: the diff holds only this card's work, and later cards do the rest."]
    )
    repair = _repair_lines(item.anchor, ref, layout, attempt.revision)
    if isinstance(repair, Err):
        return repair
    return Ok(
        Done(
            "\n".join(
                [
                    f"Every check passed for the {attempt.key} attempt on {item.anchor.bead_id}.",
                    *split,
                    f"Card: {layout.card}",
                    f"Diff: {layout.diff(attempt)}",
                    f"Executor report: {layout.report(attempt)}",
                    *repair.value,
                    "",
                    "Review the diff against the card's Goal, Steps, Out of scope and Checklist.",
                    *_removed_tests_text(removed),
                    *_outside_files_text(outside),
                    "Approve when the change does what the card asks and nothing else:",
                    "  gc superpowers-lite verdict approve",
                    "Ask for corrections when the change is close and a few fixes would finish it; name",
                    "each problem, with file and line:",
                    '  gc superpowers-lite verdict correct --reason "<problems>"',
                    "Restart when fixing it would mean starting over: the approach contradicts the card,",
                    "fixing it would discard most of the diff, the diff spreads into files the change",
                    "does not need, or the findings repeat what an earlier round already named:",
                    '  gc superpowers-lite verdict restart --reason "<why it cannot be fixed>"',
                ]
            )
        )
    )


def _repeated_checks(anchor: Bead, ref: CardRef, attempt: Attempt, failed: list[str]) -> list[str]:
    """Return the checks that failed both this round and the previous round of the same attempt.

    A check that another round did not fix will not be fixed by more rounds
    of the same attempt, so its failure restarts the attempt instead.
    """
    if attempt.round == 1:
        return []
    previous = Attempt(attempt.tier, attempt.number, attempt.round - 1, attempt.revision)
    before = set(anchor.meta(f"{_attempt_records(ref, previous)}.failed_checks").split(","))
    return [name for name in failed if name in before]


def _record_done_when_time(
    ctx: Ctx, anchor: Bead, records: str, state: donewhen.State, spec: donewhen.Spec
) -> Result[None, str]:
    """Record how long the attempt's done_when commands ran, in whole seconds.

    A run whose times cannot be read only loses this record: the checks
    themselves passed or failed already, and the ladder does not depend on it.
    """
    seconds = donewhen.wall_seconds(state, spec)
    if isinstance(seconds, Err):
        log.warning("no done_when time for %s: %s", records, seconds.error)
        return Ok(None)
    return _record(ctx, anchor, {f"{records}.done_when_seconds": str(round(seconds.value))})


def _removed_tests_text(removed: tuple[str, ...]) -> list[str]:
    """The review instructions for an attempt that removes tests, or nothing when it removes none."""
    if not removed:
        return []
    return [
        "",
        "The attempt removes tests:",
        *(f"  - {line}" for line in removed),
        "Accept a removal only when the card asks for it, or when the diff deletes or replaces the",
        "code the removed test exercised. Otherwise reject, naming each test that must stay.",
        "",
    ]


def _outside_files_text(outside: tuple[str, ...]) -> list[str]:
    """The review instructions for an attempt that touches files the card does not list."""
    if not outside:
        return []
    return [
        "",
        "The attempt touches files the card does not list:",
        *(f"  - {path}" for path in outside),
        "The executor's report should say why it needed each one. Accept a file only when the",
        "change needs it to do what the card asks (a caller of a renamed method, a fixture, a",
        "regenerated baseline) and it does nothing the card's Out of scope rules out. Otherwise",
        "reject, naming each file that should not change.",
        "",
    ]


def verdict(ctx: Ctx, choice: Verdict, reason: str | None) -> Outcome:
    """Record the reviewer's verdict on an attempt whose checks passed."""
    if choice is not Verdict.APPROVE and not (reason or "").strip():
        return Err(f"{choice.value} needs --reason naming each problem")
    found = _claimed_step(ctx, "verify")
    if isinstance(found, Err):
        return found
    item = found.value
    attempt_result = step_attempt(item.step)
    if isinstance(attempt_result, Err):
        return attempt_result
    attempt = attempt_result.value
    if item.step.meta("lite.checks") != "passed":
        return Err("run `gc superpowers-lite verify` first; a verdict needs passing checks")
    scope = _card_scope(ctx, item)
    if isinstance(scope, Err):
        return scope
    attempt = attempt.at_revision(scope.value.revision)
    layout = scope.value.files
    text = (reason or "approved").strip()
    review = _write(layout.attempt_dir(attempt) / "review.md", f"# {choice.value}\n\n{text}\n")
    if isinstance(review, Err):
        return review
    if choice is not Verdict.APPROVE:
        written = _write(layout.findings(attempt), _findings_text(attempt, [], text))
        if isinstance(written, Err):
            return written
    why = "review approved" if choice is Verdict.APPROVE else f"review: {text}"
    return _close_verify(ctx, item, scope.value, attempt, choice, why, why)


# --- approval, land, close ---------------------------------------------------


def approval(ctx: Ctx) -> Outcome:
    """Close an approval step once its human gate has closed, bonding the attempt behind the gate.

    The step carries the gate's kind (``lite.gate``) and the attempt it
    guards (``lite.tier``, ``lite.attempt_number``, ``lite.round``). After
    ``resume`` the attempt is the one it chose (``RESUME_TIER``); after
    ``approve`` it is the guarded t3 attempt. Its ``gc.output_json`` makes
    its ``on_complete`` bond that attempt.
    """
    found = _claimed_step(ctx, "approval")
    if isinstance(found, Err):
        return found
    step, anchor = found.value.step, found.value.anchor
    gate = parse_gate(step.meta("lite.gate"))
    if isinstance(gate, Err):
        return Err(f"step {step.bead_id} has {gate.error}")
    attempt = step_attempt(step)
    if isinstance(attempt, Err):
        return attempt
    following = _attempt_past_gate(anchor, gate.value, attempt.value)
    if isinstance(following, Err):
        return following
    decision = past_gate(following.value)
    cleared = ctx.gc.unset_metadata(anchor.bead_id, (*GATE_RECORDS, RESUME_TIER))
    if isinstance(cleared, Err):
        return cleared
    how = "resumed the item" if anchor.meta(RESUME_TIER) else "approved the attempt"
    tier = following.value.tier.value
    closed = _close_step(
        ctx, step, "pass", f"a human {how} at its {gate.value.value} gate; next: {tier}",
        {"gc.output_json": decision.output_json},
    )
    return closed if isinstance(closed, Err) else Ok(Done(f"Approval recorded; next: {tier}.", drain=True))


def _attempt_past_gate(anchor: Bead, gate: Gate, guarded: Attempt) -> Result[Attempt, str]:
    """Return the attempt a closed gate leads to: the one ``resume`` chose, else the guarded t3 attempt."""
    chosen = anchor.meta(RESUME_TIER)
    if chosen:
        resumed = attempt_of(chosen, "", "")
        return Err(f"{anchor.bead_id} has {RESUME_TIER}={chosen!r}, not a tier") if isinstance(resumed, Err) else resumed
    if gate is Gate.T3:
        return Ok(guarded)
    return Err(f"the card gate of {anchor.bead_id} closed without `gc superpowers-lite resume`: nothing says what runs next")


@dataclass(frozen=True, slots=True)
class OpenGate:
    """The human gate an item waits at.

    Attributes:
        anchor: The work bead.
        item_root_id: The item's workflow root.
        gate_id: The gate bead.
        kind: ``t3`` or ``card``.
    """

    anchor: Bead
    item_root_id: str
    gate_id: str
    kind: Gate


def _list_json(gc: Gc, *args: str) -> Result[list[dict[str, object]], str]:
    listed = gc.bd("list", *args, "--json")
    if isinstance(listed, Err):
        return listed
    try:
        data = json.loads(listed.value)
    except json.JSONDecodeError:
        return Err("gc bd list printed unexpected JSON")
    if not isinstance(data, list) or not all(isinstance(entry, dict) and isinstance(entry.get("id"), str) for entry in data):
        return Err("gc bd list printed unexpected JSON")
    return Ok(data)


def _open_gate(gc: Gc, anchor_id: str) -> Result[OpenGate, str]:
    """Find the one open human gate of the item serving ``anchor_id``."""
    roots = _list_json(
        gc, "--metadata-field", f"lite.anchor_id={anchor_id}", "--all", "--include-ephemeral", "--limit", "0"
    )
    if isinstance(roots, Err):
        return roots
    found: list[tuple[str, str]] = []
    for root in roots.value:
        if root.get("status") == "closed":
            continue
        root_id = str(root["id"])
        gates = _list_json(
            gc, "--metadata-field", f"gc.root_bead_id={root_id}", "--type", "gate",
            "--include-gates", "--include-ephemeral", "--status", "open,in_progress", "--limit", "0",
        )
        if isinstance(gates, Err):
            return gates
        found += [(root_id, str(g["id"])) for g in gates.value]
    if len(found) != 1:
        return Err(f"expected one open gate for {anchor_id}, found {len(found)}: {', '.join(g for _, g in found)}")
    anchor = gc.show(anchor_id)
    if isinstance(anchor, Err):
        return anchor
    # Items whose gate opened before gates were recorded on the anchor had only t3 gates.
    kind = parse_gate(anchor.value.meta(GATE) or Gate.T3.value)
    if isinstance(kind, Err):
        return Err(f"{anchor_id} has {kind.error}")
    root_id, gate_id = found[0]
    return Ok(OpenGate(anchor.value, root_id, gate_id, kind.value))


def approve(gc: Gc, anchor_id: str) -> Outcome:
    """Human command: close the open t3 gate of the item serving ``anchor_id``.

    Needs no agent environment, so a human can run it from any shell; ``gc``
    names the rig whose store holds the item. A card gate is refused: the
    card needs a repair first (``resume``), or the item gives up (``abandon``).
    """
    gate = _open_gate(gc, anchor_id)
    if isinstance(gate, Err):
        return gate
    if gate.value.kind is not Gate.T3:
        return Err(
            f"{anchor_id} waits at a card gate, not a t3 gate: repair its card and run "
            f"`gc superpowers-lite resume`, or give it up with `gc superpowers-lite abandon`"
        )
    # The item's steps share an abort_scope scope, and gc counts a member closed
    # without gc.outcome=pass as failed: the approval would abort the t3 attempt it opens.
    passed = gc.set_metadata(gate.value.gate_id, {"gc.outcome": "pass"})
    if isinstance(passed, Err):
        return passed
    closed = gc.close(gate.value.gate_id, f"t3 attempt approved for {anchor_id}")
    return closed if isinstance(closed, Err) else Ok(Done(f"Approved: closed gate {gate.value.gate_id}."))


def _lite_build_root(gc: Gc, item_root_id: str) -> Result[Bead | None, str]:
    """Return the superpowers-lite-build workflow whose implement drain started this item, or None.

    The drain stamps its control bead on each item root it starts, and the
    control belongs to the build's workflow root.
    """
    item_root = gc.show(item_root_id)
    if isinstance(item_root, Err):
        return item_root
    control_id = item_root.value.meta("gc.drain_control_id")
    if not control_id:
        return Ok(None)
    control = gc.show(control_id)
    if isinstance(control, Err):
        return control
    build_id = control.value.meta("gc.root_bead_id")
    if not build_id:
        return Err(f"drain {control_id} has no gc.root_bead_id")
    build = gc.show(build_id)
    if isinstance(build, Err):
        return build
    return Ok(build.value if build.value.meta("gc.formula_name") == LITE_BUILD else None)


def _stages_to_cancel(gc: Gc, build: Bead) -> Result[list[Bead], str]:
    """Return the build's open stage beads in the order to close them: every bead before those it waits for.

    Left open: the implement drain, which fails once the abandoned item does,
    and workflow-finalize, which then closes the build root as failed, with
    the spec sidecars it closes itself. Everything else still open waits,
    directly or not, for the drain, so closing the beads that wait on others
    first never lets a bead become ready.
    """
    listed = _list_json(
        gc, "--metadata-field", f"gc.root_bead_id={build.bead_id}", "--include-gates", "--include-ephemeral",
        "--status", "open,in_progress", "--limit", "0",
    )
    if isinstance(listed, Err):
        return listed
    keep_kinds = {"drain", "workflow-finalize", "workflow"}
    candidates: dict[str, Bead] = {}
    for entry in listed.value:
        if entry.get("issue_type") == "spec" or entry["id"] == build.bead_id:
            continue
        shown = gc.show(str(entry["id"]))
        if isinstance(shown, Err):
            return shown
        stage = shown.value
        if stage.meta("gc.kind") in keep_kinds:
            continue
        if stage.status == "in_progress" or stage.assignee:
            return Err(f"{stage.bead_id} ({stage.title}) of build {build.bead_id} is already claimed; nothing was changed")
        candidates[stage.bead_id] = stage
    ordered: list[Bead] = []
    left = dict(candidates)
    while left:
        waited_on = {b.bead_id for bead in left.values() for b in bead.blocked_by}
        free = [bead for bead_id, bead in sorted(left.items()) if bead_id not in waited_on]
        if not free:
            return Err(f"the open stages of build {build.bead_id} wait on each other in a cycle: {', '.join(sorted(left))}")
        ordered += free
        for bead in free:
            del left[bead.bead_id]
    return Ok(ordered)


def abandon(gc: Gc, anchor_id: str, reason: str | None) -> Outcome:
    """Human command: give up the item serving ``anchor_id`` at its open gate.

    The gate closes as failed, which aborts the item's scope, so the item
    fails as a blocked one did before card gates. When a superpowers-lite-build
    started the item, the build's stages after implement are closed as skipped
    first, so no review runs on a branch missing the item's work, and the
    build fails. If that cannot be done, nothing changes and the gate stays open.
    """
    gate = _open_gate(gc, anchor_id)
    if isinstance(gate, Err):
        return gate
    why = (reason or "").strip() or "no reason given"
    build = _lite_build_root(gc, gate.value.item_root_id)
    if isinstance(build, Err):
        return build
    cancelled: list[str] = []
    if build.value is not None:
        stages = _stages_to_cancel(gc, build.value)
        if isinstance(stages, Err):
            return stages
        for stage in stages.value:
            log.info("abandon %s: skipping %s (%s) of build %s", anchor_id, stage.bead_id, stage.title, build.value.bead_id)
            skipped = gc.set_metadata(stage.bead_id, {"gc.outcome": "skipped"})
            if isinstance(skipped, Err):
                return Err(f"{skipped.error} (closed so far: {', '.join(cancelled) or 'none'}; the gate is still open)")
            closed = gc.close(stage.bead_id, f"build cancelled: {anchor_id} abandoned at its {gate.value.kind.value} gate")
            if isinstance(closed, Err):
                return Err(f"{closed.error} (closed so far: {', '.join(cancelled) or 'none'}; the gate is still open)")
            cancelled.append(stage.bead_id)
    recorded = gc.set_metadata(
        anchor_id,
        {"lite.result": "abandoned", "lite.abandoned_at": _now(), "lite.abandoned_reason": why,
         "lite.abandoned_gate": gate.value.kind.value},
    )
    if isinstance(recorded, Err):
        return recorded
    cleared = gc.unset_metadata(anchor_id, GATE_RECORDS)
    if isinstance(cleared, Err):
        return cleared
    failed = gc.set_metadata(gate.value.gate_id, {"gc.outcome": "fail"})
    if isinstance(failed, Err):
        return failed
    closed = gc.close(gate.value.gate_id, f"abandoned by a human: {why}"[:500])
    if isinstance(closed, Err):
        return closed
    lines = [f"Abandoned {anchor_id}: closed gate {gate.value.gate_id} as failed, so the item fails."]
    if build.value is not None:
        lines.append(
            f"Cancelled build {build.value.bead_id}: {len(cancelled)} open stage beads closed as skipped; "
            "it fails once its implement drain finishes."
        )
    return Ok(Done("\n".join(lines)))


def resume(gc: Gc, anchor_id: str, reason: str, escalate: bool, who: str) -> Outcome:
    """Human command: pass the open gate of the item serving ``anchor_id`` after a card repair.

    Without ``escalate`` the card must differ from the text that blocked, kept
    as ``card.v<k>.md`` when the gate opened, and parse as a sealed card for
    the same bead: the card moves to revision k+1 and its next attempt is the
    first T1 attempt, whose attempt-start checks the repair at the base. With
    ``escalate`` the card must be unchanged, and the next attempt is the first
    at the tier above the one that stopped. Either way the choice is recorded
    for the approval step, the gate records are removed and the gate closes.

    A run cut short after recording its choice closes the gate when run again.
    """
    why = reason.strip()
    if not why:
        return Err("--reason is required: say what was wrong with the card, or why a stronger tier should try it")
    gate = _open_gate(gc, anchor_id)
    if isinstance(gate, Err):
        return gate
    anchor = gate.value.anchor
    if anchor.meta(RESUME_TIER):
        log.info("resume of %s was recorded already; closing the gate", anchor_id)
        return _close_resumed(gc, gate.value, anchor.meta(RESUME_TIER))
    root = anchor.meta("lite.artifact_dir")
    if not root:
        return Err(f"{anchor_id} has no lite.artifact_dir; prepare-worktree records it")
    ref = card_at(anchor, anchor.meta("lite.gate_card"), f"the gate of {anchor_id}")
    if isinstance(ref, Err):
        return ref
    files = Layout(Path(root)).card(ref.value)
    revision = _revision(anchor.meta(ref.value.revision_key) or "1")
    if isinstance(revision, Err):
        return Err(f"{anchor_id} has {revision.error}")
    stopped = parse_attempt(anchor.meta("lite.blocked_at"))
    if isinstance(stopped, Err):
        return Err(f"{anchor_id} records no attempt that stopped at the gate: {stopped.error}")
    blocked = _read(files.archived(revision.value))
    if isinstance(blocked, Err):
        return Err(f"the text that blocked is missing, so the repair cannot be told apart: {blocked.error}")
    current = _read(files.card)
    if isinstance(current, Err):
        return current
    changed = current.value != blocked.value
    sealed = _sealed_card(files.card, anchor_id)
    if isinstance(sealed, Err):
        return Err(f"{files.card}: {sealed.error}")
    stamp = {"resumed_at": _now(), "resumed_by": who, "reason": why,
             "blocked_reason": anchor.meta("lite.blocked_reason"), "blocked_at": stopped.value.key}
    if escalate:
        if changed:
            return Err(
                f"{files.card} differs from the text that blocked ({files.archived(revision.value)}): "
                "drop --escalate to run the repaired card from T1, or restore the card to escalate"
            )
        following = escalated(stopped.value)
        if isinstance(following, Err):
            return Err(f"cannot escalate {anchor_id}: {following.error}; repair the card or abandon the item")
        tier = following.value.tier
        record = f"{ref.value.prefix}escalation.{stopped.value.key}."
        values = {f"{record}{key}": value for key, value in {**stamp, "to": tier.value}.items()}
    else:
        if not changed:
            return Err(
                f"{files.card} is unchanged since it blocked: repair it first, or pass --escalate "
                "to give the same card to the next tier"
            )
        tier = Tier.T1
        new = revision.value + 1
        record = f"{ref.value.prefix}revision.{new}."
        values = {f"{record}{key}": value for key, value in stamp.items()} | {ref.value.revision_key: str(new)}
    recorded = gc.set_metadata(anchor_id, values | {RESUME_TIER: tier.value})
    if isinstance(recorded, Err):
        return recorded
    log.info("resume of %s: next tier %s, records %s", anchor_id, tier.value, sorted(values))
    return _close_resumed(gc, gate.value, tier.value)


def _close_resumed(gc: Gc, gate: OpenGate, tier: str) -> Outcome:
    cleared = gc.unset_metadata(gate.anchor.bead_id, (*GATE_RECORDS, "lite.blocked_reason"))
    if isinstance(cleared, Err):
        return cleared
    passed = gc.set_metadata(gate.gate_id, {"gc.outcome": "pass"})
    if isinstance(passed, Err):
        return passed
    closed = gc.close(gate.gate_id, f"resumed by a human; next: {tier}")
    if isinstance(closed, Err):
        return closed
    return Ok(Done(f"Resumed {gate.anchor.bead_id}: closed gate {gate.gate_id}; next: {tier}."))


def land(ctx: Ctx) -> Outcome:
    """Fast-forward the item's target branch to the approved attempt."""
    found = _claimed_step(ctx, "land")
    if isinstance(found, Err):
        return found
    item = found.value
    anchor = item.anchor
    if not anchor.meta("lite.passed_tier"):
        return _fail(ctx, item.step, f"{anchor.bead_id} has no approved attempt (lite.passed_tier)")
    workdir = _workdir(item)
    target, base = anchor.meta("target"), anchor.meta("lite.base_commit")
    if isinstance(workdir, Err) or not target or not base:
        return _fail(ctx, item.step, f"{anchor.bead_id} lacks work_dir, target or lite.base_commit")
    landed = gitops.land(ctx.env.rig_root, workdir.value, target, base, f"land {item.root.bead_id}")
    if isinstance(landed, Err):
        recorded = ctx.gc.set_metadata(anchor.bead_id, {"lite.result": "land-refused"})
        if isinstance(recorded, Err):
            log.warning("could not record the refused land on %s: %s", anchor.bead_id, recorded.error)
        return _fail(ctx, item.step, f"refused: {landed.error}")
    recorded = ctx.gc.set_metadata(anchor.bead_id, {"lite.landed_commit": landed.value.commit, "lite.result": "landed"})
    if isinstance(recorded, Err):
        return recorded
    closed = _close_step(ctx, item.step, "pass", landed.value.message)
    return closed if isinstance(closed, Err) else Ok(Done(landed.value.message, drain=True))


def _fail(ctx: Ctx, step: Bead, reason: str) -> Outcome:
    closed = _close_step(ctx, step, "fail", reason)
    return closed if isinstance(closed, Err) else Ok(Done(f"Step failed: {reason}", drain=True))


def _item_summary(ctx: Ctx, item: Item, landed: str, target: str) -> Result[summaries.ItemSummary, str]:
    """Collect what lite recorded about a landed item into its summary."""
    anchor = item.anchor
    base = anchor.meta("lite.base_commit")
    if not base:
        return Err(f"{anchor.bead_id} has no lite.base_commit")
    raw_total = anchor.meta("lite.cards")
    total = _revision(raw_total or "1")
    if isinstance(total, Err):
        return Err(f"{anchor.bead_id} has no valid lite.cards (got {raw_total!r})")
    layout = _layout(ctx, item)
    found: list[summaries.CardSummary] = []
    for number in range(1, total.value + 1):
        ref = CardRef(number, total.value, not raw_total)
        files = layout.card(ref)
        card = _sealed_card(files.card, anchor.bead_id)
        if isinstance(card, Err):
            return Err(f"{ref.label}: {card.error}")
        revision = _revision(anchor.meta(ref.revision_key) or "1")
        if isinstance(revision, Err):
            return revision
        approved = anchor.meta(f"{ref.prefix}approved_attempt")
        outcomes: tuple[checks.CommandOutcome, ...] | None = None
        if approved:
            attempt = parse_attempt(approved)
            if isinstance(attempt, Err):
                return attempt
            outcomes = donewhen.recorded_outcomes(donewhen.State(files.attempt_dir(attempt.value) / "checks"))
        found.append(
            summaries.CardSummary(
                number, total.value, card.value.section(cards.Section.GOAL),
                anchor.meta(f"{ref.prefix}passed_tier") or "unknown", revision.value, approved, outcomes,
            )
        )
    changed = gitops.git(ctx.env.rig_root, "diff", "--name-only", base, landed)
    if isinstance(changed, Err):
        return changed
    names = tuple(line for line in changed.value.splitlines() if line.strip())
    return Ok(summaries.ItemSummary(anchor.bead_id, anchor.title, target, base, landed, tuple(found), names))


def _write_summary(ctx: Ctx, item: Item, landed: str, target: str) -> Result[Path, str]:
    collected = _item_summary(ctx, item, landed, target)
    if isinstance(collected, Err):
        return collected
    path = _layout(ctx, item).summary
    written = _write(path, summaries.render(collected.value))
    return written if isinstance(written, Err) else Ok(path)


def close_anchor(ctx: Ctx) -> Outcome:
    """Close the work bead once its change has landed, after writing its implementation summary.

    The summary is evidence for a build's summarize-implementation stage, not
    part of the change: when it cannot be written, the reason is recorded as
    ``lite.summary_error`` and the bead still closes.
    """
    found = _claimed_step(ctx, "close-anchor")
    if isinstance(found, Err):
        return found
    item = found.value
    anchor = item.anchor
    landed, target = anchor.meta("lite.landed_commit"), anchor.meta("target")
    if not landed or not target:
        return _fail(ctx, item.step, f"{anchor.bead_id} has no lite.landed_commit or target")
    if not gitops.is_ancestor(ctx.env.rig_root, landed, f"refs/heads/{target}"):
        return _fail(ctx, item.step, f"refs/heads/{target} does not contain {landed}")
    written = _write_summary(ctx, item, landed, target)
    if isinstance(written, Err):
        log.warning("no implementation summary for %s: %s", anchor.bead_id, written.error)
        summary_record = {"lite.summary_error": written.error[:500]}
    else:
        log.info("implementation summary of %s: %s", anchor.bead_id, written.value)
        summary_record = {summaries.SUMMARY_PATH_KEY: str(written.value)}
    recorded = ctx.gc.set_metadata(anchor.bead_id, summary_record)
    if isinstance(recorded, Err):
        return recorded
    closed_anchor = ctx.gc.set_metadata(anchor.bead_id, {"gc.outcome": "pass"})
    if isinstance(closed_anchor, Err):
        return closed_anchor
    shut = ctx.gc.close(anchor.bead_id, f"landed {landed} on {target}")
    if isinstance(shut, Err):
        return _fail(ctx, item.step, f"could not close {anchor.bead_id}: {shut.error}")
    after = ctx.gc.show(anchor.bead_id)
    if isinstance(after, Err) or after.value.status != "closed":
        return _fail(ctx, item.step, f"{anchor.bead_id} did not read back as closed")
    closed = _close_step(ctx, item.step, "pass", f"closed {anchor.bead_id}: landed {landed} on {target}")
    return closed if isinstance(closed, Err) else Ok(Done(f"Closed {anchor.bead_id}.", drain=True))
