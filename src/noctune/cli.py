"""Command line: `init DIR`, `run --config PATH --out DIR`, `night --config PATH --home DIR [--when-idle]`,
`answer --out DIR WORD`, `report --out DIR`, `compare --out A --out B`."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import text
from .compare import compare_text
from .config import ConfigError, load_config
from .engines import make_engine
from .heads import make_head
from .nights import finish, make_report, night, write_meta
from .room import ANSWERS, send_answer
from .runner import EXIT_ENGINE_RUNNING, EXIT_SETUP_CHANGED, run
from .starter import write_starter


def cmd_init(args) -> int:
    folder = Path(args.folder).resolve()
    if not write_starter(folder):
        print(text.INIT_NOT_EMPTY.format(folder=folder), file=sys.stderr)
        return 1
    print(text.INIT_DONE.format(folder=folder))
    return 0


def cmd_run(args) -> int:
    cfg = load_config(Path(args.config))
    out = Path(args.out)
    engine = make_engine(cfg)
    try:
        summary = run(cfg, out, make_head(cfg, out), engine)
    except KeyboardInterrupt:
        write_meta(out, cfg, "interrupted")
        print(text.INTERRUPTED)
        return 130
    if summary["exit_code"] in (EXIT_ENGINE_RUNNING, EXIT_SETUP_CHANGED):
        return summary["exit_code"]  # nothing was measured: leave the report and best.txt alone
    finish(out, cfg, engine, summary)
    return summary["exit_code"]


def cmd_night(args) -> int:
    cfg = load_config(Path(args.config))
    try:
        _, summary = night(cfg, Path(args.home), make_engine(cfg), idle_min=args.when_idle)
    except KeyboardInterrupt:
        print(text.INTERRUPTED)
        return 130
    return summary["exit_code"]


def cmd_report(args) -> int:
    out = Path(args.out)
    if not (out / "results.jsonl").exists():
        print(text.NO_RESULTS.format(out=out), file=sys.stderr)
        return 1
    print(make_report(out))
    return 0


def cmd_answer(args) -> int:
    offered = send_answer(Path(args.out), args.answer)
    if offered is None:
        print(text.NO_QUESTION.format(out=args.out), file=sys.stderr)
        return 1
    if args.answer not in offered:
        print(text.NOT_OFFERED.format(answer=args.answer, offered=" / ".join(offered)), file=sys.stderr)
        return 1
    print(text.ANSWER_SENT.format(answer=args.answer))
    return 0


def cmd_compare(args) -> int:
    outs = [Path(p) for p in args.out]
    for out in outs:
        if not (out / "results.jsonl").exists():
            print(text.NO_RESULTS.format(out=out), file=sys.stderr)
            return 1
    print(compare_text(*outs))
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")  # a "?" on the screen must not end an overnight run
    ap = argparse.ArgumentParser(prog="noctune", description=text.CLI_ABOUT)
    sub = ap.add_subparsers(dest="command", required=True)
    i = sub.add_parser("init", help=text.CLI_INIT)
    i.add_argument("folder")
    i.set_defaults(func=cmd_init)
    r = sub.add_parser("run", help=text.CLI_RUN)
    r.add_argument("--config", required=True)
    r.add_argument("--out", required=True)
    r.set_defaults(func=cmd_run)
    n = sub.add_parser("night", help=text.CLI_NIGHT)
    n.add_argument("--config", required=True)
    n.add_argument("--home", required=True)
    n.add_argument("--when-idle", type=float, nargs="?", const=10.0, metavar="MINUTES", help=text.CLI_WHEN_IDLE)
    n.set_defaults(func=cmd_night)
    p = sub.add_parser("report", help=text.CLI_REPORT)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_report)
    w = sub.add_parser("answer", help=text.CLI_ANSWER)
    w.add_argument("--out", required=True)
    w.add_argument("answer", choices=ANSWERS)
    w.set_defaults(func=cmd_answer)
    c = sub.add_parser("compare", help=text.CLI_COMPARE)
    c.add_argument("--out", required=True, action="append")
    c.set_defaults(func=cmd_compare)
    args = ap.parse_args(argv)
    if args.command == "compare" and len(args.out) != 2:
        c.error(text.CLI_COMPARE)
    try:
        return args.func(args)
    except ConfigError as e:
        print(text.CONFIG_ERROR.format(error=e), file=sys.stderr)
        return 1
