"""CLI: `readablestem eval burden`, the report made from a replay of the test corpus
(`eval.measure`). It converts from recorded answers, so it sends nothing and spends nothing.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from readablestem.cli.args import error as _error
from readablestem.cli.args import positive_int as _positive_int


def _kept_source(kept: Any) -> tuple[str, bool]:
    """The state of the source a kept-records file says it was measured on (`--records` writes
    it as `source`). A file with none, or a malformed one, is stamped as made on a tree with
    changes: no commit is known to have made it."""
    source = kept.get("source") if isinstance(kept, dict) else None
    if (
        isinstance(source, list)
        and len(source) == 2
        and isinstance(source[0], str)
        and isinstance(source[1], bool)
    ):
        return source[0], source[1]
    return "unknown", True


def _measured(args: argparse.Namespace) -> tuple[list[Any], Any, tuple[str, bool]] | int:
    """The measured replay to report on: read from `--from`, or made now (`eval.measure`) and
    written to `--records`. Returned with the replay and the settings is the state of the source
    it was measured on, for `measure.record(source=...)`: taken before the first conversion, or,
    for `--from`, the one the kept records carry, so a report made from them is stamped with the
    code that made the decisions, not the checkout of the day."""
    from readablestem.eval import corpus, measure, run_record

    settings = measure.replay_settings(corpus.ANSWERS)
    if args.records_from is not None:
        if not args.records_from.is_file():
            return _error(f"records not found: {args.records_from}")
        try:
            kept = json.loads(args.records_from.read_text(encoding="utf-8"))
            made = [measure.Converted.from_dict(row) for row in kept["runs"][0]]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            return _error(f"cannot read {args.records_from}: {exc}")
        known = {upload.name for upload in measure.every_upload()}
        unknown = sorted({done.upload for done in made} - known)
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

    def said(done: Any) -> None:
        ended = done.error or f"{done.pages} pages, {done.wall_s:.1f} s"
        print(f"{done.upload}: {ended}", file=sys.stderr, flush=True)

    made = measure.run(uploads, at_once=args.at_once, said=said)
    source = run_record.source_at_write(source)
    if args.records is not None:
        args.records.parent.mkdir(parents=True, exist_ok=True)
        kept = {"runs": [[done.as_dict() for done in made]], "source": list(source)}
        args.records.write_text(json.dumps(kept), encoding="utf-8")
    return made, settings, source


def _write_record(path: Path | None, record: dict[str, Any]) -> None:
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")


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
    measured = _measured(args)
    if isinstance(measured, int):
        return measured
    run, settings, source = measured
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


def register(group: argparse._SubParsersAction) -> None:
    """Add the `eval` subcommands. Called by cli.main.build_parser."""
    burden = group.add_parser(
        "burden",
        help="decisions a page asks of a reviewer, by page kind and by why, from a replay of "
        "the corpus under the production profile, and the bar against an earlier record "
        "(spends nothing)",
    )
    burden.add_argument(
        "--only", action="append", metavar="ID", help="a corpus file to measure (repeatable)"
    )
    burden.add_argument(
        "--at-once",
        type=_positive_int,
        default=4,
        help="uploads converted at the same time (default 4)",
    )
    burden.add_argument("--records", type=Path, help="write what was measured, to report again")
    burden.add_argument(
        "--from",
        dest="records_from",
        type=Path,
        help="report on records written by --records and measure nothing",
    )
    burden.add_argument("--out", type=Path, help="write the report as JSON")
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
