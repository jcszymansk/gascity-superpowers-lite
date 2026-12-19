# superpowers-lite

A Gas City pack that runs the [superpowers](https://github.com/gastownhall/gascity-packs/tree/main/superpowers)
build pipeline with a tiered implementation loop. Brainstorming, the written spec, the plan, plan
review and decomposition are superpowers' own. Implementation and the final whole-branch review
change:

| | superpowers | superpowers-lite |
|---|---|---|
| Per task | one implementer session (the city's default model) doing TDD, then a spec-compliance and a code-quality reviewer, up to 6 review loops | a card cutter turns the task into a card with `done_when` commands; executors on cheap, middle and strong slots (T1 to T3) attempt it within a budget, each attempt checked by script and reviewed once; T3 needs a human's approval |
| A task that cannot be done as written | the review loop runs out | the item waits at a card gate until a human repairs the card (`resume`) or gives it up (`abandon`) |
| Whole-branch review | superpowers' code and quality reviewers, fixes by the implementer, all on the city's default provider | the same loop on lite's agents and slots (`lite-review`, `lite-review-cross`, `lite-review-fix`); the fixer removes its worktree, so `commit-docs` finds the branch free |
| Lasting documents | stay with the other artifacts | requirements, design and final report are committed to the integration branch (see "Build documents") |

## Formulas

| Formula | Extends | Use |
|---|---|---|
| `superpowers-lite-build` | `superpowers-build` | A feature, from brainstorming to publish; its `implement` step drains the decomposed tasks through `superpowers-lite-work-item`. Sling this. |
| `superpowers-lite-work` | none | Bugfixes and small changes with no build plan, or an already approved convoy: drain a convoy of work beads. Sling this. |
| `superpowers-lite-work-item` | none | One work bead: a task card, a T1 attempt and its verify step. Internal. |
| `superpowers-lite-next` | none (expansion) | What follows a verify or approval step: an attempt at some tier, a human gate, or land. Internal. |
| `superpowers-lite-code-review` | none (expansion) | `superpowers-lite-build`'s `review` step: superpowers-code-review's loop with its three lanes on `branch-reviewer`, `cross-reviewer` and `branch-fixer`. The operator steps keep superpowers' texts. Internal. |

Apart from `docs_dir` and the ladder budget (`lite_t1_attempts` to `lite_t3_rounds`, see "Ladder
budget"), all `superpowers-lite-build` variables are superpowers' own; see its README.
`implementation_formula` and `implementation_item_formula` name the lite formulas;
`implementation_target` and `code_review_formula` route no step (`prepare` only records them). Only
`drain_policy=separate` is allowed: each tier is its own agent, so the loop cannot share one
session, and the build's `prepare` step blocks any other policy.
`brainstorming_approval_mode` defaults to `interactive` instead of superpowers' `autonomous`, so
`superpowers-lite-build` mails `human` and waits for approval of the design and again of the
written spec. Pass `--var brainstorming_approval_mode=autonomous` to let agents approve them.

## Requirements

- **The superpowers pack at `390cac1a`.** This pack imports it (`pack.toml`). Lite overrides
  superpowers steps by id and replaces them whole, so a different superpowers revision can silently
  drop or duplicate steps. Bump both together, and recompile every lite formula after a bump.
- **Rig imports.** Each rig that runs lite needs superpowers and `gascity/roles` imported, as
  superpowers itself requires, plus the check scripts in `<rig>/.gc/scripts/`. Besides its own
  agents, lite routes to `gc.run-operator`, the superpowers stage agents, and the
  `implementation_target` role, which superpowers' review fix loop uses.
- **`[daemon] auto_reap_closed_bead_worktrees = true`** in `city.toml`. Item worktrees live at
  `$GC_CITY/.gc/worktrees/<rig>/<bead>`, where gc's reaper removes them once the bead is closed and
  the tree is idle, clean and merged.
- **A `default_branch`** in the rig's `city.toml` entry. The default branch is never a target.
- **`python3` 3.11 or later** on the agents' `PATH`, for the pack commands (standard library
  only).

## Usage

Import the pack where the formulas should be visible, for example at city scope in `pack.toml`:

```toml
[imports.superpowers-lite]
source = "https://github.com/jcszymansk/gascity-superpowers-lite"
version = "sha:<commit>"
```

The repository has no release tags yet, so pin a commit. While editing the pack, point `source` at
a local clone instead, as described below.

Then run `gc import install`, create a target bead, and sling:

```sh
gc sling <rig>/gc.run-operator <bead> --on superpowers-lite-build \
  --var artifact_root=$GC_CITY/.gc/artifacts/<rig>/<name>/build
```

A local-path import (`source = "/path/to/gascity-superpowers-lite"`, written into the TOML by hand,
with no `version`) is read in place, so edits to the clone take effect on the next formula compile,
including drains that are already running.

To switch a running superpowers build to lite at implementation, let it finish spec approval,
retire it, and sling `superpowers-lite-build` with `requirements_path` set to the approved spec.

Keep `artifact_root` outside the rig repository. The artifacts (reviews, logs, per-task evidence)
are not code, and an agent that finds them inside the repository tends to commit them, often to
the default branch and apart from the code they describe.

The build's `implement` step drains the task beads that decompose filed, each through the loop
described in "Work beads": gates, budgets, `resume` and `abandon` work the same way there.
Decompose's convoy carries the build's target, so every task lands on the build's branch, in the
order of decompose's `blocks` edges.

## Work beads (no build plan)

`superpowers-lite-build` suits a feature: brainstorming, a spec, a plan and decomposition before any
code. For a bugfix or a small change to an existing project, write the bead itself as the
specification (description and acceptance criteria), put it in a convoy and sling
`superpowers-lite-work`:

```sh
gc convoy create <name> <bead>...            # optionally --target <branch>
gc sling <rig>/superpowers-lite.operator <convoy> --on superpowers-lite-work
```

Each bead becomes one item, run by the pack's own agents, each step in a fresh session:

1. `operator` creates the item's worktree at `$GC_CITY/.gc/worktrees/<rig>/<bead>` and records
   the item's ladder budget (see `docs/design/lite-v2.md`, "Configuring the budget").
2. `card-cutter` turns the bead into task cards: the files the change may touch (paths or
   `*`/`**` patterns, any number; files an attempt changes beyond them go to the reviewer), the existing
   code it depends on, numbered steps, and `done_when` commands that pass only when the work is
   done. A card is sized by the design it must settle, typically half a day of a competent
   developer's work once settled, not by time or file count. A bead larger than that is cut into
   up to 10 cards, done in order; `--blocked` (`lite.result = uncuttable`) is for a bead that is
   unclear or needs a human decision. A card holds no implementation or test code. The validator allows code blocks only in
   `## Interfaces` (up to 40 lines of signatures) and `## Context`, whose lines must exist in the
   repository. The checklist for the card's kind (`bugfix`
   or `tdd-feature`, from `assets/kinds/`) is then pasted in. `cut-card-start` prints a worked
   example card (`assets/templates/card-example.md`), and the step text keeps the cutter to the
   bead and the worktree at `HEAD`, because cutters otherwise go looking for earlier cards and
   solutions on disk. `cut-card-finish` runs the first card's `done_when` at `HEAD` and refuses a
   command that fails there unless the card's `## Baseline` says why (the test it runs is new in
   the card); a later card gets the same check on its own base before its first attempt. That base
   is the commit the previous card's review just checked, so a command lite saw pass at that commit
   (the full test suite, the package build) is not run again; passes are remembered per rig and
   commit under `$GC_CITY/.gc/runtime/superpowers-lite/proven/`, failures never.
3. `executor-t1` does the first card in the worktree. The pack command it finishes with commits the work
   under a subject the executor writes in the repository's documented commit convention (imperative,
   lowercase, at most 72 characters when none is documented), with a `Bead: <id>` trailer and a
   `Lite-Attempt` trailer naming the attempt (`t1`, or `2/3 t1` on a card of a split item), plus a
   `Co-Authored-By` trailer for each `--co-author 'Name <email>'` it passes.
4. The card reviewer of the attempt's tier (`card-reviewer-t1`, `-t2` or `-t3`) runs the checks,
   then reviews the diff against the card. The checks fail an
   attempt whose report is missing, whose executor reported a blocker, or that leaves uncommitted
   changes, changes nothing, adds a skip marker or fails a `done_when` command. Files outside the
   card and removed tests are listed for the reviewer to judge.
5. The reviewer approves, asks to correct, or restarts; failed checks count as correct, or as
   restart when the same check also failed the previous round. An approved attempt on a card with
   cards after it starts the next card at T1, from the approved commit; an approved attempt on the
   last card lands. Correct runs the next round of the same attempt, from its commit and with its
   findings, while the tier's budget has rounds left; restart, or correct in the last round, starts
   the next attempt from where the card started, with every earlier round's findings and the last
   diff as context. With no attempts left the card escalates to `executor-t2`, then, after a mail
   to `human` and an approval, to `executor-t3` (see "Approving a T3 attempt"); a later T3 round or
   attempt needs no second approval. An executor that reports a blocker in the work
   (`--blocker work`) escalates at once; a blocker in the card (`--blocker card`, or a later card
   failing its base check) stops the item at a card gate with a mail to `human`, since every tier
   would get the same card (see "Card gates"). When
   T3's budget runs out the item fails and `human` gets a mail with the findings. Each tier's
   budget is set below.
6. `operator` lands every card's work on the item's target branch at once and closes the bead. A
   script then writes `summary.md` in the item's artifact directory: each card's goal and the tier
   (and revision) it passed at, the landed commit, the files changed, and the `done_when` results
   of each approved attempt. The bead records the path as `gc.implementation.summary_path`, which
   a build's `summarize-implementation` stage reads.

The target branch is the bead's `target` metadata, else the convoy's, else `lite/<bead id>`. The
default branch is never a target; merging stays a human step. The worktree starts from the target
branch if it exists, otherwise from the default branch, with its submodules checked out (from the
rig's own submodule clones where it has them). Land moves the target by compare-and-swap and refuses
when the target moved since the item started. A drain runs its items at once, so beads that share a
target must be ordered with `blocks` edges (`gc bd dep add <later> <earlier> --type blocks`); beads
with their own `lite/<id>` targets need no ordering.

A failure ends the item without sending agents to steps that can only refuse. The item's steps
form one gc scope with `gc.on_fail = "abort_scope"`: when one closes failed (a worktree that
cannot be prepared, an uncuttable bead, a blocked verify), gc skips the steps still waiting,
including those verify bonded at runtime, and the item fails. A failed item does not stop the
drain, but its `blocks` successors do not run on a target that lacks it: prepare-worktree fails
an item whose predecessor is still open, and records `lite.result = skipped`. Lite closes a work
bead only once it lands, so a closed predecessor is done: closing a failed bead by hand, whatever
its `lite.result`, lets the chain go on without it.

gc runs the abort when a member closes, and has been seen to miss the failed outcome and run none,
leaving the next step claimable. `claim` therefore checks the item's scope first: a step claimed
after a member closed failed closes itself failed (`skipped: an earlier step of this item
failed: ...`) instead of being worked, which triggers the abort again.

The work bead records the outcome: `lite.cards` and the current `lite.card`, `lite.kind` (each
card's kind once, comma-separated), one `lite.attempt.<attempt>` entry per attempt (`t1`, `t1.r2` for round 2,
`t1.a2` for a second attempt, `t2.a2.r3`; `approved`, or `correct: ` or `restart: ` and the check
or review finding), `lite.attempt.<attempt>.failed_checks` when checks failed it,
`lite.last_rejected`, `lite.passed_tier`, `lite.card_overlap.<attempt>` (how many of the attempt's
added lines of 12 or more characters appear verbatim in the card, such as `4/333`),
`lite.files_touched.<attempt>`, per attempt the sessions and slots that executed and reviewed
it with their times (`lite.attempt.<attempt>.executor_sessions`, `.executor_provider`,
`.started_at`, `.finished_at`, `.reviewer_sessions`, `.reviewer_provider`, `.review_started_at`,
`.done_when_seconds`, `.verified_at`), the ladder budget with its source
(`lite.budget.<tier>.attempts`, `lite.budget.<tier>.rounds`, each with a `.source` of `var`, `env`
or `pack`), and `lite.result` (`landed`, `blocked`, `uncuttable`,
`land-refused` or `skipped`). An item of several cards keeps the per-card entries under
`lite.card.<n>.` instead (`lite.card.2.attempt.t1`, `lite.card.2.passed_tier`, and
`lite.card.<n>.base_commit` for where card n starts), and its `lite.passed_tier` is the highest tier
any card needed. Drafts, cards, reports, diffs and findings are kept under
`$GC_CITY/.gc/artifacts/<rig>/superpowers-lite/<bead>/` (`drafts/<n>.md`, `cards/<n>/`).

### Ladder budget

Each tier gets a number of attempts (each starting from where the card starts) and of rounds per
attempt (each continuing the previous round). The pack defaults are T1 1 attempt of 2 rounds, T2
and T3 1 attempt of 1 round. Set any of them, as whole numbers from 1 to 10, highest precedence
first:

```sh
gc sling <rig>/superpowers-lite.operator <convoy> --on superpowers-lite-work --var lite_t1_rounds=3
```

```toml
# city.toml
[[rigs]]
name = "<rig>"
formula_vars = { lite_t1_attempts = "3", lite_t1_rounds = "3" }

[workspace]
env = { LITE_T1_ATTEMPTS = "2", LITE_T2_ROUNDS = "2" }
```

The names are `lite_<tier>_<attempts|rounds>` as formula vars and `LITE_<TIER>_<ATTEMPTS|ROUNDS>`
in the environment. `prepare-worktree` resolves the budget once per item and records it on the
work bead, so a change reaches only items prepared after it; an invalid value fails the item.
A tier runs at most attempts × rounds executor sessions and as many reviews.

### Approving a T3 attempt

T3 runs on the most expensive slot, so it waits for a person. The mail names the command:

```sh
gc superpowers-lite approve --rig <rig> <bead>
```

It closes the item's approval gate and needs no agent environment. Leave the mail alone to keep
the item waiting, or give the item up with `abandon` (see "Giving up an item").

### Card gates

A card that cannot be met as written stops its item at a card gate instead of failing it. The
item keeps its worktree, the commits of the cards that passed and its place in the drain, so the
items after it wait. The mail to `human` names the card file, the executor's reason and the
findings; the work bead records the gate (`lite.gate = card`, `lite.gate_card`, `lite.blocked_at`)
and the reason (`lite.blocked_reason`). `approve` refuses a card gate.

When the gate opens, lite keeps the card's text as `cards/<n>/card.v<k>.md`. Repair the card in
place (`cards/<n>/card.md`, or `card.md` for an item of one card), then run

```sh
gc superpowers-lite resume --rig <rig> <bead> --reason "<what was wrong with the card>"
```

`resume` refuses a card that is unchanged, no longer parses as a sealed card, or names another
bead. It moves the card to its next revision (`lite.revision`, or `lite.card.<n>.revision`), and
the item starts again from T1 with the full budget. Attempt keys on revision k carry a `v<k>.`
prefix (`v2.t1`, `v2.t1.r2`), so earlier attempts keep their artifacts. The first attempt on a
repaired card reruns the base check: a repair that still cannot pass stops at a new card gate
without an executor session. Every session on a repaired card, executor or reviewer, is told why
the card was repaired and gets the repair as a diff (`cards/<n>/card.v<k>.diff`); the first
attempt also gets the last attempt's findings, diff and report from before the repair. The anchor
records the repair under `<prefix>revision.<k>.`
(`reason`, `blocked_reason`, `blocked_at`, `resumed_at`, `resumed_by`).

If the card is sound and the executor misjudged it, `resume --escalate --reason "<why>"` keeps the
card and gives it to the tier above the one that stopped, recorded under
`<prefix>escalation.<attempt>.`. `resume` also works at a T3 gate, for a card that only a human
sees is at fault.

### Giving up an item

```sh
gc superpowers-lite abandon --rig <rig> <bead> [--reason "<why>"]
```

closes the item's open gate, card or T3, as failed, so the item fails, and records
`lite.result = abandoned` with the reason on the work bead. When the item belongs to a
`superpowers-lite-build`, `abandon` first cancels the build: it closes the build's open stage
beads after implement as skipped, the last stages first, so none becomes ready on the way, and
leaves the implement drain and `workflow-finalize` open. The build then fails once its drain
finishes, and no review runs on a branch missing the abandoned work. If a later stage is already
claimed, `abandon` changes nothing.

### Agents and model slots

The agents name only model slots, providers declared in `pack.toml`, so a city moves an agent to
another model or harness by redefining its slot under the same name in `city.toml`:

| Agent | Slot | Default model |
|---|---|---|
| `operator` | `lite-ops` | as `lite-t1` |
| `card-cutter` | `lite-plan` | as `lite-t3` |
| `executor-t1` | `lite-t1` | `claude-haiku-5-5`, effort medium |
| `executor-t2` | `lite-t2` | `claude-sonnet-5`, effort high |
| `executor-t3` | `lite-t3` | `claude-opus-5-5`, effort high |
| `card-reviewer-t1` | `lite-card-review-t1` | as `lite-t2` |
| `card-reviewer-t2` | `lite-card-review-t2` | as `lite-t2` |
| `card-reviewer-t3` | `lite-card-review-t3` | as `lite-t3` |
| `branch-reviewer` | `lite-review` | as `lite-t3` |
| `cross-reviewer` | `lite-review-cross` | as `lite-t3` |
| `branch-fixer` | `lite-review-fix` | as `lite-t3` |

```toml
[providers.lite-t1]
base = "builtin:pi"
option_defaults = { model = "opencode-go/deepseek-v4.1-flash" }
```

The reviewer is the only gate between a cheap executor and the target branch, so T1 work is
reviewed one model up by default. A review reads the card, the diff and the report and runs no
exploration or build of its own, so it costs far less than an attempt on the same model. To have
Haiku review Haiku, point `lite-card-review-t1` back at `lite-t1`. `lite-review-cross` is meant
for another model family, as a second opinion. A city-scope import puts the
agents in every rig; rigs need no import of their own.

The three whole-branch review agents work as `gc-role-worker` agents, not through pack commands:
their lanes close their own beads with the verdict keys gascity's review check reads. superpowers'
agents share lite's namespace, so no lite agent may take a superpowers agent's name
(`code-reviewer`, `review-fixer`, `plan-reviewer` and the rest); gc refuses the duplicate.

### Pack commands

Agents never run `bd`, `git commit` or `git push`, and never type a bead id. Each step's text names
`gc superpowers-lite <command>`, which finds the agent's claimed step, does the work, records the
result and closes the step: `claim`, `prepare-worktree`, `cut-card-start`, `cut-card-finish`,
`attempt-start`, `attempt-finish`, `run`, `verify`, `verdict`, `approval`, `land` and `close-anchor`,
plus `long-run` for agents outside the loop.
Executors run builds and tests through `run '<command>'`, and `verify` runs `done_when`, in a runner
that outlives the agent's session and is waited for in calls under two minutes, because gc drains
a session that sits idle at its prompt while it holds a step. `long-run '<command>'` gives the same
runner to agents that hold no lite step: the finisher, whose `finalize` text lite-build overrides
for it, and the three whole-branch review lanes. It needs no claim, runs in the current directory
or `--dir`, and a restarted session that repeats the line attaches to the run still going. On
Paintbrush build 6, before it existed, gc restarted the finisher 30 times in 100 minutes, each
restart killing the test suite it had left running in the background. The code is in `assets/litetools/`; every command logs to
`$GC_CITY/.gc/runtime/superpowers-lite/commands.log`.

Tests: `uv sync`, then `uv run pytest` and `uv run mypy`. `tests/step-blocks.test.sh` runs the
commit-docs block, cut from its step text, against a throwaway repository.

### Calibration cards

`calibration/<rig>/<slug>/` holds cards rebuilt from real commits, for replaying against
different slot bindings (the calibration formula comes in a later phase). `source.toml` names the
base commit, the solution commit and its test files. Each card's first `done_when` command fails
at the base with the solution's tests added and passes at the solution. The first four come from
simpletracker: `time-input`, `entry-draft` and `set-time-worked` (`tdd-feature`), and
`import-token-scan` (`bugfix`, the hardest, a hand-written tokenizer).

## Build documents

`superpowers-lite-build` adds a `commit-docs` step between `finalize` and `publish`. It takes the
integration branch from the input convoy's `target` (the formula requires one) and commits the
approved requirements, the design and the final report on top of the branch's tip, under
`<docs_dir>/<workflow root id>/` (`docs_dir` defaults to `docs/build`). The commit carries a
`Bead: <id>` trailer for each source bead, so the documents merge together with the code and
`publish` pushes both. The step moves the branch by compare-and-swap and fails, leaving the branch
alone, if the branch is missing or checked out, or moves during the step. If a finisher records
`gc.build.finalize_head` (`<branch>@<commit>`), the step also refuses a branch that has moved past
it. No pack writes that key today; the step required it until 2026-11-29, so it failed whenever its
agent followed the text.

## How the borrowed step texts resolve

`publish` in `superpowers-lite-build` reuses gascity's prose: it points at
`../assets/workflows/build-base/publish.md`, a path that does not exist in this repo. That is
intended: per the Gas City formula spec, a `../assets/...` path resolves through the same layer
order as the formula itself, so it finds the gascity pack's file. An override step must name its
`description_file` again, because a child step replaces the parent step whole and inherits none of
its fields. An unresolvable path fails at compile time.

## Origin

Written in the gcexp city on 2026-10-11 and 2026-10-12 and moved here unchanged from gcexp commit
`45db1cb`.
