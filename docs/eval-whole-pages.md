# Whole pages, as a student gets them (December 2026)

The registered equation test ([eval-equation-fresh5.md](eval-equation-fresh5.md)) scores single
equations. These tests ask another question: does a finished page hold an error that would mislead a
student? The site states the results on `/limits` and `/for-accessibility-offices`
(`web/templates/_whole_pages.html`), and part of them on the home page and the offices summary; change
them together.

The pages are course material we may not publish, so nobody outside can replay these tests. That makes
them weaker evidence than the registered one.

## How a page was graded

- The rules (which pages, how many, what counts, the pass mark) were written down before any page was
  read.
- Each finished page went to graders with a picture of the original: the text with its maths, and what
  a screen reader says. The graders were AI models (Claude Opus 5.6). They did not know which tool made
  a version or what was being tested.
- A **serious** error is one that would mislead a student: a wrong value, sign or word that changes the
  meaning, lost content, or something said that is not there. It counts only when most of the graders
  who looked at that item confirmed it.
- Intervals are exact 95% intervals (Clopper-Pearson).

## Typed course pages: six rounds

Each round took pages the tool had not been tested on. After each round the causes were repaired, so
the rounds are six versions of the tool, not one. The pass mark was at most 2 pages in a round.

| Round | Pages with a confirmed serious error | 95% interval | Pass mark |
|---|---|---|---|
| 1 | 8 of 125 (6.4%) | 2.8% to 12.2% | missed |
| 2 | 4 of 125 (3.2%) | 0.9% to 8.0% | missed |
| 3 | 3 of 125 (2.4%) | 0.5% to 6.9% | missed |
| 4 | 3 of 125 (2.4%) | 0.5% to 6.9% | missed |
| 5 | 4 of 170 (2.4%) | 0.6% to 5.9% | missed |
| 6 | 1 of 170 (0.6%) | 0.01% to 3.2% | met |
| All six | 23 of 840 (2.7%) | 1.7% to 4.1% | |

The last round alone does not show that the rate is under 2%: its interval reaches 3.2%, it came after
five misses, and its pages are other pages of files that an earlier round had drawn from.

**What the tool asked about.** A required decision stood on 2 of the 23 pages' serious errors (8.7%, 1.1% to
28%), so the tool does not point its errors out on typed pages. It asks little: 48 required decisions on 420
pages (0.11 a page; rounds 2, 3 and 5), and any at all on 28 of 590 pages (4.7%; rounds 2, 3, 5 and 6). Few
questions also means few warnings.

## Scanned, photographed and handwritten pages

40 hard pages in the first round (2026-12-24): a serious error was confirmed on 4 (10%, 2.8% to 23.7%).
The pass mark was 6. These pages were not tested again after the repairs, except in the comparison
below. They had 69 required decisions (1.7 a page), on 21 of the pages.

## Against a current chatbot

The chatbot was Claude Opus 5.6, given the PDF and one published sentence that asks for accessible
HTML with MathJax. ReadableSTEM was version 0.5.39 for the whole files. For the single pages it was earlier
builds: the 40 hard pages came from one before five of the rounds of repairs above.
Three graders saw each page in both versions, and three fresh ones checked what they reported.

| | ReadableSTEM | Chatbot |
|---|---|---|
| **85 single pages** (40 hard, 45 typed): pages with a serious error | 5 (5.9%, 1.9% to 13.2%) | 3 (3.5%, 0.7% to 10.0%) |
| Pages with words of its own added (counted afterwards) | 6 (7.1%) | 70 (82.4%) |
| **11 whole files of one course**, 85 pages: pages with a serious error | 4 (4.7%, 1.3% to 11.6%) | 4 (4.7%, 1.3% to 11.6%) |
| Pages with words of its own added | 1 (1.2%, 0.0% to 6.4%) | 46 (54.1%, 43.0% to 65.0%) |
| Cost a page, whole files, list price | $0.058 | $0.049 |

The result written down for both tests is **no clear difference** in serious errors. ReadableSTEM
added far fewer words that are not in the original: headings, captions, step names, hints. Most of
them were graded small.

Two facts about the whole files that a reader needs:

- **They were not new to ReadableSTEM.** They had been in an earlier test, and the faults found in them
  were repaired before this one.
- **3 of its 4 pages were counted in advance.** The rules charged ReadableSTEM with 3 pages that had a serious
  error in that earlier test, whatever the graders would say now. The graders confirmed 1 page this time
  (1.2%, 0.0% to 6.4%); the registered count is 4.

The one error confirmed this time had no required decision on it.

## What this does not show

- Whether students, or people who use a screen reader or braille, read the pages well: none took part.
- Anything about other chatbots, other instructions to a chatbot, or files converted by hand.
- Pages unlike these. The whole files are one course's.
- The graders and the chatbot are models of the same maker.
- The whole files' intervals treat 85 pages as separate. They are 11 files, so those intervals are too
  narrow; the test of the difference was made by file.
- A small difference: with so few serious errors, only a very large one could have been detected.
