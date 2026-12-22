# Older reports and release notes

Finished measurements and old release notes, taken out of the docs in December 2026. Each is in git at
`bfe933e8`, whole and as it was: `git show bfe933e8:docs/<file>`. Registrations, the proof addenda and
some decision records still name these files; this is where to find them. The numbers below were true of
the pipeline they were measured on, not of the current one ([results.md](results.md) has the results).

| File | What it found |
|---|---|
| `changelog-archive.md` | Release notes up to pipeline 0.5.12. Those of 0.5.13 to 0.5.29 are in the old changelog: `git show bfe933e8:CHANGELOG.md` |
| `eval-page-math.md` | The page math pass did not move the primary score on the development sets (0.486 off, 0.482 on); withdrawn and deleted 2026-12-13 ([ADR 0006](decisions/0006-page-math-pass.md)) |
| `eval-parsing-benchmark.md` | The text path, with no model, on a subset of olmOCR-Bench, with the failures by cause. The command is gone |
| `eval-equation-unpaired.md` | What the 164 gold equations are that the scorer paired with nothing. Two causes were built into the document task's pairing |
| `eval-equation-diagnostics.md` | Why math in table cells was missed and why wrong equations were not flagged, from recorded runs, no model |
| `eval-equation-rootcause.md` | The five causes that held back equations on real papers. The fixes shipped; on 15 fresh papers 0.558 became 0.626 |
| `eval-equation-round2.md` | fresh3, 2026-10-23, the third registered set of 15 papers: two more fixes, and the claim to beat both chatbots not met |
| `eval-equation-round3.md` | fresh4, 2026-10-26, 15 papers, 1,600 equations: reading each inline equation with its line, 0.586 to 0.613; the rule for turning it on was met |
| `eval-equation-round5.md` | The page witness on 12 development papers changed no reading; deleted 2026-12-13 |
| `eval-equation-glyph-checks.md` | The replay behind the glyph checks: fewer wrong equations unasked, no more decisions a page |
| `eval-secondary-metrics.md` | The secondary equation scorers, and what they say about the first held-out run |
| `eval-chemistry-round2.md` | A second round of chemistry prompts did not move the score; not shipped |
| `remeasurement-2026-10-21.md` | 0.504 to 0.596 on the same 15 sections, not blind. The result stays in [results.md](results.md#re-measurement-on-the-same-sections-2026-10-21-not-a-blind-result) |
