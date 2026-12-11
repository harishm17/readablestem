"""Build the pages the page reader recorded all the way to the student's HTML, offline ($0).

    env -u ANTHROPIC_API_KEY .venv/bin/python -I scripts/reader_student_replay.py \\
        --answers FILE.jsonl --files DIR --records DIR [--records DIR ...] \\
        [--split DIR] --out DIR

The same inputs as `scripts/reader_build_replay.py` (`--answers` is the copy that already holds
the split record's halves under the product's keys). Each v7 record's page goes through
`pipeline.run.convert_pdf` with the feature on and a `CachedClient` over a copy of the answers
file in `--out`, with the offline fake behind it for every other step, so the page reader's
answer is the recorded one and nothing is sent. The finished student HTML of every page is
written to `--out/html/` (never into the repository).

Counts only go to the terminal: notes by kind and by block, where each went (the student's page
or the reviewer's panel), the medium announcements and `handwritten` runs, the page labels taken
and from which source, the code blocks by form, the unconverted formulas and the pages that
failed. No answer text or page text is printed or logged. It makes no network call and needs no
API key; run it with `-I`.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import pymupdf

from readablestem.config import Settings
from readablestem.core.budget import InMemorySpendGuard, JobBudget
from readablestem.core.types import Element
from readablestem.eval.answers import CachedClient
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import notices as notice_rules
from readablestem.pipeline import page_labels, page_reader, run
from readablestem.pipeline.assemble import MEDIUM_CLASS
from readablestem.pipeline.inline_text import NOTE_AFTER, NOTE_BEFORE
from readablestem.web.reading_chips import slip_notes
from readablestem.web.routes.split import REVIEW_KINDS

MODEL = "claude-sonnet-5-5"


def records_of(folder: Path) -> list[dict[str, Any]]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.json"))]


def figure_counts(fixes: Any, into: Counter[str], costs: list[float] | None = None) -> None:
    """The figure contract's counts over some fixes (numbers only, no text): figures by role,
    those that need something, those whose description is not enough, facts by basis, the
    estimated values still waiting for a reviewer, descriptions with maths and the formulas
    that did not convert."""
    from readablestem.pipeline import figure_details as fd

    for fix in fixes:
        fig = getattr(fix, "figure", None)
        if fig is None:
            continue
        into[f"figures: {fig.role}"] += 1
        into["figures"] += 1
        if fig.crop is not None:  # the close-up call: what became of it, what it cost
            into[f"close-up: {fig.crop.outcome}"] += 1
            into["close-up calls"] += sum(1 for c in fix.calls if not c.shared)
            spent = sum(c.cost_usd for c in fix.calls)
            into["close-up cost usd"] += spent
            if spent and costs is not None:
                costs.append(spent)
            into["close-up picture dpi sent, sum"] += fig.crop.dpi
            into["close-up pictures sent"] += bool(fig.crop.dpi)
        # the reader's own figure: kept beside the shipped one when the call replaced it
        before = fig.first_reading or fig
        into["first readings kept"] += fig.first_reading is not None
        for f in before.facts:
            into[f"facts before the close-up: {f.basis or 'no value'}"] += 1
        into["facts before the close-up"] += len(before.facts)
        into["facts after the close-up"] += len(fig.facts)
        into["figures that need something"] += fig.needs is not None
        into["descriptions not enough"] += not fig.enough
        into["long descriptions"] += bool(fig.long_description)
        into["long descriptions with maths"] += bool(fd.maths_in(fig.long_description))
        into["formulas in descriptions"] += len(fd.maths_in(fig.long_description))
        into["formulas in facts"] += sum(len(fd.maths_in(f.text)) for f in fig.facts)
        into["unconverted formulas"] += fd.unconverted_maths(fig.long_description) + sum(
            fd.unconverted_maths(f.text) for f in fig.facts
        )
        for f in fig.facts:
            into[f"facts: {f.basis or 'no value'}"] += 1
        into["facts with estimated values waiting"] += sum(f.waits for f in fig.facts)
        into["data tables, by basis: " + str(fig.data_basis)] += fig.data_table is not None


def host_of(element: Element) -> str:
    return element.kind.value + ("-code" if element.preformatted else "")


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--answers", type=Path, required=True)
    ap.add_argument("--files", type=Path, required=True)
    ap.add_argument("--records", action="append", type=Path, required=True)
    ap.add_argument("--split", type=Path, default=None)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        model_provider="anthropic",
        feature_page_reader=True,
        page_reader_scans=True,  # the replays read scans too
        feature_image_pages=True,
        page_reader_model=MODEL,
    )
    (args.out / "html").mkdir(parents=True, exist_ok=True)
    (args.out / "result").mkdir(parents=True, exist_ok=True)
    answers = args.out / "answers.jsonl"
    shutil.copyfile(args.answers, answers)
    records = [r for folder in args.records for r in records_of(folder)]
    v7 = [r for r in records if r.get("prompt_sha") == page_reader.PROMPT_SHA10]
    print(f"records with the frozen v7 prompt: {len(v7)}")

    notes: Counter[str] = Counter()
    went: Counter[str] = Counter()
    media: Counter[str] = Counter()
    labels_by: Counter[str] = Counter()
    code: Counter[str] = Counter()
    notices: Counter[str] = Counter()
    reader: Counter[str] = Counter()
    figures: Counter[str] = Counter()
    costs: list[float] = []
    page_checks: Counter[str] = Counter()
    reader_misses = 0
    unconverted = 0
    failed = 0
    hits = misses = raised = 0
    for rec in v7:
        fid, number = rec["key"].split(":")
        index = int(number) - 1
        pdf_bytes = (args.files / f"{fid}.pdf").read_bytes()
        budget = JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=1000)
        fake = FakeVisionClient(budget=budget)
        client = CachedClient(fake, answers, settings)
        try:
            out = run.convert_pdf(
                pdf_bytes, settings=settings, client=client, pages=[index], concurrency=1
            )
        except Exception as exc:  # a page that failed is counted, never printed
            failed += 1
            print(f"{rec['key']}: FAILED {type(exc).__name__}")
            continue
        hits += client.hits
        misses += client.misses
        raised += client.raised_cap
        # a reader or close-up request the answers file lacked would have reached the fake
        reader_misses += sum(
            1 for r in fake.requests if r.step in {"page_reader", "page_reader_figure"}
        )
        result = out.result
        html = result.html
        (args.out / "html" / f"{fid}-p{number}.html").write_text(html, encoding="utf-8")
        (args.out / "result" / f"{fid}-p{number}.json").write_text(
            result.model_dump_json(), encoding="utf-8"
        )
        per_page = result.image_pages.per_page if result.image_pages else []
        unconverted += sum(r.reader.get("unconverted", 0) for r in per_page)
        for r in per_page:
            for key in ("notes_found", "notes_placed", "notes_lost", "reviewer_notes"):
                reader[key] += r.reader.get(key, 0)
        reader["reviewer notes carried in the result"] += sum(
            len(v) for v in result.reader_notes.values()
        )
        if not per_page or any(r.outcome != "converted" for r in per_page):
            failed += 1
            print(f"{rec['key']}: not converted: {[(r.outcome, r.route) for r in per_page]}")
        page_notes: Counter[str] = Counter()
        for e in result.elements:
            for n in e.notes:
                page_notes[f"{n.kind}@{host_of(e)}"] += 1
            if e.code_kind:
                code[e.code_kind] += 1
        by_id = {f.element_id: f for f in result.fixes}
        figure_counts(result.fixes, figures, costs)
        for fix in result.fixes:
            if fix.table is not None:
                for cell in fix.table.grid.cells:
                    for n in cell.notes:
                        page_notes[f"{n.kind}@cell"] += 1
        notes.update(page_notes)
        slips = sum(len(slip_notes(e, by_id[e.id])) for e in result.elements if e.id in by_id)
        for e in result.elements:  # the page-level card lists a slip on every block
            count = len(slip_notes(e, by_id.get(e.id)))
            panel = e.id in by_id and by_id[e.id].kind in REVIEW_KINDS
            reader[
                "slips on the page card, block with a panel"
                if panel
                else "slips on the page card, block with no panel"
            ] += count
        looks = sum(v for k, v in page_notes.items() if k.startswith("look@"))
        shown = html.count(NOTE_BEFORE)
        went["student (look)"] += shown
        went["panel (slip)"] += slips
        went["look notes expected"] += looks
        media["announcements"] += len(re.findall(rf'class="{MEDIUM_CLASS}\b', html))
        media["handwritten runs"] += sum(
            1 for e in result.elements for r in e.runs if r.kind == "handwritten"
        )
        media["handwritten blocks"] += sum(1 for e in result.elements if e.medium == "handwritten")
        media["end handwritten"] += html.count(" end handwritten")
        code["pre in html"] += html.count("<pre")
        code["algorithm in html"] += html.count('class="algorithm"')
        code["end note in html"] += html.count(NOTE_AFTER)
        # the label of the page: from where?
        wanted = [index]
        pdf_only = page_labels.read(pdf_bytes, wanted)
        for page, label in result.page_labels.items():
            labels_by["from the PDF or its margin" if page in pdf_only else "from the reader"] += 1
            del label
        for notice in notice_rules.current(result):
            notices[notice.code] += 1
        for entry in result.page_checks:  # the report-only page checks: counts, never text
            page_checks["pages"] += 1
            page_checks["no text layer"] += entry.no_text_layer
            page_checks["failed"] += entry.failed
            for flag in entry.flags:
                page_checks[flag.kind] += 1
        print(
            f"{rec['key']}: notes={dict(page_notes)} labels={len(result.page_labels)} "
            "checks_errors="
            f"{sum(1 for c in result.html_checks if not c.passed and c.severity == 'error')}"
        )
    print("--")
    print(f"pages failed: {failed} of {len(v7)}; unconverted formulas: {unconverted}")
    print(f"notes by kind and block: {dict(sorted(notes.items()))}")
    print(f"where the notes went: {dict(went)}")
    print(f"reader notes: {dict(sorted(reader.items()))}")
    print(f"figures: {dict(sorted(figures.items()))}")
    print(
        f"close-up cost: n={len(costs)} sum=${sum(costs):.4f} "
        f"per figure={[round(c, 4) for c in costs]}"
    )
    print(f"medium: {dict(media)}")
    print(f"page labels taken: {dict(labels_by)}")
    print(f"code: {dict(code)}")
    print(f"notices: {dict(sorted(notices.items()))}")
    print(f"page checks: {dict(sorted(page_checks.items()))}")
    print(
        f"replay: hits {hits} (under a lower cap {raised}) misses {misses}; "
        f"reader and close-up misses: {reader_misses}"
    )
    unconverted += figures["unconverted formulas"]
    return 0 if failed == 0 and unconverted == 0 and reader_misses == 0 else 1


if __name__ == "__main__":
    pymupdf.TOOLS.mupdf_display_errors(False)
    sys.exit(main())
