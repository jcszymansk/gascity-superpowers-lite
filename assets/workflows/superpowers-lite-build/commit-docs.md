Commit the build's lasting documents (requirements, design, final report) to
its integration branch, next to the code they describe, so they merge with it.
This step is mechanical: do not edit the documents, and move no ref other than
the integration branch.

1. Read `gc.root_bead_id` from this step bead as `ROOT`. From `ROOT`'s metadata
   read `gc.build.requirements_path`, `gc.build.design_path`,
   `gc.build.final_report_path` and, if present, `gc.build.finalize_head` as
   `FINALIZE_HEAD` (else leave it empty: no finisher is required to write it).
   Read convoy `{{convoy_id}}`: its `target` metadata is `BRANCH`, and the beads
   it tracks are the source beads. `gc bd show --json` returns an object or a
   one-element list; handle both. Fail this step if `BRANCH` or a path is
   missing, or a path is not a readable file. Do not look for the branch
   anywhere else.
2. Run, with the values filled in:

   ```sh
   set -euo pipefail
   cd "$GC_RIG_ROOT"
   COMMIT="$(git rev-parse --verify -q "refs/heads/$BRANCH^{commit}")" ||
       { echo "branch $BRANCH does not exist"; exit 1; }
   FINALIZE_HEAD="${FINALIZE_HEAD:-}"
   if [ -n "$FINALIZE_HEAD" ] && [ "$FINALIZE_HEAD" != "$BRANCH@$COMMIT" ]; then
       echo "finalize recorded $FINALIZE_HEAD, but $BRANCH is at $COMMIT"; exit 1
   fi
   if git worktree list --porcelain | grep -qx "branch refs/heads/$BRANCH"; then
       echo "$BRANCH is checked out in a worktree"; exit 1
   fi
   WT="$(mktemp -d)/docs"
   trap 'git worktree remove --force "$WT" 2>/dev/null || true' EXIT
   git worktree add -q --detach "$WT" "$COMMIT"
   DEST="{{docs_dir}}/$ROOT"
   mkdir -p "$WT/$DEST"
   cp "$REQUIREMENTS" "$WT/$DEST/requirements.md"
   cp "$DESIGN" "$WT/$DEST/design.md"
   cp "$FINAL_REPORT" "$WT/$DEST/final-report.md"
   git -C "$WT" add -f "$DEST"
   git -C "$WT" commit -q -m "$SUBJECT" -m "$BODY" -m "$TRAILERS"
   NEW="$(git -C "$WT" rev-parse HEAD)"
   git update-ref -m "docs of $ROOT" "refs/heads/$BRANCH" "$NEW" "$COMMIT"
   ```

   `COMMIT` is the branch tip when the block starts, and `update-ref` moves the
   branch only if it is still there, so a branch moved meanwhile is left alone.
   `add -f` because ignore rules such as `build/` can match `{{docs_dir}}`.
   Write `SUBJECT` in the repository's commit style, for example
   `docs: add the requirements, design and final report of build <ROOT>`.
   `BODY` says these are the lasting documents of workflow `ROOT` and that its
   other artifacts stay under `{{artifact_root}}`. `TRAILERS` holds one
   `Bead: <id>` line per source bead, followed directly by any other trailers
   (`Co-Authored-By:`), with no blank line, so git sees them all as trailers.
3. Set `gc.build.docs_commit=<NEW>` and `gc.build.docs_path=<DEST>` on `ROOT`,
   then close this step with `gc.outcome=pass`.

On any failure, leave the branch as it was (the block removes its own
worktree) and close this step with `gc.outcome=fail` and the error as the
reason. Never commit the documents anywhere else, and never commit any other
artifact.
