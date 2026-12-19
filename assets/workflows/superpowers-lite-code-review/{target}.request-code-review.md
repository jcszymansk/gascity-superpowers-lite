Review the code of the whole build branch, as it stands after the tiered
loop landed every task. You change nothing; the fix lane acts on your report.

The workflow root is the bead `$CLAIMED_ROOT_BEAD_ID`.
Read the code-review context at workflow root metadata
`gc.build.code_review_context_path`. It names the review branch, its commits
and changed files, and the requirements, plan and decomposition. Read the
code at the branch tip with `git show` and `git diff`. Should you build or
test, do it in a detached worktree at `WT="/tmp/lite-review-$CLAIMED_BEAD_ID"`
(add it only if missing, remove it before closing), and
run every build and test through `gc superpowers-lite long-run --dir "$WT" '<command>'`.
It runs the command in a process that survives this session and returns within
two minutes; while it says the command still runs, run the same line again at
once, until it prints the exit status. Never end your turn while a command
runs, nor leave one in the background to wait for it: gc restarts a session
that sits idle at its prompt while it holds this step, and the restart kills
background jobs. A restarted session finds the same `$WT` and the same run.

Each task was reviewed alone against its card. Look above all for what only
shows across tasks: pieces that do not fit together, duplicated helpers, a
behaviour one task changed under another. Then check correctness at
boundaries and on failure paths, that each test pins down the behaviour it
claims, error handling, naming, dead code, and the rules in the repository's
own documentation. Give every finding an id (CR-1, CR-2, ...), a severity
(required or optional), the file and line, and the change that fixes it,
precise enough that the fix lane need not ask.

On a retry (your bead's `gc.attempt` above 1) the context still describes
the first review. Read the review fix summary at root metadata
`gc.build.review_fix_summary_path` and judge the branch as it is now: iterate
only for a required finding still present or a claimed fix you cannot verify
in the code.

Write the report to the path at root metadata
`gc.build.code_review_report_path`. It must be valid `gc.build.review.v1`:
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
  stage: request-code-review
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
  --set-metadata 'code_review.review_verdict=approve' \
  --set-metadata 'code_review.review_report_path=<report path>' \
  --set-metadata 'code_review.output_path=<report path>'
gc bd close "$CLAIMED_BEAD_ID" --reason 'Code review: approve.'
```

Leave `code_review.verdict` and `code_review.report_path` to the fix lane.
