Check the whole build branch against what it was meant to deliver: every
requirement and acceptance criterion, the plan, and the evidence the tasks
claim. You change nothing; the fix lane acts on your report.

The workflow root is the bead `$CLAIMED_ROOT_BEAD_ID`.
Read the code-review context at workflow root metadata
`gc.build.code_review_context_path`. It names the review branch, the task
summaries, and the requirements, plan and decomposition. For each
requirement, find the code that implements it and the test that proves it.
Flag a requirement with no implementation or no test, a test that would pass
without the behaviour, drift from the plan, and a claim in a summary that no
command or artifact supports. To run a build or a test, check the branch out
detached in a directory of your own, and remove it before closing:

```bash
WT="/tmp/lite-review-$CLAIMED_BEAD_ID"
[ -d "$WT" ] || git -C "$GC_RIG_ROOT" worktree add --detach "$WT" <review branch>
# build and test in "$WT"
git -C "$GC_RIG_ROOT" worktree remove "$WT"
```

Run every build and test through `gc superpowers-lite long-run --dir "$WT" '<command>'`.
It runs the command in a process that survives this session and returns within
two minutes; while it says the command still runs, run the same line again at
once, until it prints the exit status. Never end your turn while a command
runs, nor leave one in the background to wait for it: gc restarts a session
that sits idle at its prompt while it holds this step, and the restart kills
background jobs. A restarted session finds the same `$WT` and the same run.

Give every finding an id (GAP-1, GAP-2, ...), a severity (required or
optional), the requirement it concerns, and the file, command or artifact
that shows it.

On a retry (your bead's `gc.attempt` above 1) the context still describes
the first review. Read the review fix summary at root metadata
`gc.build.review_fix_summary_path` and judge the branch as it is now: iterate
only for a required finding still present or a claimed fix you cannot verify.

Write the report to the path at root metadata
`gc.build.gap_analysis_report_path`. It must be valid `gc.build.review.v1`:
this front matter, then the sections `## Verdict`, `## Findings` and
`## Verification`.

```yaml
---
schema: gc.build.review.v1
workflow:
  id: <workflow root id>
  formula: <workflow formula>
methodology:
  pack: superpowers-lite
  name: superpowers-lite-code-review
producer:
  formula: superpowers-lite-code-review
  stage: gap-analysis-review
  attempt: <gc.attempt>
status: approved
trace:
  upstream:
    - path: <requirements path>
      hash: sha256:<digest>
      ids: [REQ-1]
  coverage:
    - id: REQ-1
      status: covered
---
```

Use `status: changes_required` when you iterate. Every id an upstream entry
lists appears once in `trace.coverage` and once in a Markdown table with an
`ID` and a `Status` column, with the same statuses. Coverage statuses are
`covered`, `blocked`, `deferred`, `not_applicable`, `out_of_scope` and
`superseded`; give each row that is not `covered` a `rationale:` in the front
matter.

Close with your verdict, `approve` or `iterate`:

```bash
gc bd update "$CLAIMED_BEAD_ID" \
  --set-metadata 'gc.outcome=pass' \
  --set-metadata 'code_review.gap_verdict=approve' \
  --set-metadata 'code_review.gap_report_path=<report path>' \
  --set-metadata 'code_review.output_path=<report path>'
gc bd close "$CLAIMED_BEAD_ID" --reason 'Gap analysis: approve.'
```

Leave `code_review.verdict` and `code_review.report_path` to the fix lane.
