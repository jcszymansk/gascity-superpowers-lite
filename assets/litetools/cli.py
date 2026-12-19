"""Command-line entry: ``gc superpowers-lite <command> [args]``.

Exit status 0 means the command did its job (which may be closing a step as
failed); 1 means it refused or could not run, and the step is unchanged
unless the message says otherwise; 2 is a usage error.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path
from typing import Callable, Mapping, Sequence

from litetools import commands, donewhen
from litetools.commands import Ctx, Outcome
from litetools.context import load_env
from litetools.gc import Gc
from litetools.ladder import Blocker, Verdict
from litetools.result import Err

log = logging.getLogger("litetools")

HUMAN_COMMANDS = ("approve", "abandon", "resume")
"""Commands a human runs from any shell: they need no agent environment."""


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gc superpowers-lite")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("claim", "prepare-worktree", "cut-card-start", "attempt-start", "verify", "approval", "land", "close-anchor"):
        sub.add_parser(name)
    run_cmd = sub.add_parser("run")
    run_cmd.add_argument("shell_command")
    long_cmd = sub.add_parser("long-run")
    long_cmd.add_argument("--dir", help="the directory to run in (default: the current one)")
    long_cmd.add_argument("shell_command")
    runner = sub.add_parser("done-when-run", help=argparse.SUPPRESS)
    runner.add_argument("state_dir")
    finish_card = sub.add_parser("cut-card-finish")
    finish_card.add_argument("--blocked", help="the work bead cannot become cards (unclear, or needs a human decision), and why")
    finish = sub.add_parser("attempt-finish")
    finish.add_argument("--summary", help="what the attempt changed and why")
    finish.add_argument("--subject", help="with --summary: the commit subject, in the repository's commit convention")
    finish.add_argument(
        "--co-author",
        action="append",
        default=[],
        metavar="NAME <EMAIL>",
        help="with --summary: credit a co-author in a Co-Authored-By trailer; repeat for more",
    )
    finish.add_argument("--blocked", help="why the attempt cannot be finished")
    finish.add_argument(
        "--blocker",
        choices=[b.value for b in Blocker],
        help="with --blocked: card when the card cannot be met as written, work when the card is sound "
        "but the change could not be made to work",
    )
    decide = sub.add_parser("verdict")
    decide.add_argument("choice", choices=[v.value for v in Verdict])
    decide.add_argument("--reason", help="the problems found, or why the attempt cannot be fixed; required unless approving")
    approve = sub.add_parser("approve")
    approve.add_argument("--rig", help="the rig that holds the work bead (default: $GC_RIG, else the current directory's)")
    approve.add_argument("anchor", help="the work bead whose t3 attempt to approve")
    give_up = sub.add_parser("abandon")
    give_up.add_argument("--rig", help="the rig that holds the work bead (default: $GC_RIG, else the current directory's)")
    give_up.add_argument("--reason", help="why the item is given up, recorded on the work bead")
    give_up.add_argument("anchor", help="the work bead to give up at its open gate")
    resume = sub.add_parser("resume")
    resume.add_argument("--rig", help="the rig that holds the work bead (default: $GC_RIG, else the current directory's)")
    resume.add_argument("--reason", required=True, help="what was wrong with the card, or why a stronger tier should try it")
    resume.add_argument("--escalate", action="store_true", help="keep the card unchanged and give it to the next tier")
    resume.add_argument("anchor", help="the work bead whose card was repaired")
    return parser


def _setup_logging(environ: Mapping[str, str]) -> None:
    level = getattr(logging, environ.get("LITE_LOG_LEVEL", "INFO").upper(), logging.INFO)
    log.setLevel(logging.DEBUG)
    stderr = logging.StreamHandler(sys.stderr)
    stderr.setLevel(level)
    stderr.setFormatter(logging.Formatter("lite: %(levelname)s %(message)s"))
    log.addHandler(stderr)
    city = environ.get("GC_CITY", "").strip()
    if city:
        path = Path(city) / ".gc" / "runtime" / "superpowers-lite" / "commands.log"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            handler = logging.FileHandler(path, encoding="utf-8")
        except OSError:
            return
        handler.setLevel(logging.DEBUG)
        who = environ.get("GC_SESSION_NAME") or environ.get("GC_AGENT") or "?"
        handler.setFormatter(logging.Formatter(f"%(asctime)s {who} %(levelname)s %(name)s: %(message)s"))
        log.addHandler(handler)


def _dispatch(ctx: Ctx, args: argparse.Namespace) -> Outcome:
    simple: dict[str, Callable[[Ctx], Outcome]] = {
        "claim": commands.claim,
        "prepare-worktree": commands.prepare_worktree,
        "cut-card-start": commands.cut_card_start,
        "attempt-start": commands.attempt_start,
        "verify": commands.verify,
        "approval": commands.approval,
        "land": commands.land,
        "close-anchor": commands.close_anchor,
    }
    if args.command in simple:
        return simple[args.command](ctx)
    if args.command == "cut-card-finish":
        return commands.cut_card_finish(ctx, args.blocked)
    if args.command == "attempt-finish":
        blocker = Blocker(args.blocker) if args.blocker is not None else None
        return commands.attempt_finish(
            ctx, args.summary, args.subject, args.blocked, blocker, tuple(args.co_author)
        )
    if args.command == "run":
        return commands.run(ctx, args.shell_command)
    if args.command == "long-run":
        workdir = Path(args.dir) if args.dir else Path.cwd()
        return commands.long_run(ctx, args.shell_command, workdir.resolve())
    if args.command == "verdict":
        return commands.verdict(ctx, Verdict(args.choice), args.reason)
    return Err(f"no handler for {args.command}")


def main(argv: Sequence[str], environ: Mapping[str, str]) -> int:
    """Run one command and return its exit status."""
    args = _parser().parse_args(list(argv))
    _setup_logging(environ)
    log.debug("%s %s", args.command, " ".join(argv[1:]))
    binary = environ.get("LITE_GC_BIN", "gc")
    if args.command == "done-when-run":
        return donewhen.run_detached(Path(args.state_dir))
    if args.command in HUMAN_COMMANDS:
        rig = args.rig or environ.get("GC_RIG", "").strip()
        human_gc = Gc(binary, dict(environ), rig)
        if args.command == "approve":
            return _report(args.command, commands.approve(human_gc, args.anchor), None)
        if args.command == "resume":
            who = environ.get("USER", "").strip() or environ.get("GC_SESSION_ID", "").strip() or "unknown"
            resumed = commands.resume(human_gc, args.anchor, args.reason, args.escalate, who)
            return _report(args.command, resumed, None)
        return _report(args.command, commands.abandon(human_gc, args.anchor, args.reason), None)
    env = load_env(environ)
    if isinstance(env, Err):
        print(f"gc superpowers-lite {args.command}: {env.error}", file=sys.stderr)
        return 1
    gc = Gc(binary, dict(environ), env.value.rig)
    return _report(args.command, _dispatch(Ctx(env.value, gc), args), gc)


def _report(command: str, result: Outcome, gc: Gc | None) -> int:
    """Print a command's outcome, drain-ack when it asks to, and return the exit status."""
    if isinstance(result, Err):
        log.error("%s refused: %s", command, result.error)
        print(f"gc superpowers-lite {command}: {result.error}", file=sys.stderr)
        return 1
    print(result.value.message, flush=True)
    if result.value.drain and gc is not None:
        acked = gc.run("runtime", "drain-ack")
        if isinstance(acked, Err):
            log.warning("drain-ack failed: %s", acked.error)
            print("Now run `gc runtime drain-ack` and exit.")
    return 0


def run() -> None:
    """Process entry point."""
    sys.exit(main(sys.argv[1:], os.environ))
