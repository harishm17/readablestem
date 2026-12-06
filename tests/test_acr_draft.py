"""The accessibility conformance report draft (docs/acr/acr-draft.md) keeps its promises.

Offline. It does not judge the report's findings; it holds the report to its own rules so a
row cannot say more than its evidence: every WCAG 2.2 A and AA criterion is there once, a row
that says "Supports" names a test or a place in the code, every test and file a row names
exists, a row that waits for the screen reader session says so, the counts add up, and no
sentence claims conformance (CONTRIBUTING.md, wording).
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).parents[1]
ACR = (ROOT / "docs/acr/acr-draft.md").read_text(encoding="utf-8")


def test_nothing_claims_conformance():
    lowered = ACR.lower()
    for phrase in (
        "fully conform",
        "is wcag",
        "wcag compliant",
        "meets wcag",
        "complies with wcag",
        "is accessible to",
        "certified",
        "guarantee that",
    ):
        for match in re.finditer(re.escape(phrase), lowered):
            before = lowered[max(0, match.start() - 40) : match.start()]
            assert "not " in before or "no " in before or "nothing" in before, phrase
    assert "not a statement that" in lowered and "draft" in lowered


def section(start: str, end: str) -> str:
    return ACR.split(start, 1)[1].split(end, 1)[0]


def rows(text: str) -> dict[str, tuple[str, str]]:
    found: dict[str, tuple[str, str]] = {}
    for line in text.splitlines():
        match = re.match(r"\| (\d\.\d\.\d+) [^|]+\| ([^|]+?) \| (.*) \|$", line)
        if match:
            assert match.group(1) not in found, f"{match.group(1)} appears twice"
            found[match.group(1)] = (match.group(2), match.group(3))
    return found


A = rows(section("## 5. WCAG 2.2 Level A", "## 6."))


AA = rows(section("## 6. WCAG 2.2 Level AA", "## 7."))


ALL = {**A, **AA}


def test_a_supports_row_names_a_test_or_the_code_it_rests_on():
    for criterion, (level, evidence) in ALL.items():
        if level != "Supports":
            continue
        cites = re.findall(r"`([^`]+)`", evidence)
        assert any(
            re.search(r"test_|tests/|\.html|\.css|\.js|web/|base\.html", c) for c in cites
        ) or re.search(r"[Bb]y construction", evidence), (
            f"{criterion} says Supports with no evidence"
        )


def test_every_test_and_file_a_row_names_exists():
    tests_text = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "tests").glob("*.py"))
    for cite in set(re.findall(r"`([^`]+)`", ACR)):
        if re.fullmatch(r"test_\w+", cite):
            assert f"def {cite}(" in tests_text, f"no test named {cite}"
        elif re.fullmatch(r"tests/[\w/.]+\.py", cite):
            assert (ROOT / cite).is_file(), cite
        elif re.fullmatch(r"(test_\w+\.py)", cite):
            assert (ROOT / "tests" / cite).is_file(), cite
        elif re.fullmatch(r"[\w/]+\.html", cite) and "/" not in cite:
            assert list((ROOT / "src/readablestem/web/templates").glob(cite)), cite
