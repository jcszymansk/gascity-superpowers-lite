# superpowers-lite v2: tiered delegation

Status: phase 1 closed 2026-11-07, phase 2 designed 2026-12-12 and not built (see "Phase 2:
lite-build on the tiered loop"). Ladder budgets, verdicts and per-tier
reviewers proposed 2026-11-14 (see "Ladder budgets, verdicts and reviewers"). Proposed
2026-11-06 against superpowers-lite at `23a64c6`, superpowers at `390cac1a`, gc 1.5.1.

## Goal

Run most of a build on cheap models. Strong models write the requirements, the design and the
plan, and review the result. Cheap models carry out one small, precisely specified task at a time.
Scripts check every cheap result before any model reviews it, and a task that fails moves up one
model tier on its own.

The pack names no model and no harness. A city binds models to the pack's slots in `city.toml`,
so a new model release, a retired model or a change of subscription is a three-line edit there,
and a stranger who imports the pack can bind whatever they have.

## Non-goals

- A catalog of dozens of persona agents. The OpenCode fork reviewed for this design
  (`danbak0757/opencode`) ships 67; 48 of them are a title, one sentence of responsibility and
  shared boilerplate. Specialist knowledge goes into per-task checklists instead (see "Task kinds").
- Agents choosing other agents at run time. gc formulas are static graphs; optional lanes use
  compound-engineering's selector and gate pattern where needed.
- Changing the build-base pipeline. No stage is added, renamed or reordered.

## Evidence behind the design

- **This city's cheap-model failures were about gc, not about code.** Sonnet closed drain item
  roots instead of releasing them (`gcexp/city.toml`, 2026-10-11, nt-38ut), so the implementer
  went back to Opus. A model on simpletracker substituted `{target}` in a prompt path
  (smt-2u6a). City management ran on pi from 2026-10-23 and went back to Claude a week later.
  Cheap agents therefore never touch bead lifecycle in v2.
- **superpowers plans are already written for an executor with no context.** `writing-plans`
  asks for exact file paths, complete code in every step and exact commands with expected
  output (`superpowers/skills/writing-plans/SKILL.md:10,117-119`). Cards deliberately leave that
  code out; see "Task card".
- **Strong planner, cheap editor works elsewhere.** Aider's architect mode with o3 planning and
  GPT-4.1 editing scored 83% on the polyglot benchmark for less than o3 alone. The owner ran a
  similar setup earlier in 2026 with Sonnet planning and gpt-5-mini coding.
- **Cross-family review already runs here.** simpletracker reviews on gpt-6-luna while its
  other roles run on deepseek-v4.1-flash.

## Decisions

| # | Decision |
|---|---|
| D1 | v2 is the next version of superpowers-lite, not a separate pack. It keeps the superpowers import for now (see "Relation to superpowers"). |
| D2 | Lite ships its own agent for every step it controls, each bound to a slot. It stops routing to `superpowers.*` and `gc.*` role agents, which a pack cannot bind to its slots. |
| D3 | Escalation from T1 to T2 runs automatically. Escalation to T3 waits at a human gate until the cost per item is known from calibration. |
| D4 | An escalated attempt starts from a reset worktree, at the commit where its card starts. It receives the failed diff and the check output as context, not as a starting point. |
| D5 | Hooks: patch `install_agent_hooks` per city until gc installs hooks for an agent's resolved harness; draft that upstream issue together with a rig-level provider alias. Lite never files them; the owner does. |

## Pipeline

| build-base stage | superpowers-lite v1 | v2 |
|---|---|---|
| prepare | inherited | same |
| requirements | brainstorm and spec loops, human approval | same, on `lite-plan` |
| plan | `writing-plans` | lite's `plan-author`: card-shaped tasks without code (phase 2b) |
| plan-review | superpowers review loop | same, plus one question: can each task go to a cheap model exactly as written? |
| decompose | scope-only task beads pointing into the plan | same; each item's cards are cut when it starts, from the live worktree |
| implement, per item | TDD implementer, one reviewer, one fix round | **tiered loop** (see "Per-item loop") |
| review | code review and gap-analysis fan-out | same, on `lite-review` and `lite-review-cross` |
| finalize, commit-docs, publish | superpowers and lite | same |

`superpowers-lite-work` keeps its shape: each work bead is cut into one or more cards, which run
the same per-item loop in order. A well-written bug bead is already close to a card, so this is the cheapest
route through the pack and the first one to build.

## Model slots

A slot is an ordinary gc provider with a `lite-` name, declared in `pack.toml`. Pack agents name
a slot as their `provider` and set no `option_defaults`, so the slot alone decides harness,
model, effort, flags and upstream.

```toml
# pack.toml: defaults for anyone with a Claude login
[providers.lite-t1]
base = "builtin:claude"
option_defaults = { model = "claude-haiku-5-5", effort = "medium" }

[providers.lite-t2]
base = "builtin:claude"
option_defaults = { model = "claude-sonnet-5", effort = "high" }

[providers.lite-t3]
base = "builtin:claude"
option_defaults = { model = "claude-opus-5-5", effort = "high" }

[providers.lite-plan]         # requirements, design, plan, card cutting
base = "provider:lite-t3"
[providers.lite-review]       # whole-branch review
base = "provider:lite-t3"
[providers.lite-review-cross] # second-opinion review, ideally another model family
base = "provider:lite-t3"
[providers.lite-review-fix]   # fixes for the whole-branch review (2c)
base = "provider:lite-t3"
[providers.lite-ops]          # operator chores, selectors, gates
base = "provider:lite-t1"
```

A city overrides a slot by defining a provider with the same name:

```toml
[providers.lite-t1]
base = "builtin:pi"
option_defaults = { model = "opencode-go/deepseek-v4.1-flash" }
args_append = ["--thinking", "high"]
```

### Behaviour verified on gc 1.5.1

Checked in a scratch city with a rig-imported test pack, using `gc config explain` and a Go test
that builds launch commands with gc's own `ResolveProvider` and `BuildProviderLaunchCommand`:

- A city provider replaces a pack provider of the same name. Pack providers are added only when
  the name is not yet defined (`internal/config/pack.go:241`, and `:450` for rig imports).
- Inheritance follows the override: with the city's `lite-t3` on pi, `lite-review` resolved
  `lite-review → lite-t3 → builtin:pi` and launched
  `pi -e .pi/extensions/gc-hooks.js --thinking xhigh --model openai/gpt-6-luna`.
- An unlisted Claude model id passes through verbatim:
  `claude --dangerously-skip-permissions --effort medium --model claude-haiku-5-5`.
- Per rig, a slot cannot be re-pointed; individual agents can, through a rig-scoped variant
  provider and a patch:

  ```toml
  [providers.st-t1]
  base = "builtin:pi"
  option_defaults = { model = "opencode-go/deepseek-v4.1-flash" }

  [[patches.agent]]
  rig = "simpletracker"
  name = "superpowers-lite.executor-t1"
  provider = "st-t1"
  ```

  `[[rigs.patches]]` works too, but takes `agent =` and the bare agent name, which is ambiguous
  when two imported packs share one; prefer `[[patches.agent]]`.

### Constraints that follow

- Every slot also becomes an on-demand implicit agent, at city scope and in every rig
  (`InjectImplicitAgents`). It costs nothing until something is slung to it. There is no switch
  to turn it off.
- Slot names use dashes. A provider named `superpowers-lite.t1` fails validation, because its
  implicit agent would carry the same name and agent names may not contain dots.
- Pack agents use only `lite-*` slots. An agent naming `claude` directly fails validation unless
  the city declares `[providers.claude]`.
- Every slot default sets `effort`. The builtin Claude default is `max`.
- Defaults use full model ids. gc's aliases lag: in 1.5.1 `opus` means `claude-opus-4-8` and
  `haiku` means `claude-haiku-4-5-20251001`.
- `[[patches.providers]]` has no `option_defaults`, so a city overrides a slot by redefining the
  whole block.
- The number of agents per slot stays small, because moving one rig to other models costs one
  patch per agent.

## Agents

| Agent | Slot | Replaces | Phase |
|---|---|---|---|
| `operator` | `lite-ops` | `gc.run-operator` (worktrees, bead lifecycle, land) | 1 |
| `card-cutter` | `lite-plan` | cuts each work bead's cards when its item starts, in lite-work and (from phase 2a) lite-build | 1 |
| `executor-t1` | `lite-t1` | `superpowers.implementer` | 1 |
| `executor-t2` | `lite-t2` | | 1 |
| `executor-t3` | `lite-t3` | | 1 |
| `card-reviewer-t1`, `-t2`, `-t3` | `lite-card-review-t1`, `-t2`, `-t3` | `superpowers.code-quality-reviewer` for the per-task review; one `card-reviewer` on `lite-t1` until 2026-11-14 | 1 |
| `spec-author` | `lite-plan` | `superpowers.brainstorming` | 2c |
| `plan-author` | `lite-plan` | `superpowers.writing-plans` | 2b |
| `plan-reviewer` | `lite-plan` | `superpowers.plan-reviewer` | 2b |
| `branch-reviewer` | `lite-review` | `superpowers.code-reviewer` | 2c, built 2026-12-17 |
| `cross-reviewer` | `lite-review-cross` | `superpowers.code-quality-reviewer` for the whole-branch gap analysis | 2c, built 2026-12-17 |
| `branch-fixer` | `lite-review-fix` | `superpowers.implementer` in the review-fix lane | 2c, built 2026-12-17 |
| `selector` | `lite-ops` | | 4 |

No lite agent takes a superpowers agent's name. superpowers' agents share lite's namespace, so a
lite `code-reviewer` or `plan-reviewer` fails the city's config as a duplicate agent; the whole-branch
reviewer became `branch-reviewer` for that reason, and 2b's two plan agents need names of their own.

Prompts for these agents follow four rules:

1. **No bead lifecycle in any agent.** Every agent claims, finishes and closes its step through
   pack commands (see "Scripts agents run") and never runs `bd` or `git commit`, or types a bead
   id. They share the `lite-step-worker` fragment instead of `gc-role-worker`. This is new; the
   upstream packs let every worker manage its own beads.
2. **Harness-neutral.** No Claude-only tools (Task, AskUserQuestion, slash commands), no
   "follow skill X". Whatever a step needs is in its text or in a file it is told to read.
3. **Checklists are pasted, not loaded.** The card carries its `kind` checklist (see "Task
   kinds"), so every harness and every model gets the same text and none has to decide when to
   load a skill.
4. **The drain-root guard ships with the pack**, for each supported harness: a Claude PreToolUse
   hook and a pi extension, as `gcexp/assets/pi/city-guard.js` and `guard-latch-close.py` do
   today. Deferred from phase 1: `claim` already releases a drain root itself, and agents
   that never run `bd` have nothing to guard.

## Task card

`card-cutter` writes one or more cards per work bead, as numbered drafts
(`drafts/1.md`, `drafts/2.md`, ...), and `cut-card-finish` seals card n to `cards/<n>/card.md`
under the item's artifact directory. Front matter is validated against a `lite.card.v1` schema. Step text in gc is limited to 4096 bytes, so the card
never travels in a step description.

Phase 1 cards use TOML front matter between `+++` lines (`schema = "lite.card.v1"`, `id`,
`kind`, `files`, `done_when`) and Markdown sections, validated by lite's own parser
(`assets/litetools/card.py`), which reports every problem at once. Lite does not use gascity's
build-artifact validator for cards: it checks presence only, not types, and needs PyYAML and a
schema root passed through the environment. For phase 2, the card list can ride in the
decomposition artifact, since `gc.build.decomposition.v1` accepts extra front matter (tested with
a `lite.cards` list).

| Section | Content |
|---|---|
| `goal` | One or two sentences. |
| `files` | The files the change is expected to touch, as paths or patterns (`*` within a directory, `**` across directories). No cap on their number. Files an attempt touches outside the list go to the reviewer. |
| `interfaces` | Signatures and types to add or change, without bodies. At most 40 lines of code. |
| `context` | Excerpts of the existing code the change depends on, with paths and line ranges, so the executor does not search. Every line of a code block must exist in the repository. |
| `steps` | What to change and why, and each test by name with the behaviour it pins down. No code. |
| `done_when` | Commands that must pass: the task's named test, build, lint. |
| `out_of_scope` | What not to touch, and when to stop with a blocker instead of improvising. |
| `kind` | One of the task kinds below. |
| `checklist` | The kind's checklist, pasted by a script, not by the model. |

Size: a card is as large as the design it can settle. It holds one coherent change and its
tests, typically half a day of a competent developer's work once the design is settled, so the
executor only implements. Time is a guide, never a rule, and file count is not one at all: a
rename can touch hundreds of files and stay one easy card, and a hard fix can sit in one file.
See "Card size" for the evidence. The first format capped `files` at 8 exact paths; it refused beads that an attempt handles easily (ntrecv
nt-di49w.2, 11 files) and failed any attempt that needed a file the cutter could not foresee, so
it was dropped on 2026-11-12. Verify records `lite.files_touched.<tier>` per attempt, to see
whether size predicts escalation. The schema check rejects a card without every section;
`plan-review` asks whether a junior developer could finish each card without asking anything.

Cards hold no implementation or test code. In the first real run (simpletracker, 2026-11-07) the
cards carried it: 305 of 311 and 378 of 386 added lines were verbatim in the card, and `card-cutter`
on Opus wrote 82,264 output tokens against 37,926 for `executor-t1`. Haiku passed both items without
having solved anything, and no escalation could happen. `cut-card-finish` now refuses code blocks
outside `interfaces` and `context`, code-style indented lines, long inline code and context
lines that are not in the repository. An 8 KiB limit on the rest of the card was dropped on
2026-11-08: it caused most refusals, and prose pseudocode passed it anyway. Verify records
`lite.card_overlap.<tier>` instead, the share of the attempt's added lines found verbatim in
the card, which shows copied code however the card wrote it. `card-cutter` runs on `lite-plan`
in phase 1 for safety; moving it to a cheaper slot is a calibration question.

### Card size

Until 2026-11-12 a card was "about an hour of human work", and a larger bead failed as
`uncuttable`. Two kinds of evidence say that was too small.

- **Lite's own runs.** Of 39 items landed in gcexp by 2026-11-12, 37 passed at T1 on Haiku (3 of
  them on the T1 retry). The two that reached T2 did so for reasons no model could change:
  fnr-5pfxs hit the old `tests-intact` check, and smt-rl47 was rejected for missing docstrings.
  No attempt escalated because the work was too hard for its tier, so the cards never found T1's
  limit. Meanwhile the cutter is the main expense (105,104 output tokens on Opus for smt-rl47's
  card against 74,475 for its executor), and small cards pay that cost per small change.
- **Published measurements.** METR's time horizons (Time Horizon 1.1 data,
  `metr.org/assets/benchmark_results_1_1.yaml`) put Claude 4 Opus at about 100 minutes of human
  work at 50% success and 20 minutes at 80%; METR has measured no Haiku or DeepSeek Flash. Haiku
  4.5 scores 73.3% on SWE-bench Verified, level with Sonnet 4's 72.7% (Anthropic, 2025-10). No
  public benchmark for Haiku 5.5 was found. DeepSeek V4.1 Flash reports 74.2 on DeepSWE on its
  own scaffold, but independent tests found it weaker than its scores. METR's tasks leave the
  design to the model, and a card has settled it, so a model working from a card handles more
  human time than its horizon. METR's error bars are also about 2x either way, and lite needs
  better than 50% success.

So the size rule moved from time to design: half a day once settled is a guide, and the bound is
what one card can settle. Calibration should raise card size until a real share of T1 attempts
(around 10 to 20%) escalate for capability, sized for the weakest model bound to `lite-t1`.

### Splitting a bead

A bead that needs more design than one card can carry is cut into up to 10 cards, done in order
in the item's worktree; `--blocked` (`lite.result = uncuttable`) is left for beads that are
unclear or need a human decision. Cards are sealed together, so a cut either yields every card or
none. Each card climbs the ladder on its own, starting at T1; each must pass its own `done_when`,
and its Out of scope names what later cards do.

- The anchor records `lite.cards` and the current `lite.card`. Steps pin the card they serve in
  their own `lite.card`, so a verify retried after the anchor moved on stays on its card.
- An approval with cards left records `lite.card.<n+1>.base_commit` (the approved attempt's
  commit), advances `lite.card` and bonds a T1 attempt on the next card through the same
  `superpowers-lite-next` fragment a retry uses; the formulas did not change. Only the last
  card's approval sets `lite.passed_tier` (the highest tier any card needed), so `land` moves the
  target once, with every card or with none.
- Retries and escalations reset to the card's base, and each card's diff, overlap and file count
  cover that card alone. A split item keeps per-card metadata under `lite.card.<n>.`; an item of
  one card keeps the plain `lite.` keys, so single-card records read as before.
- An item cut before the split has no `lite.cards` and keeps its one card at the artifact root.

The cards share one item and one landing, instead of becoming child beads with `blocks` edges:
creating beads mid-run would need the drain to pick them up and the edges kept in landing order,
which is what makes FreeNetRadio's drain chains fragile.

### Phase 2 and code in plans

A superpowers plan holds complete code in every step, and pasting it into a card would bring the
same problem back. Phase 2 settles it with plans without code; see "2b: plans without code".

### Task kinds

`tdd-feature`, `bugfix`, `refactor`, `tests-only`, `docs`, `migration`, `ui`. Each has a
checklist file in `assets/kinds/<kind>.md`, a short list of concrete steps for that kind of
work. For `migration`: write the down migration, run both directions against a copy, compare row
counts. Phase 1 ships `bugfix` and `tdd-feature`; phase 3 adds the kinds that escalate most.

## Per-item loop

```
card ─► executor-t1 ─► checks ─┬─ pass ─► card-reviewer ─┬─ approve ─► land, or t1 on the next card
                               │                        └─ reject ─┐
                               └─ fail ────────────────────────────┤
                                                                   ▼
                      executor-t1 retry, from the rejected attempt + its findings
                      (skipped when the executor reported a blocker)
                                                                   ▼
                      checks + card-reviewer ─ fail ───────────────┤
                                                                   ▼
                      reset worktree; executor-t2 gets card + failed diff + check output
                                                                   ▼
                      checks + card-reviewer ─ fail ─► human gate ─ approve ─► executor-t3
                                                                   ▼
                                       checks + card-reviewer ─ fail ─► blocked, mail human
```

- The ladder is a small state machine built from `on_complete`, so no agent spends a turn
  deciding whether a later attempt is needed, and attempts that are not needed never exist as
  beads. The item formula runs prepare, cut-card, the T1 attempt and a verify step. Verify (run by
  `card-reviewer`, which first runs the checks through a pack command) writes its structured
  output as `{"next": [{"action": "land", "round": "1"}]}`, or `t1` with round 2 for the T1
  retry, `t1` with round 1 for the next card, or `t2`, or `t3`, or `blocked`. Its `on_complete` bonds `superpowers-lite-next` with
  that action and round. `superpowers-lite-next` uses `condition` on
  the action to contain either the human approval gate, the attempt and another verify (which
  bonds `superpowers-lite-next` again), or only `land`. A live run on gc 1.5.1 confirmed it
  end to end (see "Open questions").
- `superpowers-lite-next` must be `type = "expansion"` with `[[template]]` steps; `fanout`
  refuses a workflow formula. Its fragments join the item workflow (`gc.root_bead_id` is the
  item root, `gc.dynamic_fragment=true`), and the item's `workflow-finalize` waits for the
  whole chain.
- Template fields use single braces (`gc.run_target = "superpowers-lite.executor-{action}"`);
  `condition` keeps double braces (`{{action}} == t3`). Item vars such as `issue` do not reach
  the fragments on their own, so the bond passes them: `vars = { action = "{item.action}",
  issue = "{{issue}}" }` in the item formula and `issue = "{issue}"` in the self-bond.
- An authored step cannot `need` the compiler's generated `<step>-fanout` control, so `land`
  cannot follow the verify step in the item formula; it lives in `superpowers-lite-next`.
- `blocked` is a verify step that closes with `gc.outcome=fail` and `next: []`: no fragment is
  bonded, and the item and its drain fail.
- Fallback if the state machine had failed at run time: a static ladder with gate steps run by
  `operator`, as compound-engineering does for its optional review lanes
  (`compound-code-review.formula.toml:93-103`). It costs one cheap agent turn per gate and
  about twice the beads (see "Open questions").
- The T3 approval (D3) is a `human` gate, one of gc's built-in gate types. The approval step
  needs `gc.run_target` set to `operator`; without one it stays open with no owner.
- Every first attempt at a tier starts from its card's base commit (D4): the item's base for the
  first card, the previous card's approved commit for the others. The `gc.continuation_group` of v1 does
  not span attempts, since each runs on a different agent.
- The item records `lite.kind`, the number of cards, the tier that passed or `blocked`, and per failed attempt the
  check or review finding that failed it. Calibration and learnings read these.
- `land` and `close-anchor` are pack commands run by `operator`. `land` is v1's compare-and-swap
  block ported to Python; it no longer reads a task review, since it requires the
  `lite.passed_tier` that only an approving verdict sets.

### Checks

The `verify` command runs every check in the reviewer's session, before the review:

| Check | Fails when |
|---|---|
| `report-valid` | the executor's report is missing or malformed |
| `executor` | the executor reported a blocker instead of a change: in the card, or in the work |
| `worktree-clean` | the attempt left uncommitted changes |
| `non-empty-diff` | the diff is empty |
| `no-skip-markers` | the diff adds a skip or ignore marker |
| `card-done` | any `done_when` command fails |

`done_when` runs in a detached runner (`litetools/donewhen.py`), double-forked into its own
session and, where a user systemd manager answers, started through `systemd-run --user --scope`
into a cgroup of its own. A new session was not enough: tmux built with systemd support starts
each pane in a `tmux-spawn-*.scope`, stopping the session stops that scope, and systemd killed the
runner with the pane. Its state lives under `<attempt dir>/checks/`: what it checks (commit and commands), its
pid, its log and, when done, its result. One `verify` waits for it at most 100 seconds
(`LITE_VERIFY_WAIT_SECONDS`), under the two minutes an agent's shell tool waits by default, and
then reports that the checks still run without closing the step. A longer wait relied on the
agent passing a longer tool timeout; Haiku did not, the tool moved verify to the background, and
the session was drained while it waited for it. The next `verify`, from the same
session or a restarted one, attaches to the same run; a runner that died without a result is
started again. The quick checks run once per attempt commit and are saved beside it, because
once `done_when` starts, its build products would fail `worktree-clean` on a second `verify`.
This exists because gc 1.5.1 drains a pool session that holds a claimed step while idle at its
prompt for 90 seconds (its execution backstop), and that drain killed a reviewer waiting on a
backgrounded `verify`: fnr-lka81.1's review restarted nine times in 45 minutes and never finished.

Executors face the same drain: a build they start in the background while they wait at the
prompt is killed with them, and the restarted session used to run `attempt-start` again, which
reset the worktree and threw the work away (fnr-lka81.2). So `run '<command>'` runs a build or
test in the same scoped runner, keyed by the command, and reports its exit status and output tail
once; `attempt-start` marks the step `lite.attempt_started` and, on a step already started, keeps
the worktree and tells the restarted session to continue from it.

Removed tests are not a check. A fix that deletes code also deletes that code's tests, so
`verify` lists deleted test files and test declarations removed on net, and the reviewer accepts
a removal only when the card asks for it or the diff deletes or replaces the code the test
exercised. Until 2026-11-10 a removal failed a `tests-intact` check, which no card could
override, so a bead that removed `MainScreenModel.artworkChanged` and its test could not pass
at any tier (FreeNetRadio fnr-5pfxs).

Files outside the card's `files` are not a check either. A change can need a file the cutter could
not foresee (a caller of a renamed method, a fixture, a regenerated baseline), so `verify` lists the
touched paths no entry covers, the executor says in its report why it needed each, and the reviewer
accepts one only when the change needs it and the card's Out of scope does not rule it out. Until
2026-11-12 any such file failed a `diff-scope` check.

A recursive grep in `done_when` must skip binary files (`-I`, `--binary-files=without-match` or
an `--include=` glob), or `cut-card-finish` refuses the card. FreeNetRadio keeps old APKs under
`app/store/`, and fnr-lka81.3's check that the removed strings were gone matched them, so no
attempt could pass. The rule applies when a card is cut, not when a sealed card is read, so a
card sealed earlier keeps working.

Card validity is checked when the card is cut: `cut-card-finish` refuses an invalid card and the
step stays open until the cutter fixes it. After the checks, `verify` resets the worktree to the
attempt commit, because `done_when` commands leave build products behind (a Python test run
leaves `__pycache__/`) that `land` would refuse as a dirty worktree. Ignored files survive.

The checks are not `[steps.check]` scripts, as first planned. A check script runs only after the
agent has closed its bead, in the controller's environment with a fixed `PATH` and none of the
project's toolchain, so `done_when` commands such as `nix develop --command ./gradlew test` could
not run there. (A pack formula's `path = "../assets/scripts/checks/<name>.sh"` does compile to the
pack's absolute path and is trusted by the dispatcher, should a later check suit that model.)

### Scripts agents run

Steps that need a script but are not checks (land, commit-docs, pasting the kind checklist into
a card, recording an escalation) call pack commands instead of inlining shell in step text. A
directory `commands/<name>/run.sh` becomes `gc <binding> <name>`, and gc runs it with
`GC_PACK_DIR` set to the pack, so it reaches anything under `assets/`. The gascity pack's own
claim step works this way (`gc gc claim`). Verified in the scratch city: `gc tp hello one two`
ran the pack's script with `GC_PACK_DIR` and the arguments, and the script called a sibling in
`assets/scripts/`.

Two conditions, both documented in the README:

- Lite is imported at city scope. A rig-only import does not expose its commands, from the city
  directory or from the rig.
- The binding is named `superpowers-lite`. Step text names the command as
  `gc superpowers-lite <name>`, as gascity's prompts assume the binding `gc`.

This also retires v1's inlined land block, and the 4096-byte step text limit stops constraining
it. Phase 1 commands: `claim`, `prepare-worktree`, `cut-card-start`, `cut-card-finish`,
`attempt-start`, `attempt-finish`, `run`, `verify`, `verdict`, `approval`, `approve`, `land` and
`close-anchor`. `claim` wraps `gc hook --claim --drain-ack --json` and remembers the claimed step
in a file keyed by session, so later commands need no bead id. Every `bd` call passes
`--rig $GC_RIG`, because a worktree outside the rig would make gc pick the wrong store.

`prepare-worktree` always starts an item on a fresh worktree at the target's current tip. A
worktree an earlier, failed item of the same bead left behind is deleted first, since land refuses
an item whose target moved after it started. Uncommitted changes in it stop the item instead;
a HEAD no branch contains is kept as `refs/lite/earlier/<bead>/<time>`.

## Ladder budgets, verdicts and reviewers

Status: proposed and built 2026-11-14: logging, the budget, the three verdicts and the per-tier
reviewers. The ladder below replaces the fixed one described in "Per-item
loop".

Three things about the current ladder are fixed that should not be:

- **The reviewer cannot choose how to retry.** A rejection at T1 round 1 continues from the
  rejected attempt; any other rejection resets the worktree and moves up a tier. The ladder's
  position decides, not the reviewer, who has read the diff and knows whether it is close or
  went the wrong way.
- **The budget is a constant.** `ladder.py` allows one T1 retry (`RETRIES = {Tier.T1: 1}`) and
  nothing else. Haiku costs about 1/20 of Sonnet and 1/40 of Opus, and a city on free or
  near-free T1 models can afford many more cheap attempts before paying for T2.
- **The reviewer runs on `lite-t1`, the executor's slot.** It is the only gate between a cheap
  executor and the target branch. The one trial (see "Open questions") had Haiku reject 6 of 6
  bad diffs, but those diffs were far from their card; a subtle bug in a diff that follows the
  card is untested.

### Attempts and rounds

- An **attempt** starts from the card's base commit with a reset worktree.
- A **round** is one executor session within an attempt. Round 1 starts the attempt; each later
  round continues from the previous round's commit and fixes what its findings name.

Each tier has a budget of `attempts` × `rounds`. Attempt keys name both, leaving out a part
equal to 1: `t1`, `t1.r2`, `t1.a2`, `t1.a2.r3`. Steps carry the attempt in `lite.attempt_number`
next to `lite.tier` and `lite.round`. The old `t1.2` key is not read: its artifacts sit under
`attempts/t1.2/`, so parsing it alone would not let an item started before the change finish.
Drain every `superpowers-lite-work` convoy before bumping the pin, as the reviewer split needs
anyway.

### Three verdicts

The reviewer records one of:

    gc superpowers-lite verdict approve
    gc superpowers-lite verdict correct --reason "<each problem, with file and line>"
    gc superpowers-lite verdict restart --reason "<why the attempt cannot be fixed>"

`reject` goes away. What follows a verdict:

| Verdict | Condition | Next |
|---|---|---|
| approve | cards left | T1 attempt 1 on the next card |
| approve | last card | land |
| correct | rounds left in this attempt | next round |
| correct | last round of the attempt | as restart |
| restart | attempts left at this tier | next attempt, round 1 |
| restart | last attempt at this tier | T2; T3 after the human gate; blocked after T3 |

The reviewer's prompt gives restart concrete grounds: the approach contradicts the card, fixing
it would discard most of the diff, the diff spreads into files the change does not need, or the
findings repeat what an earlier round of the same attempt already named. A fresh attempt or
tier receives the previous attempt's final diff and the findings of every round as context, not
as a starting point (D4).

Verdicts the reviewer does not write:

- A failed check counts as correct, so the next round sees the check output. The same check
  failing in two consecutive rounds of one attempt counts as restart. Verify records the failed
  checks as `<records>.failed_checks` to compare them.
- An executor that reported a blocker in the work (`--blocker work`) skips the tier's remaining
  rounds and attempts and escalates, as today: the same model would stop in the same place. It is
  recorded as a restart, since the next tier starts from the card's base.
- A blocker in the card (`--blocker card`, or lite's base check, below) blocks the item at once,
  whatever the tier and budget, and skips the T3 gate: every tier gets the same card and stops in
  the same place. The anchor records `lite.blocked_on = card` (`tiers` for an item that ran out of
  tiers) and the reason whole in `lite.blocked_reason` (the executor's own words for a blocker,
  else the last verdict's reason), and the mail says no stronger tier was tried. A report written
  before blockers had a kind counts as a work blocker. Proposed: the item waits for a repaired
  card instead of failing (see "Card repair and resume").

A tier runs up to `attempts × rounds` executor sessions and at most as many reviews. Only
attempts that pass every check reach a reviewer.

### Configuring the budget

Six settings, with pack defaults that reproduce today's ladder:

| Setting | Formula var | City env | Pack default |
|---|---|---|---|
| T1 attempts | `lite_t1_attempts` | `LITE_T1_ATTEMPTS` | 1 |
| T1 rounds | `lite_t1_rounds` | `LITE_T1_ROUNDS` | 2 |
| T2 attempts | `lite_t2_attempts` | `LITE_T2_ATTEMPTS` | 1 |
| T2 rounds | `lite_t2_rounds` | `LITE_T2_ROUNDS` | 1 |
| T3 attempts | `lite_t3_attempts` | `LITE_T3_ATTEMPTS` | 1 |
| T3 rounds | `lite_t3_rounds` | `LITE_T3_ROUNDS` | 1 |

Sources, highest precedence first:

1. `--var lite_t1_rounds=3` on `gc sling`, for one convoy.
2. The rig's `formula_vars` in `city.toml`, under its `[[rigs]]` entry or a rig patch.
3. The city's `[workspace] env`, for example `env = { LITE_T1_ROUNDS = "3" }`.
4. The pack default.

gc 1.5.1 offers nothing simpler. From its source (`4f698fe`, the same tree as "References"):

- `city.toml` rejects unknown keys (`internal/config/undecoded.go`, `classifyUndecoded`), so lite
  cannot add a `[lite]` table.
- `formula_vars` exist only per rig (`Rig.FormulaVars`, `RigPatch.FormulaVars`). `gc sling` merges
  the target rig's into the workflow vars and lets `--var` win (`internal/sling/sling.go`,
  `mergeRigFormulaVars`). There is no city-level equivalent.
- A drain copies the parent workflow's vars to every item root and stamps them there as
  `gc.graphv2_vars.v1` (`internal/dispatch/drain.go`, `ensureDrainItemRoot`), so each item sees
  the convoy's vars.
- `[workspace] env` reaches every managed session and loses to provider, agent and patch env.
  Pack commands run in the calling agent's environment, which is how `LITE_VERIFY_WAIT_SECONDS`
  already reaches `verify`.

Rejected: rig-level env needs a patch on every agent that reads it, and a lite-owned file
(`<city>/lite.toml`) would be a second config format outside gc's.

Confirmed on 2026-11-14 in a throwaway city (gc 1.5.1, `GC_HOME` plus `GC_ISOLATED=1`, its own
supervisor) with a probe pack: an entry formula draining a one-step item formula, a rig-scoped
agent whose provider only sleeps, and a pack command that prints its environment.

- With the rig's `formula_vars = { lite_t1_rounds = "3", lite_t2_attempts = "2" }`, a plain
  `gc sling` stamped both on the workflow root and on the drain's item root, in
  `gc.graphv2_vars.v1` and as `gc.var.*`. `--var lite_t1_rounds=5` on a second sling won over
  the rig's 3 at both levels.
- `lite_t2_attempts` reached the item root although neither formula declares it, so declaring
  the vars only documents them.
- `[workspace] env = { LITE_T1_ROUNDS = "4", ... }` was in the agent session's process
  environment. The pack command, run with that environment, printed it along with
  `GC_PACK_DIR`, `GC_RIG` and `GC_PROVIDER`; `GC_MODEL` was unset.

`superpowers-lite-work` declares the six vars with empty defaults, so `gc formula show` lists
them (it showed `(rig default="3")` in the probe); empty means unset. The `lite_` prefix keeps them apart from other formulas' vars, since a
rig's `formula_vars` reach every formula slung in that rig.

The budget is resolved once per item (built 2026-11-14, `litetools/budget.py`).
`prepare-worktree` reads the item root's `gc.var.lite_*` and its own environment, validates every
value and records it on the anchor with its source: `lite.budget.t1.rounds = 3`,
`lite.budget.t1.rounds.source = var`. The source is `var`, `env` or `pack`: gc stamps a sling
`--var` and a rig's `formula_vars` on the root the same way, so lite cannot tell them apart.
`verify` reads only the anchor,
so a config edit during a run does not change the ladder of an item already running, and every
item shows the budget it ran with. A value that is not a whole number from 1 to 10 fails
`prepare-worktree` with the setting and its source named; there is no silent fallback to the
default. The cap catches typos such as `30` for `3`.

### A reviewer per tier

`card-reviewer` splits into `card-reviewer-t1`, `card-reviewer-t2` and `card-reviewer-t3`, on
three new slots:

```toml
[providers.lite-card-review-t1]
base = "provider:lite-t2"
[providers.lite-card-review-t2]
base = "provider:lite-t2"
[providers.lite-card-review-t3]
base = "provider:lite-t3"
```

The verify template routes by tier, `gc.run_target = "superpowers-lite.card-reviewer-{action}"`,
as attempts already do, and the item formula's `verify-t1` routes to `card-reviewer-t1`. A city
that wants Haiku reviewing Haiku points `lite-card-review-t1` back at `lite-t1`; a single rig
patches the agent, as in "Behaviour verified on gc 1.5.1".

A Sonnet review costs much less than a Sonnet attempt. The session reads the card, the diff, the
report and the check summary; it does not explore the repository or run builds.

Items in flight route their verify steps to `card-reviewer`, which the new version no longer
has. Drain every `superpowers-lite-work` convoy before bumping the pin. A city that patches
`superpowers-lite.card-reviewer` (gcexp sets the Android SDK environment for it in four rigs)
must patch the three new agents instead in the same change, since gc refuses to load a patch
that names no agent.

### T3 gate and blocked items

The human gate opens once, when a card first reaches T3, and not again for later T3 attempts or
rounds. The bond carries it as a fourth var, `gate` (`yes` or `no`), and the approval step's
condition is `{{gate}} == yes`: conditioning on `{{action}} == t3` would open it for every T3
session. A blocked item mails `human` with the last finding and where every attempt's files are,
as the "Per-item loop" diagram already said; before this only the T3 gate mailed. Checked with
`gc formula show` on gc 1.5.1: `gate=yes` compiles the gate and approval, `gate=no` leaves them
out, and the item's verify fanout passes all four vars. Card gates changed the bond's shape on
2026-12-12; see "Fragments" under "Card repair and resume".

### Base check of done_when

Built 2026-11-15, after five days of one city's history (38 items, 40 cards, 62 attempts): every one
of the 6 cards that blocked did so because the card could not be met as written, never because
the code was too hard for the tier. Four named a test or build that already failed on the base
(a broken `generateOpenApiDocs` on develop, specs failing before any change), one ran `ng test`
without the project it needed, one forbade the main class its own `build` command required. Each
then climbed every tier, and two parked at the T3 gate, since the blocker escalated.

So `done_when` runs once at each card's base, before any attempt, and must make sense there:

- The card gains an optional `## Baseline` section: one line per command expected to fail before
  the card's work exists, `` - `<command>`: <why> ``, with the command exactly as in `done_when`
  (a new spec it runs, a file it greps for). Commands are matched whole, longest first, so a
  command holding a backtick stays expressible.
- `cut-card-finish` runs the first card's commands at HEAD, the card's base, in the detached
  runner (`<card>/base/`), then resets the worktree. A command that fails without a Baseline
  line, or one listed that passes, refuses the cards with the output tail, so the cutter fixes
  the command, leaves out a test that already fails, or reports the bead blocked.
- A later card's base is the commit the cards before it leave, which exists only once they pass.
  Its first T1 `attempt-start` runs the same check after the reset, before the executor gets the
  card; on a failure lite closes the attempt itself with a `card` blocker, and verify blocks the
  item without spending an executor session.
  Only cards cut knowing the Baseline get it (`lite.base_checked`, set by `cut-card-finish`):
  an item cut before had no way to explain a command meant to fail at its base, and the first
  pin blocked a sound fifth card this way.
- A run that outlasts `LITE_VERIFY_WAIT_SECONDS` leaves the step open and says so; calling the
  command again attaches to the run, as `verify` does.

The cost is one `done_when` run per card (22 to 71 s in that city, minutes for a full Gradle build);
one blocked card cost two to four executor sessions and reviews before.

### Card repair and resume

Status: proposed 2026-11-28, not built.

A card blocker stops the ladder, but nothing lets the item go on once a human has repaired the
card. The item fails, so:

- Every later item that it blocks fails too, at `prepare-worktree` ("blocked by work that did
  not land"), and each has to be dispatched again.
- Dispatching the bead again cuts it again (an Opus cutter session, 27k to 42k output tokens in
  the calibration runs) and redoes every card, including the ones that already passed. The new
  cut may not even reproduce the repair.
- The only other way out is the T3 gate: repair the card by hand and approve T3, which pays the
  strongest tier for work T1 can do.

Evidence, FreeNetRadio stage 5 build A (2026-11-27/28, 15 items, gcexp pinned at `b09f85f`, before
blockers had a kind): 13 items passed at T1. In the other two, `fnr-gh0fl` and `fnr-cq0dz`, T1 and
T2 each finished correct work and stopped on `done_when`. One check ran a `--tests` filter and
the coverage gate in one Gradle call, which replaced the coverage data and failed the gate for
every class but one. The other compared a path with the build's base commit, and an earlier item
had changed that path with the owner's later agreement. Both executors named the fix. The owner
edited each card by hand and approved T3, so Opus redid work T1 and T2 had already done. With
`--blocker card` the two would have stopped at T1, but `fnr-gh0fl` would have failed the eight
items after it.

#### Design

A card blocker parks the item at a **card gate** instead of failing it. The gate works like the
T3 gate: the bond's `gate` var becomes `no`, `t3` or `card` (today `yes` means `t3`; old values
keep that meaning), and `gate=card` compiles a human gate and an approval step in front of the
next attempt, which is T1 attempt 1 of the same card. The item keeps its worktree, its passed
cards' commits and its place in the drain, so the items after it wait instead of failing.

**Fragments** (built 2026-12-12, step 1). gc fixes a fragment's steps when it bonds it, so a
fragment holding a card gate and the attempt behind it could not let `resume --escalate` change
that attempt's tier. A gate therefore gets a fragment of its own: the gate and its approval step,
whose `on_complete` bonds the attempt once the gate closes. Each `next` entry carries `action`
(`attempt`, `gate` or `land`, the fragment to bond), `tier`, `attempt`, `round` and `gate`, and
the templates select on `{{action}}` alone, since a condition takes one comparison. The approval
step carries the gate's kind and the attempt it guards (`lite.gate`, `lite.tier`,
`lite.attempt_number`, `lite.round`); `approval` writes `gc.output_json` for that attempt, or,
after a card gate, for the attempt the human chose. A T3 gate now costs one more bond than
before, the approval's. `gate=yes` still parses as `t3`, but in-flight items keep their old
fragments, so drain every lite-work convoy before pinning this version.

The human repairs the card file (`<artifact dir>/cards/<n>/card.md`) and runs:

    gc superpowers-lite resume --rig <rig> <bead> --reason "<what was wrong with the card>"

`resume`, a human command like `approve`, checks before it closes the gate:

1. The item waits at a card gate, or at the T3 gate. A T3 gate covers items blocked before
   blockers had a kind and work blockers a human judges to be card defects, as both items above
   were. Any other state is refused.
2. The card parses as a sealed card (`card.parse(..., require_checklist=True)`) and keeps its
   `id`. `kind`, `files`, `done_when` and the text may change.
3. The card differs from the revision that blocked. An unchanged card is refused: without a
   repair every tier stops in the same place again. For a card that was sound and an executor
   that misjudged it, `resume --escalate` keeps the card and moves to the next tier.

It then records the repair on the anchor and closes the gate. Nothing runs `done_when` inside
`resume`: the next attempt-start runs the base check (see "Base check of done_when") for every
resumed card, the first card included, so a repair that still fails at the base blocks again
without an executor session and opens a new card gate.

**Revisions.** A sealed card is revision 1. The blocked text is kept as
`cards/<n>/card.v<k>.md` when the gate opens (the human edits `card.md` in place, so by the time
`resume` runs the blocked text exists only in that copy), and each `resume` without `--escalate`
compares against it and bumps `lite.card.<n>.revision` (single-card items:
`lite.revision`). Attempt keys gain a revision part, left out while it is 1, as the other parts
are: `v2.t1`, `v2.t1.r2`. Artifacts go to `attempts/v2.t1/`, so earlier attempts stay where
calibration reads them. Each revision gets the full budget again from T1.

**What the next attempt sees.** As with any fresh attempt (D4), the executor and the reviewer
get the previous revision's last diff and report as context, plus the card's diff from the
blocked revision, marked as the repair. Both items above ended with a correct diff that only a
check rejected, so T1 starts with most of the work in view.

**Recorded** on the anchor, under `<prefix>revision.<k>.`: `reason` (from `--reason`, required),
`blocked_reason` (copied from `lite.blocked_reason`, which is then cleared), `blocked_at` (the
attempt key that blocked), `resumed_at`, and `resumed_by` (`$USER`, or the session for an agent).
`lite.passed_tier` and the landing record stay as they are, so a run report shows "passed at T1
on revision 2", not "passed at T1".

**The mail** for a card blocker names the card file, the executor's reason and both ways on:
`resume` after a repair, or `abandon --rig <rig> <bead>`, which closes the gate as failed and
fails the item as today.

**Abandon** (built 2026-12-12, step 2) works at either gate and records `lite.result = abandoned`,
the reason and the gate's kind. In a `superpowers-lite-build` it first cancels the build, as the
owner decided (Phase 2, open question 5). gc has no workflow cancel, and `gc convoy delete --force`
also rewrites the outcomes of closed beads, so `abandon` closes the build's open beads itself, as
skipped: every one but the implement drain, `workflow-finalize` and the spec sidecars finalize
closes. They all wait, directly or not, for the drain, and `abandon` closes a bead only once no
other open bead waits on it, so none becomes ready on the way. The drain then fails with the item,
and `workflow-finalize` closes the root as failed. The build is found through the item root's
`gc.drain_control_id` and the control's workflow root, whose `gc.formula_name` must be
`superpowers-lite-build`. A stage already claimed, or stages that wait on each other in a cycle,
refuse the whole command before anything changes; the gate closes last, so a refused or
interrupted `abandon` can be run again.

#### Rejected

- **Dispatch the bead again.** The cut, the passed cards and the drain position are all lost.
- **Let the cutter repair the card.** It is possible later: a cutter session gets the card, the
  findings and the reports, and the human approves its diff instead of writing one. Both
  examples above took a one-line change that the executors had already written out, so a session
  would cost more than it saves. Reconsider when card repairs are common enough to count.
- **Resume straight at the tier that blocked.** A card defect says nothing about the model. T1
  did both items' work correctly.

**As built** (steps 1 to 5, 2026-12-12): every session on revision k > 1, executor or reviewer,
gets the repair reason and `cards/<n>/card.v<k>.diff`, rewritten from the kept text at each
session so it matches the card as it stands; the first attempt also gets the blocked attempt's
report beside its findings and diff, offered for reuse. `resume` hands its choice to the approval step through
`lite.resume_tier`, which the approval reads and removes; without it, an approval after a card
gate refuses, and after a T3 gate it bonds the guarded T3 attempt as `approve` does. `--escalate`
records under `<prefix>escalation.<attempt key>.` and keeps the revision. A `resume` cut short
after recording only closes the gate when run again.

#### Building it

1. `gate` with three values; old `yes` still read as `t3`. Ladder tests for each.
2. A card blocker decides `gate=card` instead of blocked; mail text; `abandon`.
3. Revisions: archive, keys with `v<k>`, artifact paths, anchor records; the base check at every
   resumed attempt-start.
4. `resume` with its three checks and `--escalate`, including the T3-gate case.
5. Context for the resumed attempt: the previous revision's diff and report, and the card diff.

Each step tested and committed on its own. Step 1 changes the bond vars, so drain every
`superpowers-lite-work` convoy before bumping the pin to it.

#### Open questions

- Should a card gate time out and fail the item, so a forgotten gate does not hold a drain for
  days? The T3 gate has no timeout either.
- Card blockers skip the reviewer. An executor that calls a work problem a card defect reaches a
  human sooner than before, which is cheap, but calibration should count card blockers per tier
  to catch a model that uses them to avoid work.

### Logging

Built 2026-11-14. The anchor already recorded each attempt's verdict and reason
(`lite.attempt.<key>`: `approved`, or `rejected: ` and the failed checks or review findings), the
last rejected attempt, `card_overlap` and `files_touched` per attempt, the tier each card passed
at, the kind and the card count. Profiling budgets needs more, recorded under
`<prefix>attempt.<key>.` by the commands that already run at each point:

| Key | Recorded by | Value |
|---|---|---|
| `executor_sessions`, `reviewer_sessions` | `attempt-start`, `verify` | every session that worked the role, comma-separated in order, so a restarted session shows as a second entry |
| `executor_provider`, `reviewer_provider` | `attempt-start`, `verify` | `GC_PROVIDER`, the slot; absent when gc sets none |
| `started_at`, `finished_at` | first `attempt-start`, `attempt-finish` | UTC timestamps |
| `review_started_at` | first `verify` | UTC timestamp |
| `done_when_seconds` | `verify` | the runner's wall time, from its last start to its result |
| `verified_at` | `verify` on failed checks, `verdict` | UTC timestamp |

The session is the one claims are stored under (`GC_SESSION_ID`, else `GC_SESSION_NAME`, else
`GC_AGENT`). A `done_when` run whose times cannot be read loses only `done_when_seconds`, with a
warning in the log; the ladder does not depend on it.

Token counts stay with calibration (see "Calibration and metrics"), which finds each session's
transcript by the recorded session.

### Building it

In this order, each step tested and committed on its own:

1. Logging. It changes no behaviour and starts collecting data at once.
2. Budget resolution and recording in `prepare-worktree`, with the pack defaults.
3. Attempt keys, the three verdicts and `decide()` reading the recorded budget; the blocked mail.
4. The per-tier reviewer agents and slots.

Both config paths were confirmed in a throwaway city (see "Configuring the budget"). The probe
used its own formulas, not `superpowers-lite-work`, whose drain has the same shape.

### Open items

- **Model ids.** The tmux runtime sets `GC_PROVIDER` but not `GC_MODEL`
  (`internal/runtime/tmux/adapter.go`), so the log names the slot, not the model. Resolving the
  slot through the city config afterwards is wrong once the config changes; recording the model
  at run time needs a way to ask gc for a provider's resolved model.
- **The cap of 10.** It may be too low for a city on free models.
- **lite-build** still runs v1's per-task review and gets none of this until phase 2a.

## Phase 2: lite-build on the tiered loop

Status: designed 2026-12-12 against lite `a24c7b3`, superpowers and gascity at `390cac1a`,
gc 1.5.1. 2a built on 2026-12-12 (not yet run on a real build); 2b not built; 2c's whole-branch
review built on 2026-12-17 (see "2c: the remaining agents"), the rest of 2c not built.

Today `superpowers-lite-build` brainstorms, plans and decomposes as superpowers does, then drains
the task beads through `superpowers-lite-development`: `superpowers.implementer` on the city's
default provider plus one `superpowers.code-quality-reviewer`. Only `superpowers-lite-work`
reaches the card cutter, the executors and the card reviewers. Phase 2 sends lite-build's tasks
through the same per-item loop, so the pack keeps one implementation loop instead of two.

### Evidence: the hybrid route

FreeNetRadio stage 5 ran as four lite-build workflows (`fnr-qrmws`, `fnr-wihtn`, `fnr-orzen`,
`fnr-v757q`, 2026-11-27 to 11-30) on a hand-made version of 2a below. A human-only bead blocked
each `implement` step. Once decompose had filed the plan's tasks as chained beads in a convoy
that already carried the target branch, `gc sling <rig>/gc.run-operator <convoy> --on
superpowers-lite-work` drained them. When the hold was released, the implement drain found every
member closed and passed, and summarize-implementation, review, finalize and commit-docs ran on
the landed branch. Builds B and D landed every task at T1 (7 and 4 tasks). Build A landed 13 of
15 at T1 and the other two at T3 on hand-repaired cards, and card defects in B and C were also
repaired by hand (see "Card repair and resume").

Two costs showed up:

- **Code paid for twice.** Build D's approved plan has 1,719 lines, 1,166 of them inside code
  blocks, written on Opus because `writing-plans` demands complete code in every step. Each task
  bead points the cutter at its plan section ("where this bead says less or differs, the section
  wins"), and the cutter, also on Opus, then has to leave that code out of the card.
- **No per-item summaries.** Lite items record no `gc.implementation.summary_path`, the key
  `summarize-implementation` reads, so build D's summary cites the task beads and the landed
  commit instead. It passed validation, but only because the agent worked around the gap.

### Scope

| Step | Change | Done when |
|---|---|---|
| 2a | `implement` drains `superpowers-lite-work-item`; the v1 development formulas go | a lite-build run lands every task through the ladder with no hand steps |
| 2b | plans without code, from lite's own plan author and plan reviewer | a code-free plan passes plan-review, and its items' T1 rate and token use are measured against build D |
| 2c | lite agents for the remaining stages (brainstorming, decompose, branch review, operator steps) | a lite-build run completes with only `lite-*` agents |

Each step is usable on its own. 2a gives lite-build the tiered loop, 2b removes the double cost,
and 2c is phase 2's original goal, which nothing waits on.

### 2a: the tiered implement step

- **Override `implement`** by step id: `gc.run_target = superpowers-lite.operator`, as in
  lite-work's drain step; drain `context = "separate"`, `formula = "superpowers-lite-work-item"`,
  `member_access = "exclusive"`; and a lite step text. The inherited text tells the agent to use
  the Superpowers implementation skill, which no longer applies.
- **Separate drains only.** Each tier is its own agent on its own slot, so the loop cannot run in
  one shared session. lite-build declares its own `[metadata.gc.methodology]` with only
  `separate` in `allowed_drain_policies`. gc itself never reads that list; build-base's `prepare`
  step tells its operator to read it through `gc formula show` and to block a build that asks for
  another policy (`gc.failure_class=methodology_incompatible`) before any stage runs (open
  question 1). lite drops its `implement-same-session` override, so the inherited superpowers
  step stays in the graph, compiled out by its condition.
- **Target and order.** Decompose's convoy carries the build's target, and `prepare-worktree`
  takes the bead's `target`, else the convoy's, so nothing changes. Decompose writes the
  dependency edges; an item whose blocker has not landed fails at `prepare-worktree`, and later
  items are marked `lite.result=skipped`, as in lite-work.
- **Ladder budget.** lite-build declares the six `lite_t*_attempts` and `lite_t*_rounds` vars as
  lite-work does. `budget.resolve` reads them from the item root as `gc.var.*`, and a drain copies
  its workflow root's runtime vars onto every item root, so a `--var` on the build reaches each
  item (open question 2).
- **Per-item summary.** `close-anchor` writes `summary.md` in the item's artifact directory:
  each card's goal and the tier it passed at, the landed commit, the `done_when` commands with
  their results, and the files touched. It records the path as `gc.implementation.summary_path`
  on the work bead. A script writes it, not a model, and lite-work items get it too.
- **Failure.** Today a blocked item fails, and later chained items fail at `prepare-worktree`.
  The drain cannot be resumed in place (open question 3), and the build's later stages still
  run, because `needs` waits for a step to close, not to pass: summarize-implementation, review
  and finalize would work on a partial branch, and the root closes failed at finalize. So "Card
  repair and resume" is built before 2a. With it, a blocked item parks at a card gate with its
  item root open, the drain simply waits, and `implement` fails only when a human runs `abandon`.
  `abandon` then cancels the rest of the build (open question 5).
- **Removed.** `superpowers-lite-development`, `-development-item`, `-implementation` and
  `superpowers-lite-task-review`, their step files under `assets/workflows/`, and their README
  rows. `superpowers-lite-implementation` drains an approved convoy without planning, which
  lite-work already does. Cities can drop their rig patches on `superpowers.implementer` and
  `superpowers.code-quality-reviewer`.
- **Repin.** The drain formula changes under running workflows, so drain every lite-build and
  lite-work convoy before a city pins 2a.

**As built.** `implement`'s step text says the controller drains the convoy and leaves an agent
nothing to do there. The per-item summary also records each card's revision and its approved
attempt, which verify now stores as `<prefix>approved_attempt`; its done_when results are read
from that attempt's checks run. A summary that cannot be written is recorded as
`lite.summary_error` and does not stop the bead closing, because the change has already landed.

### 2b: plans without code

Decision, which settles "Phase 2 and code in plans": plans hold no code, and cards are still cut
per item from the live worktree.

Cards cannot be cut at decompose time. `cut-card-finish` requires every line of a Context code
block to exist in the clean worktree, and a later task's context is often code an earlier task
writes. Cutting every card up front would bring code back into cards, or leave out Context. So
decompose keeps filing scope beads, and the pipeline table's "one card per task" at decompose is
dropped.

- **Plan step.** lite overrides `plan` with its own agent, `superpowers-lite.plan-author` on
  `lite-plan`, and its own step text, without the `writing-plans` skill. That skill requires
  "Complete code in every step" and code blocks for every code step
  (`superpowers/skills/writing-plans/SKILL.md:113,118`), and a step text telling an agent to
  disobey a skill it has loaded leaves it with two contradicting instructions.
- **Task shape.** Each `### Task N` has a card's sections without Context and checklist: goal,
  files (paths or patterns), interfaces (signatures without bodies, at most 40 lines), steps
  naming each test and the behaviour it pins down, `done_when` commands, dependencies on earlier
  tasks, and out of scope. The cutter then adds context from the worktree, splits a task that
  needs more than one card (at most 10), and checks the task against the code as it stands. The
  artifact stays `gc.build.plan.v1`, and "Card size" applies to tasks.
- **Plan review.** superpowers' `plan-review` expands `superpowers-plan-review`, whose loop has
  two agent lanes: a document review on `superpowers.plan-reviewer` and a fix pass on
  `superpowers.writing-plans`. The fix pass loads the skill that demands code, so it would put
  code back into the first plan a review sends back. lite ships its own expansion,
  `superpowers-lite-plan-review`: a copy of the five template steps in which the review lane runs
  on lite's `plan-reviewer` and the fix lane on `plan-author`, both on `lite-plan`. The three
  operator steps (setup, loop, finalize) keep superpowers' texts through `description_file`
  paths, as lite's other overrides do; only the two lanes get lite texts. The review text adds the
  pipeline table's question: can a cheap model finish each task from its card once context is
  added, and does any task carry code? lite-build overrides `plan-review` to expand the copy
  (open question 4).
- **Decompose** stays on `gc.task-decomposer`, unchanged.

Measure on the first build after 2b, against FreeNetRadio stage 5: plan output tokens, cutter
output tokens per item, and the T1 pass rate. The plan should shrink by most of its code share.
The cutter may grow, since it can no longer read finished code, and the T1 rate shows whether the
cards lost precision. If the cutter grows by more than the plan saved, the plan should carry more
design prose, still without code.

### 2c: the remaining agents

The original phase 2 list: `spec-author`, `branch-reviewer` and `cross-reviewer` from the Agents
table, plus lite agents for the steps still on `gc.task-decomposer` and `gc.run-operator`
(decompose, summarize-implementation, commit-docs). Tiered implementation needs none of them.
Schedule the rest after 2b's measurements.

**Whole-branch review, built 2026-12-17.** paintbrush builds 2 to 4 ran 2a and showed the review
loop's fix lane on `superpowers.implementer`: superpowers-code-review routes it to the
`implementation_target` var, which lite-build inherited with superpowers' default. The fixer
also left its worktree on the build branch, so `commit-docs` failed with `branch_checked_out`
(build 3). lite-build now overrides `review` to expand `superpowers-lite-code-review`, a copy of
superpowers-code-review's five template steps with the same ids, checks and conditions:

- the code review runs on `branch-reviewer` (`lite-review`), the gap analysis on `cross-reviewer`
  (`lite-review-cross`) and the fixes on `branch-fixer` (`lite-review-fix`, a new slot on
  `lite-t3`); the expansion takes no `implementation_target`;
- the three lanes get lite texts, each under the step text limit and naming no skill, with
  superpowers' artifact and verdict contract; setup, loop and finalize keep superpowers' texts;
- the fixer works in a worktree of its own and removes it before closing, and refuses a branch
  checked out elsewhere instead of forcing it;
- the three agents use `gc-role-worker`, an exception to rule 1 under "Agents": their lanes close
  their own beads with the `code_review.*` keys that gascity's `implementation-review-approved.sh`
  reads, and no pack command writes those.

### Rejected

- **Keep lite-build on v1 and document the hybrid route.** Each build needs four hand steps (hold
  bead, `blocks` edge, sling, release), and each is a chance to stall the build. It worked four
  times, each with a human watching.
- **Cut every card at decompose.** See 2b.
- **Keep superpowers' plan step and tell it to drop the code.** It contradicts the loaded skill.
- **Run the tiered loop in a shared session.** Its tiers are separate agents on separate slots.

### Open questions

Questions 1 to 4 were answered on 2026-12-12 from gc 1.5.1's source (`internal/dispatch/drain.go`,
`docs/reference/specs/formula-spec-v2.md`) and the gascity and superpowers packs at `390cac1a`,
then checked by compiling a patched lite-build with `gc formula show` in a throwaway city
(`GC_HOME` plus `GC_ISOLATED=1`). No controller ran.

| # | Question | Answer |
|---|---|---|
| 1 | Does gc refuse `drain_policy=same-session` when the build's methodology lists only `separate`? | gc does not: no gc code reads `allowed_drain_policies`, and the policy only selects a step through its compile-time `condition`. build-base's `prepare` step (`gascity/assets/workflows/build-base/prepare.md`) has its operator read `metadata.gc.methodology` from `gc formula show` and block the build as `methodology_incompatible`. With lite's override, `gc formula show superpowers-lite-build --json` returned `allowed_drain_policies: ["separate"]`. A model enforces it, not gc. |
| 2 | Does a `--var` on the lite-build sling reach drained item roots as `gc.var.*`? | Yes. `expandDrain` reads the runtime vars of the drain's workflow root, here the build root, and `ensureDrainItemRoot` copies all of them except `convoy_id`, `issue` and `bead_id` onto each item root. It is the code path lite-work uses, which the 2026-11-14 probe confirmed. |
| 3 | Can a failed implement drain be resumed in place? | No. A closed drain (`gc.drain_state` succeeded or failed) is never processed again, and a reopened one reloads its persisted manifest with the same closed, failed item roots. Separately, a failed `implement` does not stop the stages after it: a graph v2 `needs` waits for a close, and only `abort_scope` scope members skip their siblings. Hence "Card repair and resume" before 2a. |
| 4 | Can a step override change the run target inside an expanded formula (`plan-review`), or must lite ship its own expansion? | lite must ship its own; owner accepted on 2026-12-12. Overriding `plan-review` by id replaces the step that holds `expand`, so its run target is discarded with it; `expand_vars` fills only `{{var}}` placeholders, and the lanes' targets in `superpowers-plan-review` are literals; and `advice` is dropped when a formula resolves through `extends`, the child's own included (formula spec v2, section 1.7). Rejected: shadowing `superpowers-plan-review` under its own name, which changes plan review for every stock superpowers-build in a city that imports lite, and city patches on the two superpowers agents, which act everywhere, cannot unload a skill and are not the pack's to make. Compile-check the copy when building 2b. |
| 5 | What should `abandon` do when the item belongs to a lite-build? | Decided by the owner on 2026-12-12: `abandon` cancels the build. After failing the item it closes the build's open stages as skipped, so no review runs on a partial branch, and the root closes failed. Rejected: letting the stages run on the partial branch (review tokens spent on work a human has given up on), and an `abort_scope` scope around the later stages (three inherited superpowers steps copied whole, which a superpowers bump can break). |

The patched lite-build compiled `implement` to `gc.drain_formula = superpowers-lite-work-item`
on `superpowers-lite.operator`, with gc's default `gc.drain_on_item_failure = continue` for a
separate drain. Every item is dispatched; one whose blocker did not land fails at
`prepare-worktree`.

### Building it

1. Build "Card repair and resume", with `abandon` cancelling a lite-build (open question 5).
2. Build 2a with its tests, including the summary writer in `close-anchor`.
3. Run one real lite-build on 2a. gcexp's new `paintbrush` rig is the first candidate.
4. Build 2b, with the `superpowers-lite-plan-review` expansion, and run it on the next real build
   to take the measurements above.
5. 2c, when the measurements are in.

## Calibration and metrics

A `superpowers-lite-calibrate` formula runs a fixed set of 10 to 20 cards with known outcomes
against the current slot bindings. It records per card: check pass rate, escalations, review
findings, wall time and tokens. Rerun it when a model ships or a subscription changes; it answers
questions such as whether gpt-6-luna is strong enough for `lite-t3`. Until then, gpt-6-luna stays
in `lite-review-cross`, where simpletracker already uses it.

The first cards come from simpletracker's history, then from the other rigs. The pack declares
`[[pricing]]` entries for its default models; cities add their own.

gc records model token usage only for the `claude` and `codex` harness families
(`internal/worker/invocation_telemetry.go`, `invocationUsageSpecs`); pi, opencode and the rest
are skipped. gc finds Claude transcripts only under `~/.claude/projects`
(`sessionlog.DefaultSearchPaths`) plus `[daemon] observe_paths`, and ignores
`CLAUDE_CONFIG_DIR`. A city whose agents run with `CLAUDE_CONFIG_DIR` set records no model facts
until `observe_paths` names `$CLAUDE_CONFIG_DIR/projects`. That is why gcexp's
`.gc/usage.jsonl` holds 4849 compute facts and no model facts at all. Calibration reads
`kind = "model"` facts for Claude and Codex once that is fixed, reads the session's transcript
for other harnesses, and for gateway-billed models (opencode-go, OpenRouter) cross-checks
against the gateway's usage report.

The per-item records also give an escalation rate per kind: a kind that never escalates can
start on a cheaper slot, and one that escalates often can start at T2.

## Learnings and panels (phase 4)

- A periodic T2 step reads failed attempts and proposes checklist lines for the kinds that fail,
  as compound-engineering's compound step does. A human merges them.
- Optional discovery panel before requirements, using the fork's discovery roles as a lane list
  (product, users, domain, existing solutions, dependencies): `selector` picks lanes, T2
  researches, `lite-plan` merges, a human approves.
- Optional design-review panel for UI work: UX, information architecture, UI, accessibility.

## Relation to superpowers

v2 keeps six of nine stages as superpowers runs them. It overrides `plan`, `plan-review` and
`implement` by step id, drains its own per-item formula, and replaces every agent. Lite's existing rule applies: bump the
superpowers pin and lite together, and recompile every lite formula after a bump.

If superpowers bumps keep breaking the overrides, lite drops the superpowers import, extends
gascity's `build-base` directly and vendors the brainstorming and planning prompts it still
uses. superpowers is MIT-licensed.

## Upstream drafts (D5)

For the owner to review and file, kept in `gcexp/upstream-drafts/`:

1. Install hooks for an agent's resolved harness. Today `install_agent_hooks` is per agent and
   does not follow the provider (`internal/config/resolve.go:144`), so moving a slot to pi leaves
   agents without `.pi/extensions/gc-hooks.js`, which pi's builtin args load. Upstream already
   tracks this as gascity#4375, with an unmerged fix in #4376, so the draft is a comment there:
   `gascity-4375-comment-hooks-follow-provider.md`.
2. Rig-level providers, `[rigs.providers.<name>]` shadowing the city's (or the lighter alias
   form, `[rigs.provider_aliases] lite-t1 = "st-t1"`), so one rig can re-point a slot with one
   block instead of one patch per agent: `gascity-rig-provider-overrides.md`.

## Phases

| Phase | Scope | Done when |
|---|---|---|
| 1 | Slots; `operator`, `card-cutter`, executors, `card-reviewer`; card schema; checks; per-item loop; `bugfix` and `tdd-feature` kinds; lite-work on the loop; first calibration cards | lite-work drains a simpletracker convoy with T1 on a cheap model, and every escalation is recorded |
| 2 | lite-build: 2a tiered implement step, 2b plans without code, 2c own agents for the remaining stages and cross-family review (see "Phase 2: lite-build on the tiered loop") | 2a: a lite-build run lands every task through the ladder with no hand steps; 2c: a lite-build run completes with only `lite-*` agents |
| 3 | More kinds, chosen by escalation rate; calibration formula | each kind has an escalation rate from real runs |
| 4 | Learnings step; discovery and design panels | |

Phase 1 closed on 2026-11-07. A simpletracker convoy drained with T1 on Haiku, and the one real
escalation (`smt-rl47`, T1 to T2) was recorded on the work bead and in its findings. The T3 gate and
attempt ran only in the lab: forcing a real one needs a bead that both Haiku and Sonnet fail, and
none has turned up. The first real T3 still stops at the gate for a human `approve`.

## Open questions

Answered on 2026-11-06 in a scratch city (gc 1.5.1, superpowers and gascity at `390cac1a`),
by compiling formulas with `gc formula show` and reading gc's source. No controller ran.

| # | Question | Answer |
|---|---|---|
| 1 | Can a gate be a script instead of an agent? | No. Gate types are `gh:run`, `gh:pr`, `timer`, `human` and `mail`; `condition` is decided at compile time. Escalation uses the `on_complete` state machine instead (see "Per-item loop"), which needs no gate. |
| 2 | Can a card schema sit next to `gc.build.decomposition.v1`? | Yes; see "Task card". |
| 3 | Beads per item | v1 `superpowers-lite-work-item`: 21. Static ladder with gates: 20. State machine, compiled: 9 when T1 passes, 14 with a T2 escalation, 7 more for T3. Measured in the live run: 7, 10, and about 5 more for T3. |
| 4 | Token usage for pi? | No; see "Calibration and metrics". |
| 5 | Dots in provider names? | No; slots use dashes. |
| 6 | Does `../assets/scripts/checks/build-artifact-valid.sh` reach gascity's copy through superpowers? | Yes. It compiled to `gascity/assets/scripts/checks/build-artifact-valid.sh` of the `390cac1a` snapshot. |

Answered the same day by a live run in a throwaway city (`GC_HOME` plus `GC_ISOLATED=1`, its
own supervisor and control dispatcher). Agents were suspended and their steps were closed by
hand with `gc bd update` and `gc bd close`, so no model ran:

| # | Question | Answer |
|---|---|---|
| 7 | Does a `fanout` wait for its bonded molecules, so `workflow-finalize` covers the chain? | Yes. The item root closed only after the last fragment (land, or a failed verify). |
| 8 | Do bonded fragments act on the item's worktree and source anchor? | Fragments carry the item's root, so steps find the source anchor through `gc.root_bead_id` and read `work_dir` from it as v1 does. Vars like `issue` must be passed through the bond (see "Per-item loop"). |
| 9 | How does verify write `gc.output_json`? | `gc bd update <step> --set-metadata gc.output_json=...` before closing, which a pack command can run so the JSON never depends on the model formatting it. The command itself is not tested yet. |

Answered by the phase 1 lab run (2026-11-06, same throwaway city setup). The pack was imported
at city scope from the working copy, its agents ran `sleep` instead of a model, and each step was
played by running the real pack commands inside a live session's environment, through the real
`gc hook --claim`. Two items ran: one rejected at T1 (diff scope) and T2 (review), approved by a
human and passed at T3; one approved at T1, landed and closed.

| # | Question | Answer |
|---|---|---|
| 11 | Do pack commands get their arguments? | Yes, verbatim, including quoted multi-word values; gc imposes no timeout. |
| 12 | Are scope=rig agents of a city-scope import created in each rig? | Yes. Rigs need no import of their own. |
| 13 | What does the T3 gate look like? | A bead of type `gate` with `gc.root_bead_id` set to the item root, which `needs` it. It inherits the bonding step's route (the card reviewer then), but `bd ready` leaves gates out, so no agent can claim it, and it starts no session. `approve` closes it. |
| 14 | Beads per item, measured | 8 under the item root when T1 passes, 16 for T1, T2 and T3. |
| 15 | Does a step run when the step it needs failed? | Yes: `close-anchor` ran after a refused `land`. It checks the landed commit itself and fails safely. |
| 16 | Can a lab process pose as a session? | Only with a live session's identity: the controller SIGTERMs processes whose `GC_SESSION_ID` names no session it knows (`cmd/gc/session_beads.go`), and `gc hook` without one reports `drain`. |

Traced from gc's source and checked against gcexp's session beads:

| # | Question | Answer |
|---|---|---|
| 10 | Why does gcexp record no model usage facts even for Claude? | gc searches `~/.claude/projects` for transcripts, but gcexp's agents run with `CLAUDE_CONFIG_DIR=~/.config/claude-priv`. `gc session logs mayor` fails the same way and succeeds once the real `projects` directory is on the search path. See "Calibration and metrics". |

Risks:

- The superpowers pin grows heavier with every override (see "Relation to superpowers").
- Model choices stay opinion until the calibration cards exist, so phase 1 writes them.
- Real runs cover T1 and T2 only (simpletracker, 2026-11-07). Three no-code items ran: two passed at
  T1, and `smt-rl47` was rejected at T1 for missing docstrings and passed at T2. The T3 gate and a
  T3 attempt have run only in the lab, with the agents played by hand.
- Cards still carry the design. `smt-rl47`'s Steps spell out the lexer as prose (frame stack,
  dollar-run rule, parse order), and `card-cutter` wrote 105,104 output tokens on Opus for that one
  card against 74,475 for `executor-t1`. So these runs show that Haiku can implement a written
  design, and the cutter stays the main expense.
- Replays on a rig leak. Cutters inspect git history and the disk unprompted: `smt-rl47`'s Opus cutter
  read the historical solution in `simpletracker-impl`, and `smt-ura1`'s Sonnet cutter found
  `smt-rl47`'s card and landed code and copied the card (11 diff lines of 218). Neither run measures
  how well that model designs, so calibration needs a repository and artifact tree holding only
  the base snapshot. Executors and reviewers read nothing outside their own item in those runs.
- One clean comparison so far (2026-11-07, a rig holding only the base snapshot, one run each):
  Opus cut that card with 40,989 output tokens and 1 refusal in about 6 minutes, Sonnet 5 with
  67,854 tokens and 9 refusals in about 13 minutes. Both cards led Haiku to a T1 pass on all 36
  independent tests. At list prices Sonnet came out dearer, because its longer session re-read
  more cache, so `lite-plan` stays on Opus. The 8 KiB cap caused most of the refusals and was dropped.
- T1 gets one retry before T2 (added 2026-11-08). The only real escalation so far
  (`smt-rl47`) went to Sonnet to add docstrings, which Haiku could have fixed. The retry path is
  covered by unit tests; no real run has taken it yet.
- The per-item reviewer caught a real behavioural gap in a harness trial (2026-11-07): given the
  historical solution, which fails 5 of the 36 independent tests, Haiku rejected 6 of 6 and named
  the header and string-template faults each time, and it approved a good diff 3 of 3. That diff
  was far from its card, though, so a subtle bug in a diff that follows the card is still untested.

## References

- `danbak0757/opencode`, commits `9a56d46` to `be580e0` (2026-10-28 to 10-30): 67 agents,
  `COORDINATION.md`, `team_run`, work modes.
- `gastownhall/gascity-packs` at `796d7ec`: `compound-engineering` (selector and gate lanes),
  `superpowers`, `bmad`, `gstack`, `gascity` (`build-base`, decomposition schema).
- gc v1.5.1 (`4f698fe`): `docs/guides/configuring-an-agent.md`, `docs/reference/specs/pack-spec.md`
  §1.2.7, `internal/config/pack.go`, `internal/config/resolve.go`,
  `internal/worker/builtin/profiles.go`.
- Aider polyglot leaderboard, architect mode entries.
