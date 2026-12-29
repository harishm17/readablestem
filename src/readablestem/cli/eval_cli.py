"""CLI: `readablestem eval ...`, the reports made from a replay of the test corpus
(`eval.measure`). They convert from recorded answers, so they send nothing and spend nothing.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from readablestem.cli.args import error as _error
from readablestem.cli.args import positive_int as _positive_int


def _cmd_bar(args: argparse.Namespace) -> int:
    """`eval bar REPORT --measure NAME --at-least X`: hold one number of a report against a
    bar. Only a held-out score under the production profile can meet one (eval/split.py)."""
    from readablestem.eval import split

    if not args.report.is_file():
        return _error(f"report not found: {args.report}")
    try:
        report = json.loads(args.report.read_text(encoding="utf-8"))
    except ValueError as exc:
        return _error(f"cannot read {args.report}: {exc}")
    verdict = split.judge(
        report, args.measure, at_least=args.at_least, at_most=args.at_most, kind=args.kind
    )
    print(verdict.line)
    return verdict.exit_code


def _kept_source(kept: Any) -> tuple[str, bool]:
    """The state of the source a kept-records file says it was measured on (`--records` writes
    it as `source`). A file with none, or a malformed one, is stamped as made on a tree with
    changes, which the eval guard does not take as the commit that made it."""
    source = kept.get("source") if isinstance(kept, dict) else None
    if (
        isinstance(source, list)
        and len(source) == 2
        and isinstance(source[0], str)
        and isinstance(source[1], bool)
    ):
        return source[0], source[1]
    return "unknown", True


def _measured(
    args: argparse.Namespace, runs: int, *, outputs: bool = False
) -> tuple[list[list[Any]], Any, tuple[str, bool]] | int:
    """The measured replays `eval cost` and `eval speed` report on: read from `--from`, or
    made now (`eval.measure`) and written to `--records`. Returned with the replays and the
    settings is the state of the source they were measured on, for `measure.record(source=...)`:
    taken before the first conversion, or, for `--from`, the one the kept records carry, so a
    report made from them is stamped with the code that made the decisions, not the checkout of
    the day. `outputs`: each conversion also builds and audits the files a student is given."""
    from readablestem.eval import corpus, measure, run_record

    settings = measure.replay_settings(corpus.ANSWERS)
    if args.records_from is not None:
        if not args.records_from.is_file():
            return _error(f"records not found: {args.records_from}")
        try:
            kept = json.loads(args.records_from.read_text(encoding="utf-8"))
            made = [[measure.Converted.from_dict(row) for row in run] for run in kept["runs"]]
        except (ValueError, KeyError, TypeError) as exc:
            return _error(f"cannot read {args.records_from}: {exc}")
        if not made:
            return _error(f"{args.records_from}: no run in it")
        known = {upload.name for upload in measure.every_upload()}
        unknown = sorted({done.upload for run in made for done in run} - known)
        if unknown:
            return _error(f"{args.records_from}: not uploads of the corpus: {', '.join(unknown)}")
        return made, settings, _kept_source(kept)
    source = run_record.source_state(corpus.REPO)
    uploads = measure.every_upload()
    if args.only:
        unknown = sorted(set(args.only) - {upload.entry for upload in uploads})
        if unknown:
            return _error(f"not in the corpus: {', '.join(unknown)}")
        uploads = [upload for upload in uploads if upload.entry in args.only]
    cores = [part for part in (args.cores or "").split("/") if part]
    made = []
    for number in range(runs):

        def said(done: Any, number: int = number) -> None:
            ended = done.error or f"{done.pages} pages, {done.wall_s:.1f} s, ${done.usd:.4f}"
            print(f"run {number + 1}: {done.upload}: {ended}", file=sys.stderr, flush=True)

        made.append(
            measure.run(
                uploads,
                at_once=args.at_once,
                cores=cores[number % len(cores)] if cores else None,
                said=said,
                outputs=outputs,
            )
        )
    source = run_record.source_at_write(source)
    if args.records is not None:
        args.records.parent.mkdir(parents=True, exist_ok=True)
        kept = {"runs": [[done.as_dict() for done in run] for run in made], "source": list(source)}
        args.records.write_text(json.dumps(kept), encoding="utf-8")
    return made, settings, source


def _add_measure_args(parser: argparse.ArgumentParser, *, at_once: int) -> None:
    parser.add_argument(
        "--only", action="append", metavar="ID", help="a corpus file to measure (repeatable)"
    )
    parser.add_argument(
        "--at-once",
        type=_positive_int,
        default=at_once,
        help=f"uploads converted at the same time (default {at_once})",
    )
    parser.add_argument(
        "--cores", help="CPU list to pin a run to; a list per run, separated by / (0-3/4-7)"
    )
    parser.add_argument("--records", type=Path, help="write what was measured, to report again")
    parser.add_argument(
        "--from",
        dest="records_from",
        type=Path,
        help="report on records written by --records and measure nothing",
    )
    parser.add_argument("--out", type=Path, help="write the report as JSON")


def _write_record(path: Path | None, record: dict[str, Any]) -> None:
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")


def _cmd_cost(args: argparse.Namespace) -> int:
    """`eval cost`: dollars a page by page kind and by step, from a replay of the corpus
    under the production profile (`eval.cost`). Spends nothing."""
    from readablestem.eval import cost, measure

    measured = _measured(args, runs=1)
    if isinstance(measured, int):
        return measured
    (run,), settings, source = measured[0][:1], measured[1], measured[2]
    metrics = cost.report(run, open_pool_usd=settings.open_tier_daily_spend_cap_usd)
    record = measure.record(run, settings, metrics, source=source)
    _write_record(args.out, record)
    print(cost.render(record))
    return 0 if metrics["uploads"]["measured"] else _error("no upload could be measured")


def _cmd_speed(args: argparse.Namespace) -> int:
    """`eval speed`: seconds a page by page kind and by stage, from replays of the corpus
    under the production profile, and the bar against an earlier record (`eval.speed`).
    Exit code 0: the bar is met or none was asked; 1: a page kind is slower than allowed;
    2: the two records cannot be compared."""
    from readablestem.eval import measure, speed

    before = None
    if args.against is not None:
        try:
            before = json.loads(args.against.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return _error(f"cannot read {args.against}: {exc}")
    measured = _measured(args, runs=args.runs)
    if isinstance(measured, int):
        return measured
    runs, settings, source = measured
    metrics = speed.report(runs, allowance=args.allowance)
    record = measure.record(speed.fastest(runs), settings, metrics, source=source)
    _write_record(args.out, record)
    verdict = None if before is None else speed.judge(record, before, allowance=args.allowance)
    print(speed.render(record, verdict))
    if not metrics["uploads"]["measured"]:
        return _error("no upload could be measured")
    if verdict is None or verdict.met:
        return 0
    return 1 if verdict.judged else 2


def _dropped_uploads(path: Path | None, metrics: dict[str, Any]) -> list[str]:
    """The uploads the burden record at `path` measured or owes answers for that this replay
    could not run (a file this machine has not fetched): writing over it would silently measure
    fewer, so it is not written."""
    if path is None or not path.is_file():
        return []
    try:
        kept = json.loads(path.read_text(encoding="utf-8"))["metrics"]
        had = {row["upload"] for row in kept["documents"]} | set(kept["uploads"]["answers_missing"])
    except (OSError, ValueError, KeyError, TypeError):
        return []
    return sorted(had & set(metrics["uploads"]["not_measured"]))


def _cmd_burden(args: argparse.Namespace) -> int:
    """`eval burden`: decisions a page asks of a reviewer, by page kind, by what is decided
    and by why it was asked, from a replay of the corpus under the production profile, and
    the bar against an earlier record (`eval.burden`). Spends nothing. Exit code 0: the bar
    is met or none was asked; 1: a page kind asks for more than before (with `--same`: an
    upload asks for other decisions than the record has, or a page says something else);
    2: the two records cannot be compared, or `--out` was not written over a record because
    this replay could not run uploads it measured."""
    from readablestem.eval import burden, measure

    before = None
    if args.against is not None:
        try:
            before = json.loads(args.against.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return _error(f"cannot read {args.against}: {exc}")
    measured = _measured(args, runs=1)
    if isinstance(measured, int):
        return measured
    (run,), settings, source = measured[0][:1], measured[1], measured[2]
    metrics = burden.report(run)
    record = measure.record(run, settings, metrics, source=source)
    if dropped := _dropped_uploads(args.out, metrics):
        return _error(
            f"{args.out} not written: {len(dropped)} upload(s) it measured or owes answers for "
            f"could not be replayed here ({', '.join(dropped)}); fetch their files or point "
            "CORPUS_CACHE at a folder that holds them"
        )
    _write_record(args.out, record)
    verdict = (
        None
        if before is None
        else burden.judge(record, before, allowance=args.allowance, same=args.same)
    )
    print(burden.render(record, verdict))
    if not metrics["uploads"]["measured"]:
        return _error("no upload could be measured")
    if verdict is None or verdict.met:
        return 0
    return 1 if verdict.judged else 2


def _cmd_outputs(args: argparse.Namespace) -> int:
    """`eval outputs`: every file a student is given (the page, Word, EPUB, the two Canvas
    files, the Cartridge and the Listen transcript), built from a replay of the corpus under
    the production profile, read and counted (`eval.outputs`). Spends nothing and gates
    nothing. Exit code 0: measured; 2: nothing could be measured."""
    from readablestem.eval import measure, outputs

    measured = _measured(args, runs=1, outputs=True)
    if isinstance(measured, int):
        return measured
    (run,), settings, source = measured[0][:1], measured[1], measured[2]
    metrics = outputs.report(run)
    record = measure.record(run, settings, metrics, source=source)
    _write_record(args.out, record)
    print(outputs.render(record))
    if not metrics["whole"]["uploads"] and not metrics["answers_missing"]["uploads"]:
        return _error("no upload could be measured")
    return 0


def register(group: argparse._SubParsersAction) -> None:
    """Add the `eval` subcommands. Called by cli.main.build_parser."""
    bar = group.add_parser(
        "bar",
        help="hold one number of a report against a bar: only a held-out score under the "
        "production profile can meet one",
    )
    bar.add_argument("report", type=Path, help="a report that records its split and profile")
    bar.add_argument("--measure", required=True, help="a number under metrics (dots go deeper)")
    limit = bar.add_mutually_exclusive_group(required=True)
    limit.add_argument("--at-least", type=float, metavar="X")
    limit.add_argument("--at-most", type=float, metavar="X")
    bar.add_argument("--kind", choices=["release", "goal"], default="release")
    bar.set_defaults(func=_cmd_bar)

    cost = group.add_parser(
        "cost",
        help="dollars a page by page kind and by step, from a replay of the corpus under "
        "the production profile (spends nothing)",
    )
    _add_measure_args(cost, at_once=4)
    cost.set_defaults(func=_cmd_cost)

    speed = group.add_parser(
        "speed",
        help="seconds a page by page kind and by stage, from replays of the corpus under "
        "the production profile, and the bar against an earlier record",
    )
    _add_measure_args(speed, at_once=1)
    speed.add_argument(
        "--runs", type=_positive_int, default=2, help="replays; an upload's fastest counts (2)"
    )
    speed.add_argument("--against", type=Path, help="an earlier record to hold the bar against")
    speed.add_argument(
        "--allowance",
        type=float,
        default=0.10,
        help="how much slower a page kind may be (0.10; 1.0 on a shared runner)",
    )
    speed.set_defaults(func=_cmd_speed)

    burden = group.add_parser(
        "burden",
        help="decisions a page asks of a reviewer, by page kind and by why, from a replay of "
        "the corpus under the production profile, and the bar against an earlier record "
        "(spends nothing)",
    )
    _add_measure_args(burden, at_once=4)
    burden.add_argument("--against", type=Path, help="an earlier record to hold the bar against")
    burden.add_argument(
        "--allowance",
        type=float,
        default=0.0,
        help="how many more decisions a page a page kind may ask for than before (0)",
    )
    burden.add_argument(
        "--same",
        action="store_true",
        help="with --against: every page measured now must say exactly what the record has, "
        "and every upload ask for exactly its decisions, fewer or more (CI's eval gate); an "
        "upload this machine cannot replay is not compared",
    )
    burden.set_defaults(func=_cmd_burden)

    outputs = group.add_parser(
        "outputs",
        help="the files a student is given, built from a replay of the corpus, read and "
        "counted: what is wrong in each, by kind (spends nothing, gates nothing)",
    )
    _add_measure_args(outputs, at_once=4)
    outputs.set_defaults(func=_cmd_outputs)
