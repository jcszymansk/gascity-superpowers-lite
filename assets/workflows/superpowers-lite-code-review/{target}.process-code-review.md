Act on the two reviews of the build branch: fix what they require, then hand
the branch back for a fresh review.

The workflow root is the bead `$CLAIMED_ROOT_BEAD_ID`.
Read, from workflow root metadata, the code-review context at
`gc.build.code_review_context_path` (it names the review branch and the
source bead), the code review at `gc.build.code_review_report_path` and the
gap analysis at `gc.build.gap_analysis_report_path`.

If both reviews approve, change nothing: write a summary that says so, set
root metadata `gc.build.code_review_status=approved` and close with verdict
`done`.

Otherwise, check each required finding against the code before you act; a
reviewer can be wrong. Fix the ones that hold, and record each one you reject
with the evidence. Optional findings are yours to take or leave, with a reason
either way. Work on the review branch in a directory of your own:

```bash
WT="/tmp/lite-review-$CLAIMED_BEAD_ID"
[ -d "$WT" ] || git -C "$GC_RIG_ROOT" worktree add "$WT" <review branch>
```

Run every build and test through `gc superpowers-lite long-run --dir "$WT" '<command>'`.
It runs the command in a process that survives this session and returns within
two minutes; while it says the command still runs, run the same line again at
once, until it prints the exit status. Never end your turn while a command
runs, nor leave one in the background to wait for it: gc restarts a session
that sits idle at its prompt while it holds this step, and the restart kills
background jobs. A restarted session finds the same `$WT` and the same run.

If git refuses because the branch is checked out elsewhere, close with
`gc.outcome=fail` and that error as `gc.failure_reason`; never force it.
Run the project's build and tests in the worktree, commit each fix with a
message whose last line is `Bead: <source bead id>`, then, before closing,
remove the worktree: `git -C "$GC_RIG_ROOT" worktree remove "$WT"`. A later
step commits to this branch and fails while any worktree holds it.

After fixing, set root metadata `gc.build.code_review_status=draft` and close
with verdict `iterate`, even when every test passes: the reviewers must judge
the repaired branch, and this lane never approves its own repair. Close with
`done` only when both reviews approved.

Write the review fix summary to the path at root metadata
`gc.build.review_fix_summary_path`: for each finding, its id, what you did
(fixed in which commit, rejected and why, or deferred), the files changed,
the commands you ran with their results, any blocker, and the branch tip you
leave. If you give it `gc.build.review.v1` front matter, use only the coverage
statuses `covered`, `blocked`, `deferred`, `not_applicable`, `out_of_scope`
and `superseded`, with a `rationale:` on each row that is not `covered`.

Close with verdict `done` or `iterate`:

```bash
gc bd update "$CLAIMED_BEAD_ID" \
  --set-metadata 'gc.outcome=pass' \
  --set-metadata 'code_review.verdict=iterate' \
  --set-metadata 'code_review.report_path=<summary path>' \
  --set-metadata 'code_review.output_path=<summary path>'
gc bd close "$CLAIMED_BEAD_ID" --reason 'Review fixes: iterate.'
```
