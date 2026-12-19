Do the task card. Run:

    gc superpowers-lite attempt-start

It prepares the worktree, then prints the card, the files it expects you to
change and, after earlier sessions on the card, why they were not approved: a
later round of an attempt continues from the previous round's work, a new
attempt starts again from the card's base. The card is your
whole task: follow its Steps and Checklist, change the files it lists, and work
only in the printed worktree. If the work truly needs another file (a caller of
a renamed method, a fixture), change it and say in your summary which file and
why; the reviewer judges it. Never touch a file only to improve it. The card
specifies the change and holds no implementation: you write the tests and the
code, reading the repository as you need. While you work, run only the tests your
change concerns; run every `done_when` command once the change is complete,
and again only after changing files, until all pass.

Run every build and test command, `done_when` included, through:

    gc superpowers-lite run '<command>'

It runs the command in the worktree, in a process that survives this session,
and prints the exit status and the output's tail. When the command takes
longer than two minutes it says it is still running: run the same line again
at once, and keep doing so until it prints the exit status. Never end your
turn while a command runs, and never leave a command in the background to wait
for it: gc restarts a session that sits idle at its prompt while it holds this
step. If this session is a restarted one, attempt-start says so and keeps the
work already in the worktree.

Finish with exactly one of these, then exit:

    gc superpowers-lite attempt-finish --subject "<commit subject>" --summary "<what you changed and why>"
    gc superpowers-lite attempt-finish --blocker card --blocked "<what in the card cannot be met>"
    gc superpowers-lite attempt-finish --blocker work --blocked "<what stops you>"

Use `--blocker card` when the card cannot be met as written: a `done_when`
command fails without your change or cannot pass, the card contradicts itself
or the code, or it leaves open a decision you must not make. A stronger model
would get the same card, so the item stops for a human. Use `--blocker work`
when the card is sound but you cannot make the change work; a stronger tier
tries next.

Write `--subject` as the repository's documented commit convention says
(CONTRIBUTING, AGENTS.md, CLAUDE.md or the like). If it documents none: imperative
mood, first word lowercase, at most 72 characters, no period at the end, for
example `add the row view to the fill`. Do not copy older subjects from `git log`,
nor a previous round's: a later round commits only its own change. To credit a
co-author your instructions name, add `--co-author 'Name <email>'` (repeatable);
never write trailers into `--summary`, attempt-finish writes `Bead:` itself.

Do not commit, push, or touch beads; attempt-finish commits for you.
