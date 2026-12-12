Implement the approved decomposition through the superpowers-lite tiered loop.

gc drains the decomposition convoy itself: each task bead becomes one
`superpowers-lite-work-item` workflow, which cuts it into cards, runs the
tiered executors and card reviewers in their own sessions and worktree, and
lands it on the build's target branch. Beads chained with `blocks` edges run
in that order; one whose blocker has not landed fails at prepare-worktree.

A card that cannot be met as written stops its item at a card gate and mails
a human, who repairs the card and runs `gc superpowers-lite resume`, or runs
`gc superpowers-lite abandon`, which fails the item and cancels the rest of
this build. The drain waits meanwhile.

Each landed item records its summary as `gc.implementation.summary_path` on
its task bead, for summarize-implementation.

There is no work in this step for an agent: do not implement, sling or close
anything here.
