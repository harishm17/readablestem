"""`readablestem eval ledger`: one table of how good a release is, and of what is not known.

Each eval reports its own lane on its own set. The ledger is one list of rows (`ROWS`) over
all of them, led by the rows that say what a student meets: how often a whole course
document reaches them with an error nobody was asked about. It measures nothing itself. It
reads the records the evals keep (`<eval>-<set>.json` in `data/eval`: `order`, `burden`,
`outputs`, and `whole`, below), and for every row and every record that feeds it prints the
count, the figure, a bound and a label:

- **held-out**: scored on held-out documents, under the production profile, by this release;
- **development score**: scored on documents the readers were built on, or under settings
  that are not the production profile. It guards against going backward and meets no bar;
- **earlier release**: the record was made by another pipeline version or under another
  profile than the code that prints the ledger. It says nothing of this release;
- **not measured: proof owed**: no record feeds the row. The line says what proof is owed.

**The bound.** A count from a sample allows more than it shows: 0 errors in 237 formulas
still allows about 1.3 in 100. Each figure is printed with a one-sided 95% bound on the side
that matters (the upper one where lower is better): exact for a share (Clopper-Pearson) and
for a rate of events (Poisson), an order statistic for a median. The bound treats pages as
independent. Errors come in clusters by document, so the true bound is wider, and the rows
that count documents are the ones to read for that.

**Two bars** (`eval/split.py`). The goal bar is the figure a lane is built toward, written
in `ROWS`. It is met only when the bound is inside it, not when the figure is; a goal of 0 is
met by a count of 0, and the line still prints what that count allows. The release bar is
the figure of the held-out run it was registered from, kept in `data/eval/ledger-bars.json`
with the set it was measured on (`--register-bars` writes the bars that are missing, and no
bar is ever replaced without being named): a release may not be worse than it, held as
measured, with no bound. A row holds one bar for each held-out set it was registered from,
and a held-out line is judged by the bar of its own set. A reading-order bar is registered
under the current version of the order scorer (`order.VERSION`) and keeps the version it was
registered under: the row is read through that version's figures of the record. A figure of
part of a set (a step stopped early, or uploads set apart) is never registered, and is held
against no bar. Only a held-out line is held against either. Exit code 0: no held-out line is
worse than its release bar; 1: one is, or, with `--for-release`, a row has a release bar on a
set and no held-out figure of this release on that set; 2: refused.

**Refused.** A record that does not say its split, its set's hash, the profile's hash and the
pipeline version is not read around: the run stops and names it.

**The whole-document record** (`whole-<set>.json`) is what the top rows are made of. Its
`metrics` hold one row a document, with no name: `pages`, `silent_errors` (anything wrong in
the student file that carried no required decision), `doubt_false` and `doubt_true` (doubt
flags: a check or a reader disagreed, and the flag was false or true), and `rule_required`
(decisions a rule asks for whatever the readers say, by rule). Beside them, `rule_owners`
(rule -> who shows what the rule catches) and `hand_sample` (`pages` that passed every check
and were read by hand, and how many were found `with_fault`). False flags per true flag is
over doubt flags only; a rule-required decision is printed on its rule's line and nowhere
else in this record. It is written by the run that audits held-out whole documents and
samples the pages it passed, which needs a recording that does not exist yet.

The ledger is also written as a file (`--out`), per release and row: the figures, their
labels, the counts and both bars. Its lanes are named as `web.events.LANES` names them, and
its `release` is spelled as a `decision_outcome` event's, so a page can set production's
numbers of the same release beside a lane's.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import statistics
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from readablestem.eval import measure, run_record, split
from readablestem.ops import profile as run_profile
from readablestem.pipeline.output_audit import OUTPUTS

LEVEL = 0.95
EVALS = ("whole", "burden", "order", "outputs")
BARS_FILE = "ledger-bars.json"

HELD_OUT = "held-out"
DEVELOPMENT = "development score"
OTHER_SETTINGS = "development score (development settings)"
EARLIER = "earlier release"
NOT_MEASURED = "not measured: proof owed"

Unit = Literal["events per 100", "per 100", "%", "median", "ratio"]
# What a record gives a row: (events, units) for a rate, (units with it, units) for a share,
# (false, true) for the ratio, and every unit's value for a median.
Raw = tuple[float, ...]


class Refused(ValueError):
    """The ledger cannot be made from what it was given."""


# ------------------------------------------------------------------------------ the bounds


def _binomial_at_most(k: int, n: int, p: float) -> float:
    """P(X <= k) for X ~ Binomial(n, p)."""
    if p <= 0:
        return 1.0
    if p >= 1:
        return 1.0 if k >= n else 0.0
    logs = (
        math.lgamma(n + 1)
        - math.lgamma(i + 1)
        - math.lgamma(n - i + 1)
        + i * math.log(p)
        + (n - i) * math.log1p(-p)
        for i in range(min(k, n) + 1)
    )
    return min(1.0, sum(math.exp(term) for term in logs))


def _poisson_at_most(k: int, mean: float) -> float:
    """P(X <= k) for X ~ Poisson(mean)."""
    if mean <= 0:
        return 1.0
    logs = (i * math.log(mean) - mean - math.lgamma(i + 1) for i in range(k + 1))
    return min(1.0, sum(math.exp(term) for term in logs))


def _solve(falling: Callable[[float], float], target: float, low: float, high: float) -> float:
    """Where a function that falls from `low` to `high` crosses `target`."""
    for _ in range(80):
        middle = (low + high) / 2
        if falling(middle) > target:
            low = middle
        else:
            high = middle
    return (low + high) / 2


def share_bound(k: int, n: int, *, upper: bool) -> float:
    """The one-sided 95% bound on a share that showed `k` of `n` (Clopper-Pearson)."""
    if upper:
        if k >= n:
            return 1.0
        return _solve(lambda p: _binomial_at_most(k, n, p), 1 - LEVEL, 0.0, 1.0)
    if k <= 0:
        return 0.0
    return _solve(lambda p: _binomial_at_most(k - 1, n, p), LEVEL, 0.0, 1.0)


def rate_bound(events: int, units: int) -> float:
    """The one-sided 95% upper bound on events a unit, from `events` in `units` (Poisson)."""
    high = events + 4 * math.sqrt(events + 1) + 5
    return _solve(lambda mean: _poisson_at_most(events, mean), 1 - LEVEL, 0.0, high) / units


def median_bound(values: Sequence[float], *, upper: bool) -> float | None:
    """The one-sided 95% bound on a median: the nearest order statistic that holds it, or
    None when there are too few values for one (fewer than 5)."""
    ordered = sorted(values)
    n = len(ordered)
    for rank in range(1, n + 1):
        if _binomial_at_most(rank - 1, n, 0.5) >= LEVEL:
            return ordered[rank - 1] if upper else ordered[n - rank]
    return None


# -------------------------------------------------------------------------------- the rows


@dataclass(frozen=True)
class Row:
    key: str
    lane: str
    name: str
    unit: Unit
    of: str  # what is counted over: "pages", "documents"
    better: Literal["lower", "higher"] = "lower"
    goal: float | None = None
    eval: str | None = None  # the eval whose records feed the row; None: none does yet
    read: Callable[[Mapping[str, Any]], Raw | None] | None = None
    owed: str = ""  # what proof is owed while nothing feeds the row


def _documents(metrics: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [row for row in metrics.get("documents", []) if row.get("pages")]


def _silent(metrics: Mapping[str, Any]) -> Raw | None:
    rows = _documents(metrics)
    if not rows:
        return None
    return (sum(row.get("silent_errors", 0) for row in rows), sum(row["pages"] for row in rows))


def _clean(metrics: Mapping[str, Any]) -> Raw | None:
    rows = _documents(metrics)
    return (sum(not row.get("silent_errors", 0) for row in rows), len(rows)) if rows else None


def _flags(metrics: Mapping[str, Any]) -> Raw | None:
    rows = _documents(metrics)
    false = sum(row.get("doubt_false", 0) for row in rows)
    true = sum(row.get("doubt_true", 0) for row in rows)
    return (false, true) if false or true else None


def _hand_sample(metrics: Mapping[str, Any]) -> Raw | None:
    sample = metrics.get("hand_sample") or {}
    return (sample.get("with_fault", 0), sample["pages"]) if sample.get("pages") else None


def _decisions(metrics: Mapping[str, Any]) -> Raw | None:
    values = tuple(float(row["per_page"]) for row in _documents(metrics))
    return values or None


def _student_page(metrics: Mapping[str, Any]) -> Mapping[str, Any]:
    return metrics.get("sources", {}).get("html", {}).get("all", {})


def _pages_not_right(metrics: Mapping[str, Any]) -> Raw | None:
    sums = _student_page(metrics)
    return (sums["pages"] - sums.get("right", 0), sums["pages"]) if sums.get("pages") else None


def _documents_right(metrics: Mapping[str, Any]) -> Raw | None:
    sums = _student_page(metrics)
    if not sums.get("documents"):
        return None
    return (sums.get("documents_right", 0), sums["documents"])


def _furniture(metrics: Mapping[str, Any]) -> Raw | None:
    sums = _student_page(metrics)
    return (sums["pages_with"]["furniture"], sums["pages"]) if sums.get("pages") else None


def _scored_by(metrics: Mapping[str, Any], scorer: int) -> Mapping[str, Any] | None:
    """The figures of an order record scored by version `scorer` of the scorer: the record's
    own, or the same run's under `bar` (`eval.order_report.report`); None when it has neither."""
    if metrics.get("scorer") == scorer:
        return metrics
    bar = metrics.get("bar") or {}
    return bar if bar.get("scorer") == scorer else None


def _wrong_places(output: str) -> Callable[[Mapping[str, Any]], Raw | None]:
    def read(metrics: Mapping[str, Any]) -> Raw | None:
        whole = metrics.get("whole", {})
        if not whole.get("pages") or not whole.get("built", {}).get(output):
            return None
        return (sum(by[output] for by in whole["counts"].values()), whole["pages"])

    return read


def _not_built(metrics: Mapping[str, Any]) -> Raw | None:
    whole = metrics.get("whole", {})
    failed = sum(sum(codes.values()) for codes in whole.get("failed", {}).values())
    files = sum(whole.get("built", {}).values()) + failed
    return (failed, files) if files else None


_HELD_OUT_RUN = "a held-out run under the production profile"

ROWS: tuple[Row, ...] = (
    Row(
        "whole.silent_errors",
        "whole",
        "Silent errors",
        "events per 100",
        "pages",
        goal=1,
        eval="whole",
        read=_silent,
        owed="blind graders reading held-out whole documents against the page pictures, with a "
        "hand-read sample of the pages they passed",
    ),
    Row(
        "whole.documents_clean",
        "whole",
        "Documents with no silent error",
        "%",
        "documents",
        better="higher",
        goal=90,
        eval="whole",
        read=_clean,
        owed="the same run as the row above",
    ),
    Row(
        "whole.decisions",
        "whole",
        "Required decisions a page, the median document",
        "median",
        "documents",
        goal=1,
        eval="burden",
        read=_decisions,
        owed="`eval burden` on a replay of held-out whole documents",
    ),
    Row(
        "whole.false_flags",
        "whole",
        "False flags per true flag, doubt flags only",
        "ratio",
        "flags",
        goal=2,
        eval="whole",
        read=_flags,
        owed="every doubt flag on held-out whole documents judged true or false",
    ),
    Row(
        "whole.hand_sample",
        "whole",
        "Pages that passed every check and had a fault, read by hand",
        "per 100",
        "pages",
        eval="whole",
        read=_hand_sample,
        owed="a seeded sample of at least 40 passed pages, read against the page",
    ),
    Row(
        "pages.not_right",
        "pages",
        "Pages not read right in the student page, by the scorer",
        "per 100",
        "pages",
        eval="order",
        read=_pages_not_right,
        owed="`eval order --for-release` on the held-out layout set, once, when the reader "
        "is ported",
    ),
    Row(
        "pages.documents_right",
        "pages",
        "Documents with every gold page right",
        "%",
        "documents",
        better="higher",
        eval="order",
        read=_documents_right,
        owed="the same run as the row above",
    ),
    Row(
        "pages.furniture",
        "pages",
        "Pages that read a running head, a page number or a stamp aloud",
        "per 100",
        "pages",
        goal=2,
        eval="order",
        read=_furniture,
        owed="the same run as the two rows above",
    ),
    Row(
        "pages.check_flags",
        "pages",
        "Flags of the page check, and verdicts that change between two runs of one input",
        "per 100",
        "pages",
        owed="the page check's shadow recording, run twice on one input",
    ),
    Row(
        "equations.meaning",
        "equations",
        "Formulas whose meaning is wrong, with no flag",
        "per 100",
        "formulas",
        goal=0.2,
        owed=_HELD_OUT_RUN + " scored with meaning labels, on 1,500 or more judged formulas",
    ),
    Row(
        "equations.whole_boxes",
        "equations",
        "Boxes that hold the whole formula",
        "%",
        "boxes",
        better="higher",
        owed="the box rules' eval on held-out papers, one figure a document",
    ),
    Row(
        "equations.in_tables",
        "equations",
        "Formulas inside tables read wrong",
        "per 100",
        "formulas",
        owed=_HELD_OUT_RUN + " that reads the formulas of table cells",
    ),
    Row(
        "text.unreadable",
        "text",
        "Private-use or U+FFFD characters on a page with no flag",
        "events per 100",
        "pages",
        goal=0,
        owed=_HELD_OUT_RUN + " of the text check",
    ),
    Row(
        "text.silent_pages",
        "text",
        "Pages with a text error and no flag",
        "per 100",
        "pages",
        goal=1,
        owed="a new held-out half labeled by hand",
    ),
    Row(
        "scans.words",
        "scans",
        "Words changed on a print page",
        "per 100",
        "words",
        goal=1,
        owed="a new held-out half of scanned pages",
    ),
    Row(
        "tables.wrong_shown",
        "tables",
        "Wrong tables shown with no decision",
        "per 100",
        "shown tables",
        goal=0,
        owed="a held-out sample of 150 found tables, every shown table read by eye",
    ),
    Row(
        "figures.wrong_values",
        "figures",
        "Wrong stated values on vector charts",
        "per 100",
        "values",
        goal=0,
        owed=_HELD_OUT_RUN + " of the figure step; raster and course figures measured first",
    ),
    Row(
        "structures.wrong",
        "structures",
        "Drawn structures wrong with no question",
        "per 100",
        "drawings",
        goal=0,
        owed="a held-out set that includes hand-drawn structures",
    ),
    *(
        Row(
            f"output.{output}",
            "output",
            f"Wrong places in the {output} file",
            "events per 100",
            "pages",
            eval="outputs",
            read=_wrong_places(output),
            owed="`eval outputs` on a replay of held-out whole documents",
        )
        for output in OUTPUTS
    ),
    Row(
        "output.not_built",
        "output",
        "Files that could not be built",
        "per 100",
        "files",
        goal=0,
        eval="outputs",
        read=_not_built,
        owed="the same run as the rows above",
    ),
)

LANES = {
    "whole": "Whole documents",
    "pages": "Pages",
    "equations": "Equations",
    "text": "Text",
    "scans": "Scans",
    "tables": "Tables",
    "figures": "Figures",
    "structures": "Drawn structures",
    "output": "The files a student is given",
}


# ---------------------------------------------------------------------------- one figure


def figure(row: Row, raw: Raw) -> dict[str, Any]:
    """What a row's line says of one record: the figure, its bound and the counts behind it.
    A figure is None when it cannot be stated (flags with no true one among them)."""
    upper = row.better == "lower"
    if row.unit == "median":
        value: float | None = float(statistics.median(raw))
        bound = median_bound(raw, upper=upper)
        counts = f"{len(raw)} {row.of}"
        return {"value": value, "bound": bound, "n": len(raw), "counts": counts}
    k, n = int(raw[0]), int(raw[1])
    if row.unit == "ratio":
        flags = k + n
        value = k / n if n else None
        low = share_bound(n, flags, upper=False)
        bound = (1 - low) / low if low > 0 else None
        return {"value": value, "bound": bound, "k": k, "n": n, "counts": f"{k} false, {n} true"}
    if row.unit == "events per 100":
        bound = 100 * rate_bound(k, n)
        counts = f"{k} in {n} {row.of}"
    else:
        bound = 100 * share_bound(k, n, upper=upper)
        counts = f"{k} of {n} {row.of}"
    return {"value": 100 * k / n, "bound": bound, "k": k, "n": n, "counts": counts}


def release_of(record: Mapping[str, Any]) -> str:
    """A record's release, spelled as a `decision_outcome` event spells it."""
    return f"{record['pipeline_version']}+{record['profile']['sha256'][:12]}"


def _label(record: Mapping[str, Any], release: str) -> str:
    if release_of(record) != release:
        return EARLIER
    if record["profile"].get("name") == run_profile.DEVELOPMENT:
        return OTHER_SETTINGS
    return HELD_OUT if record["split"]["name"] == split.HELD_OUT else DEVELOPMENT


def _within(row: Row, value: float, bar: float) -> bool:
    return value <= bar if row.better == "lower" else value >= bar


def _goal(row: Row, found: Mapping[str, Any]) -> str:
    if row.goal is None:
        return ""
    value, bound = found["value"], found["bound"]
    if value is None:
        return "not shown"
    if not _within(row, value, row.goal):
        return "not met"
    if row.goal == 0 or (bound is not None and _within(row, bound, row.goal)):
        return "met"
    return "not shown"


def _bar_of(bars: Sequence[Mapping[str, Any]], set_sha256: str) -> Mapping[str, Any] | None:
    """The bar of a row on the set whose hash is `set_sha256`, if it has one."""
    return next((bar for bar in bars if bar["set_sha256"] == set_sha256), None)


def _release(
    row: Row,
    found: Mapping[str, Any],
    bars: Sequence[Mapping[str, Any]],
    bar: Mapping[str, Any] | None,
) -> str:
    if not bars:
        return "none yet"
    if bar is None:
        return "not judged: the row has no bar on this set"
    if found["stopped_early"] or found["set_apart"]:
        # The figure is of part of the set, so it is held against no bar.
        return "not judged: part of the set was not measured"
    if found["value"] is None:
        return "worse"
    return "met" if _within(row, found["value"], bar["value"]) else "worse"


# ------------------------------------------------------------------------------ the ledger


def read_records(folder: Path) -> list[tuple[str, str, dict[str, Any]]]:
    """Every kept record the ledger reads in `folder`, as (eval, file name, record). A file
    that is not a stamped record is refused, not skipped."""
    found = []
    for name in EVALS:
        for path in sorted(folder.glob(f"{name}-*.json")):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise Refused(f"cannot read {path.name}: {exc}") from exc
            absent = split.missing(record) if isinstance(record, dict) else ["anything"]
            if absent:
                raise Refused(f"{path.name} does not say {', '.join(absent)}")
            found.append((name, path.name, record))
    return found


def read_bars(path: Path) -> dict[str, list[dict[str, Any]]]:
    """The release bars of `path`, every row's as a list with one bar for each set. The file
    gives a row one bar (the first format, written as it stands) or a list of them."""
    if not path.is_file():
        return {}
    try:
        written = json.loads(path.read_text(encoding="utf-8"))["bars"]
        bars = {
            key: [dict(bar) for bar in (kept if isinstance(kept, list) else [kept])]
            for key, kept in written.items()
        }
        for key, kept in bars.items():
            hashes = [bar["set_sha256"] for bar in kept]
            if len(set(hashes)) != len(hashes):
                raise ValueError(f"{key} has two bars on one set")
        return bars
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise Refused(f"cannot read the release bars in {path.name}: {exc}") from exc


def bars_file(bars: Mapping[str, Sequence[Mapping[str, Any]]]) -> dict[str, Any]:
    """What `read_bars` reads back: a row with one bar is written as that bar, as it was
    before a row could hold one for each set, and a row with more as the list of them."""
    return {
        "bars": {
            key: dict(kept[0]) if len(kept) == 1 else [dict(bar) for bar in kept]
            for key, kept in bars.items()
            if kept
        }
    }


def _rule_lines(file: str, record: Mapping[str, Any], label: str) -> list[dict[str, Any]]:
    metrics = record["metrics"]
    rows = _documents(metrics)
    pages = sum(row["pages"] for row in rows)
    counts: dict[str, int] = {}
    for row in rows:
        for rule, count in (row.get("rule_required") or {}).items():
            counts[rule] = counts.get(rule, 0) + count
    owners = metrics.get("rule_owners") or {}
    return [
        {
            "rule": rule,
            "owner": owners.get(rule, ""),
            "decisions": count,
            "pages": pages,
            "per_100_pages": 100 * count / pages,
            "set": record.get("set") or "corpus",
            "label": label,
            "record": file,
        }
        for rule, count in sorted(counts.items())
    ]


def build(
    records: Sequence[tuple[str, str, Mapping[str, Any]]],
    bars: Mapping[str, Sequence[Mapping[str, Any]]],
    *,
    release: str,
    stamps: Mapping[str, Any],
    scorer: int | None = None,
) -> dict[str, Any]:
    """The ledger of `release`, as plain data: every row with the lines its records give it,
    and the rule-required decisions by rule. `stamps`: what the ledger says about itself.
    A reading-order line is read through the scorer version of its set's bar, or, for a
    bar to be registered, through `scorer`."""
    rows, rules = [], []
    for row in ROWS:
        lines = []
        for name, file, record in records:
            if name != row.eval or row.read is None:
                continue
            metrics = record["metrics"]
            label = _label(record, release)
            scored: dict[str, Any] = {}
            row_bars = bars.get(row.key) or []
            bar = _bar_of(row_bars, record["split"]["set_sha256"])
            if row.eval == "order":
                # A release bar is held to the version of the order scorer it was registered
                # under: a record that holds no figures by that version is not read around.
                if any(kept.get("scorer") is None for kept in row_bars):
                    raise Refused(f"the release bar of {row.key} does not say its scorer version")
                wanted = scorer if scorer is not None else (bar or {}).get("scorer")
                view = metrics if wanted is None else _scored_by(metrics, wanted)
                if view is None:
                    if label == HELD_OUT:
                        for_what = (
                            "a release bar of {key} is to be registered under"
                            if scorer is not None
                            else "the release bar of {key} was registered under"
                        ).format(key=row.key)
                        raise Refused(
                            f"{file} holds no figures by version {wanted} of the order scorer, "
                            f"the version {for_what}"
                        )
                    continue
                metrics, scored = view, {"scorer": view.get("scorer")}
            raw = row.read(metrics)
            if raw is None:
                continue
            found = (
                figure(row, raw)
                | scored
                | {
                    "set": record.get("set") or "corpus",
                    "set_sha256": record["split"]["set_sha256"],
                    "label": label,
                    "release": release_of(record),
                    "record": file,
                    "stopped_early": len(record.get("not_finished") or []),
                    # Uploads the record measured nothing of because they owe recorded answers:
                    # the figure is of the rest of the set, not of the whole set its hash names.
                    "set_apart": len(
                        (record["metrics"].get("uploads") or {}).get("answers_missing") or {}
                    ),
                }
            )
            judged = label == HELD_OUT
            found["goal_bar"] = _goal(row, found) if judged else ""
            found["release_bar"] = _release(row, found, row_bars, bar) if judged else ""
            found["bar"] = bar["value"] if bar else None
            lines.append(found)
        lines.sort(key=lambda line: (line["label"] != HELD_OUT, line["label"], line["set"]))
        rows.append(
            {
                "key": row.key,
                "lane": row.lane,
                "name": row.name,
                "unit": row.unit,
                "better": row.better,
                "goal": row.goal,
                "release_bars": [dict(kept) for kept in bars.get(row.key) or []],
                "owed": row.owed,
                "measured": lines,
            }
        )
    for name, file, record in records:
        if name == "whole":
            rules += _rule_lines(file, record, _label(record, release))
    return {**stamps, "release": release, "level": LEVEL, "rows": rows, "rules": rules}


def failures(ledger: Mapping[str, Any], *, for_release: bool = False) -> list[str]:
    """Why a release fails: each held-out line worse than its release bar and, when the
    ledger is `for_release`, each row with a release bar and no held-out line judged on it."""
    found = []
    for row in ledger["rows"]:
        held = [line for line in row["measured"] if line["label"] == HELD_OUT]
        worse = [line for line in held if line["release_bar"] == "worse"]
        found += [
            f"{row['name']}: {_shown(row, line['value'])} on {line['set']} is worse than the "
            f"release bar of {_shown(row, line['bar'])}"
            for line in worse
        ]
        if not for_release:
            continue
        for bar in row["release_bars"]:
            on_set = [line for line in held if line["set_sha256"] == bar["set_sha256"]]
            if any(line["release_bar"] in ("met", "worse") for line in on_set):
                continue
            partial = any(line["stopped_early"] or line["set_apart"] for line in on_set)
            found.append(
                f"{row['name']}: no held-out figure of this release on its bar's set "
                f"{bar['set']}"
                + (" (a step stopped early or uploads were set apart)" if partial else "")
            )
    return found


def _one_line_a_set(
    key: str, lines: Sequence[dict[str, Any]], left_out: list[str]
) -> list[dict[str, Any]]:
    """The held-out lines a replaced row writes a bar from: one a set. A line of part of a set
    is dropped (and said) when a line of the whole set is there; two lines of the whole set are
    refused, naming both records, because the bar of the set would be whichever came last."""
    chosen: list[dict[str, Any]] = []
    for sha in dict.fromkeys(line["set_sha256"] for line in lines):
        on_set = [line for line in lines if line["set_sha256"] == sha]
        whole = [line for line in on_set if not (line["stopped_early"] or line.get("set_apart"))]
        if len(whole) > 1:
            names = " and ".join(str(line["record"]) for line in whole)
            raise Refused(
                f"{key} on {whole[0]['set']}: two held-out records of the whole set ({names}); "
                "keep one"
            )
        if not whole:
            chosen += on_set[:1]  # all partial: the first is refused or left out as before
            continue
        left_out += [
            f"{key} on {line['set']}: {line['record']} is part of the set and a whole record "
            "is there"
            for line in on_set
            if line not in whole
        ]
        chosen += whole
    return chosen


def register(
    ledger: Mapping[str, Any],
    bars: Mapping[str, Sequence[Mapping[str, Any]]],
    *,
    replace: Sequence[str] = (),
    sets: Sequence[str] = (),
) -> tuple[dict[str, list[dict[str, Any]]], list[str], list[str]]:
    """The release bars with this ledger's held-out figures written in where a row has no
    bar on the figure's set, or is named in `replace`; the keys written, as `row` or
    `row on set` where the row holds bars on more than one; and the figures left out, each
    with why. `sets` limits it to those sets. A figure of part of a set (a step stopped
    early, or uploads set apart) is no baseline and is never written; a row named in
    `replace` that has one is refused. Build the ledger with `scorer=order.VERSION` so that a
    reading-order bar is written under the current version of the scorer."""
    known = {row["key"] for row in ledger["rows"]}
    unknown = sorted(set(replace) - known)
    if unknown:
        raise Refused(f"no such row: {', '.join(unknown)}")
    held_out = {
        line["set"]
        for row in ledger["rows"]
        for line in row["measured"]
        if line["label"] == HELD_OUT
    }
    absent = sorted(set(sets) - held_out)
    if absent:
        raise Refused(f"no held-out figure of this release on set {', '.join(absent)}")
    kept = {key: [dict(bar) for bar in row_bars] for key, row_bars in bars.items()}
    written, left_out = [], []
    for row in ledger["rows"]:
        key = row["key"]
        row_bars = kept.setdefault(key, [])
        lines = [
            line
            for line in row["measured"]
            if line["label"] == HELD_OUT
            and line["value"] is not None
            and (not sets or line["set"] in sets)
        ]
        if key in replace:
            lines = _one_line_a_set(key, lines, left_out)
        for line in lines:
            have = _bar_of(row_bars, line["set_sha256"])
            if have is not None and key not in replace:
                continue
            if line["stopped_early"] or line.get("set_apart"):
                why = f"{key} on {line['set']}: part of the set was not measured"
                if key in replace:
                    raise Refused(f"{why}, so it can be no release bar")
                left_out.append(why)
                continue
            bar = {
                "value": line["value"],
                "set": line["set"],
                "set_sha256": line["set_sha256"],
                "release": line["release"],
                "date": ledger["date"],
                **({"scorer": line["scorer"]} if line.get("scorer") is not None else {}),
            }
            at = next((n for n, b in enumerate(row_bars) if b is have), -1)
            if have is None:
                row_bars.append(bar)
            else:
                row_bars[at] = bar
            written.append(key if len(row_bars) == 1 else f"{key} on {line['set']}")
    return {key: row_bars for key, row_bars in kept.items() if row_bars}, written, left_out


def stamps(settings_stamp: Mapping[str, Any], commit: str) -> dict[str, Any]:
    from readablestem.pipeline.run import PIPELINE_VERSION

    return {
        "date": dt.date.today().isoformat(),
        "pipeline_version": PIPELINE_VERSION,
        "profile": dict(settings_stamp),
        "commit": commit,
        "provenance": run_record.provenance(),
    }


# ------------------------------------------------------------------------------ the print


def _shown(row: Mapping[str, Any], value: float | None) -> str:
    if value is None:
        return "-"
    if row["unit"] == "%":
        return f"{value:.1f}%"
    if row["unit"] in ("median", "ratio"):
        return f"{value:.2f}" if row["unit"] == "median" else f"{value:.1f}"
    return f"{value:.1f} per 100"


def _bar_cell(row: Mapping[str, Any], bar: float | None, said: str) -> str:
    if bar is None:
        return said or "-"
    side = "at most" if row["better"] == "lower" else "at least"
    wanted = "none" if bar == 0 else f"{side} {_shown(row, bar)}"
    return wanted + (f": {said}" if said else "")


def render(ledger: Mapping[str, Any], failed: Sequence[str] = ()) -> str:
    """A ledger as the lines `readablestem eval ledger` prints."""
    lines = [
        f"quality ledger: release {ledger['release']}, commit {ledger['commit']}, {ledger['date']}",
        run_profile.stamp_line(ledger["profile"]),
        "Each figure is printed with its counts and a one-sided 95% bound. Only a held-out "
        "line is held against a bar, and a goal is met only when the bound is inside it.",
    ]
    head = ("row", "set", "figure", "counts", "bound", "label", "release bar", "goal bar")
    owed = []
    for lane, title in LANES.items():
        cells = []
        for row in (row for row in ledger["rows"] if row["lane"] == lane):
            for line in row["measured"]:
                early = f", {line['stopped_early']} steps stopped early"
                apart = f", {line.get('set_apart')} uploads set apart (answers owed)"
                cells.append(
                    (
                        row["name"],
                        line["set"],
                        _shown(row, line["value"]),
                        line["counts"],
                        _shown(row, line["bound"]),
                        line["label"]
                        + (f" ({line['release']})" if line["label"] == EARLIER else "")
                        + (early if line["stopped_early"] else "")
                        + (apart if line.get("set_apart") else ""),
                        _bar_cell(row, line["bar"], line["release_bar"]),
                        _bar_cell(row, row["goal"], line["goal_bar"]),
                    )
                )
            if not row["measured"]:
                cells.append(
                    (
                        row["name"],
                        "-",
                        "-",
                        "-",
                        "-",
                        NOT_MEASURED,
                        "-",
                        _bar_cell(row, row["goal"], ""),
                    )
                )
            if not any(line["label"] == HELD_OUT for line in row["measured"]):
                owed.append(f"- {row['name']}: {row['owed']}.")
        lines += ["", f"{title}:", *measure.table(head, cells)]
    lines += ["", "Rule-required decisions, by rule (in no ratio above):"]
    if ledger["rules"]:
        lines += measure.table(
            ("rule", "set", "decisions", "per 100 pages", "label", "shown by"),
            [
                (
                    rule["rule"],
                    rule["set"],
                    rule["decisions"],
                    f"{rule['per_100_pages']:.1f}",
                    rule["label"],
                    rule["owner"] or "not named",
                )
                for rule in ledger["rules"]
            ],
        )
    else:
        lines.append(NOT_MEASURED + ".")
    lines += ["", "Proof owed, by row with no held-out figure of this release:", *owed]
    if failed:
        lines += ["", "The release FAILS:", *(f"- {why}." for why in failed)]
    else:
        lines += ["", "No held-out figure is worse than its release bar."]
    return "\n".join(lines)
