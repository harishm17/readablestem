"""scripts/eval_guard.py: a model or prompt change needs its eval report."""

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("eval_guard", ROOT / "scripts" / "eval_guard.py")
assert _spec and _spec.loader
guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard)

CONFIG = """
MAIN_MODEL = "gpt-6.1-sol"
ANTHROPIC_MAIN_MODEL = "claude-opus-5-5"  # production
class Settings:
    anthropic_cheap_model: str = ANTHROPIC_CHEAP_MODEL
    claude_check_model: str = "claude-sonnet-5-5"
    page_order_model: str | None = None
    retries: int = 3
"""
PROMPT = "src/readablestem/models/prompts/equation.md"
CFG = "src/readablestem/config.py"
STEP = "src/readablestem/pipeline/equation_step.py"
RECORD = "data/eval/burden-corpus.json"
TRIAGE = "src/readablestem/core/triage.py"
RECONCILE = "src/readablestem/pipeline/image_page_reconcile.py"
TRIAGE_SOURCE = """
REASONS = ("cell_text", "style_mismatch")


def asks(kind, code):
    return code in REASONS
"""
RECONCILE_SOURCE = """
from readablestem.core import triage

BAR = 0.5


def tier(fix):
    return triage.asks_check(fix.kind, fix)
"""
STEP_SOURCE = '''
"""Reads an equation."""
ACCEPT_FROM = 0.80
LOOSE = 3


def _fix(confidence):
    """Accept it or ask."""
    return Status.ACCEPTED if confidence >= ACCEPT_FROM else Status.NEEDS_REVIEW


def _helper(x):
    return x + LOOSE
'''


def test_prompt_change_without_report_fails_and_points_to_docs() -> None:
    code, lines = guard.check([PROMPT], "", "")
    text = "\n".join(lines)
    assert code == 1
    assert "latest-equations.json" in text and "latest-document.json" in text
    assert "How to rerun" in text and "eval-unchanged" in text and "Eval-Unchanged:" in text


def test_a_change_needs_the_report_that_sends_it_and_an_unmapped_one_fails() -> None:
    """The page reader runs only under the production profile: a re-made document report
    (code defaults, reader off) does not measure its prompt. A prompt or model setting no table
    maps is refused with the table to add it to, not passed on the document report."""
    reader = "src/readablestem/models/prompts/page_reader.md"
    code, lines = guard.check([reader, "data/eval/latest-document.json"], "", "")
    assert code == 1 and "data/eval/burden-corpus.json: prompt page_reader.md" in "\n".join(lines)

    new = "src/readablestem/models/prompts/brand_new_step.md"
    code, lines = guard.check([new, "data/eval/latest-document.json"], "", "")
    assert code == 1 and "PROMPT_REPORTS" in "\n".join(lines)
    unmapped = CONFIG.replace("retries", 'decisions_model: str = "x"\n    retries')
    code, lines = guard.check([CFG, "data/eval/latest-document.json"], CONFIG, unmapped)
    assert code == 1 and "MODEL_REPORTS" in "\n".join(lines)


def test_label_waives_with_a_visible_note() -> None:
    code, lines = guard.check([PROMPT], "", "", labels=["bug", "Eval-Unchanged"])
    assert code == 0
    assert "waived by label eval-unchanged" in lines[0]
    assert "latest-equations.json" in "\n".join(lines)


def test_trailer_waives_only_with_a_reason() -> None:
    ok = "Fix typo\n\nbody\n\nEval-Unchanged: whitespace in a comment line of the prompt\n"
    code, lines = guard.check([PROMPT], "", "", commits=[("other", []), (ok, [PROMPT])])
    assert code == 0 and "whitespace in a comment" in lines[0]
    bare = ("x\n\nEval-Unchanged:\n", [PROMPT])
    assert guard.check([PROMPT], "", "", commits=[bare])[0] == 1
    assert (
        guard.check([PROMPT], "", "", labels=["eval"], commits=[("no trailer", [PROMPT])])[0] == 1
    )


def test_a_trailer_waives_only_the_change_it_sits_on() -> None:
    """A trailer written for a report commit ("the record itself") must not waive the prompt
    change of another commit; a trailer on every commit that changes a prompt does."""
    report = "Re-made report\n\nEval-Unchanged: the record itself\n"
    prompt = ("Reword the prompt", [PROMPT])
    changed = [PROMPT, "data/eval/latest-headings.json"]
    code, lines = guard.check(
        changed, "", "", commits=[prompt, (report, ["data/eval/latest-headings.json"])]
    )
    assert code == 1 and "waived" not in "\n".join(lines)

    carried = ("Reword the prompt\n\nEval-Unchanged: a typo outside the text\n", [PROMPT])
    assert guard.check(changed, "", "", commits=[carried, (report, [])])[0] == 0
    assert guard.check(changed, "", "", commits=[carried, prompt])[0] == 1  # one commit has none
    assert guard.check(changed, "", "", labels=["eval-unchanged"], commits=[prompt])[0] == 0


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    _git(tmp_path, "init", "-q", "-b", "main")
    files = (
        (CFG, CONFIG),
        (PROMPT, "ask\n"),
        ("data/eval/latest-equations.json", "{}"),
        (STEP, STEP_SOURCE),
        (RECORD, "{}"),
        (TRIAGE, TRIAGE_SOURCE),
        (RECONCILE, RECONCILE_SOURCE),
    )
    for rel, text in files:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base")
    _git(tmp_path, "switch", "-q", "-c", "topic")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_main_model_constant_change_in_a_real_repository(repo: Path) -> None:
    (repo / CFG).write_text(CONFIG.replace("gpt-6.1-sol", "gpt-6.2-sol"))
    _git(repo, "commit", "-qam", "bump the OpenAI model")
    assert guard.main(["--base", "main"]) == 1


def test_an_acceptance_constant_needs_the_replay_record(repo: Path, capsys) -> None:
    """A rule that decides what is accepted moves no model and no prompt; the guard still
    wants the record of the replay, and a change that is no rule needs nothing."""
    (repo / STEP).write_text(STEP_SOURCE.replace("0.80", "0.75"))
    _git(repo, "commit", "-qam", "accept from 0.75")
    assert guard.main(["--base", "main"]) == 1
    assert "burden-corpus.json: acceptance rule pipeline/equation_step.py: ACCEPT_FROM" in (
        capsys.readouterr().out
    )

    (repo / RECORD).write_text('{"made": "again"}')
    _git(repo, "commit", "-qam", "re-make the record")
    assert guard.main(["--base", "main"]) == 0


def test_a_report_counts_when_it_was_made_with_the_change_that_needs_it(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The guard judges by content, not by the order of the commits: a record committed before
    the rule moved does not count; the rule and its record in one commit do, a comment-only
    commit after them changes nothing (and needs no trailer of the first), a clean merge of
    main (GitHub's `refs/pull/N/merge`) is not a change, and a record made on a branch that
    never had the rule does not count however the two are merged."""
    (repo / RECORD).write_text('{"made": "before"}')
    _git(repo, "commit", "-qam", "the record, made at the old rule")
    (repo / STEP).write_text(STEP_SOURCE.replace("0.80", "0.75"))
    _git(repo, "commit", "-qam", "accept from 0.75")
    assert guard.main(["--base", "main"]) == 1
    assert "made without the change" in capsys.readouterr().out

    (repo / RECORD).write_text('{"made": "after"}')
    _git(repo, "commit", "-qam", "re-make the record")
    assert guard.main(["--base", "main"]) == 0

    _git(repo, "switch", "-q", "-c", "together", "main")
    (repo / STEP).write_text(STEP_SOURCE.replace("0.80", "0.70"))
    (repo / RECORD).write_text('{"made": "with the rule"}')
    _git(repo, "commit", "-qam", "the rule and its record")
    _git(repo, "branch", "together-record")
    (repo / STEP).write_text(STEP_SOURCE.replace("0.80", "0.70") + "# a comment\n")
    _git(repo, "commit", "-qam", "comment\n\nEval-Unchanged: a comment")
    assert guard.main(["--base", "main"]) == 0  # the rule is the same where the record was made

    # main edits another place of the same module; the pull request is read as merged into it
    _git(repo, "switch", "-q", "-c", "side", "main")
    (repo / STEP).write_text(STEP_SOURCE.replace("x + LOOSE", "x + LOOSE + 1"))
    _git(repo, "commit", "-qam", "main edits a helper")
    _git(repo, "switch", "-q", "--detach", "side")
    _git(repo, "merge", "-q", "--no-ff", "-m", "Merge into main", "together-record")
    assert guard.main(["--base", "side"]) == 0

    # the record is made on a branch that has no rule change, the rule on another; merged after
    _git(repo, "switch", "-q", "-c", "record-only", "main")
    (repo / RECORD).write_text('{"made": "without the rule"}')
    _git(repo, "commit", "-qam", "a record at the old rule")
    _git(repo, "switch", "-q", "-c", "rule-only", "main")
    (repo / STEP).write_text(STEP_SOURCE.replace("0.80", "0.60"))
    _git(repo, "commit", "-qam", "the rule")
    _git(repo, "merge", "-q", "--no-ff", "-m", "Merge the record", "record-only")
    assert guard.main(["--base", "main"]) == 1


def test_a_stamped_record_counts_from_the_commit_it_names_and_a_deleted_one_not_at_all(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The record says which commit made it (`provenance`): one made at the old rule and brought
    in after the rule (cherry-pick, copy) does not count, also when that commit is on another
    branch and not an ancestor of the head; a clean stamp of a commit git does not have is not
    counted either (the log and the failure say to push its branch or make it again); a deleted
    one does not count, and a stamp of a tree with changes falls back to the commit that changed
    the record."""

    def stamp(sha: str, clean: bool = True) -> str:
        return json.dumps({"provenance": {"commit": sha, "clean": clean}})

    old = _git(repo, "rev-parse", "HEAD").strip()
    _git(repo, "switch", "-q", "-c", "other", "main")
    (repo / "README").write_text("work on the other branch\n")
    _git(repo, "add", "README")
    _git(repo, "commit", "-qm", "work only the other branch has")
    tip = _git(repo, "rev-parse", "HEAD").strip()
    (repo / RECORD).write_text(stamp(tip))  # made at the old rule, at the other branch's tip
    _git(repo, "commit", "-qam", "a record made at the old rule")
    _git(repo, "switch", "-q", "topic")
    (repo / STEP).write_text(STEP_SOURCE.replace("0.80", "0.75"))
    _git(repo, "commit", "-qam", "accept from 0.75")
    _git(repo, "cherry-pick", "other")
    assert guard.main(["--base", "main"]) == 1
    assert "not an ancestor of head" in capsys.readouterr().out

    rule = _git(repo, "rev-parse", "HEAD~1").strip()
    (repo / RECORD).write_text(stamp(rule))
    _git(repo, "commit", "-qam", "the record made at the rule")
    assert guard.main(["--base", "main"]) == 0
    (repo / RECORD).write_text(stamp(old, clean=False))
    _git(repo, "commit", "-qam", "a stamp of a tree with changes")
    assert guard.main(["--base", "main"]) == 0
    assert "counted from the last commit that changed it" in capsys.readouterr().out
    (repo / RECORD).write_text(stamp("ab" * 20))  # clean, a commit this clone does not have
    _git(repo, "commit", "-qam", "a record whose commit was amended away")
    assert guard.main(["--base", "main"]) == 0  # counted from the commit that brought it in
    assert "is not in this repository: amended, squashed, rebased" in capsys.readouterr().out

    _git(repo, "rm", "-q", RECORD)
    _git(repo, "commit", "-qm", "drop the record")
    assert guard.main(["--base", "main"]) == 1


def test_a_trailer_does_not_waive_a_change_made_inside_a_merge(repo: Path) -> None:
    """A merge commit lists the files its own resolution changes: the prompt rewritten while
    resolving is not waived by the trailer of an earlier commit; a clean merge is nothing."""
    waived = "Whitespace\n\nEval-Unchanged: whitespace only"
    _git(repo, "switch", "-q", "-c", "side", "main")
    (repo / "README").write_text("side\n")
    _git(repo, "add", "README")
    _git(repo, "commit", "-qm", "side change")
    _git(repo, "switch", "-q", "topic")
    (repo / PROMPT).write_text("ask\n\n")
    _git(repo, "commit", "-qam", waived)
    _git(repo, "branch", "evil")

    _git(repo, "merge", "-q", "--no-ff", "-m", "Merge side", "side")
    assert guard.main(["--base", "main"]) == 0  # a clean merge changes nothing of its own

    _git(repo, "switch", "-q", "evil")
    _git(repo, "merge", "-q", "--no-ff", "--no-commit", "side")
    (repo / PROMPT).write_text("ask and answer in LaTeX only\n")
    _git(repo, "add", PROMPT)
    _git(repo, "commit", "-qm", "Merge side")
    assert guard.main(["--base", "main"]) == 1


def test_an_unrelated_module_does_not_block_the_waiver_of_an_inline_prompt(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The trailer on the commit that rewords an inline prompt waives it; a commit that changes
    another module of `pipeline/` (no rule, no text a request reads) neither needs one nor
    blocks it. The module whose text the prompt reads is a trigger too."""
    step = "src/readablestem/pipeline/figure_step.py"
    other = "src/readablestem/pipeline/unrelated.py"
    helper = "src/readablestem/pipeline/figure_texts.py"
    uses = (
        "from readablestem.pipeline import figure_texts\n"
        "def figure_request(alt):\n"
        "    return VisionRequest(instructions=figure_texts.NOTE, context_text=alt)\n"
    )
    for path, text in ((step, uses), (other, "X = 1\n"), (helper, "NOTE = 'Alt text:'\n")):
        (repo / path).write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "before")
    start = _git(repo, "rev-parse", "HEAD").strip()

    (repo / helper).write_text("NOTE = 'Alt text is:'\n")
    _git(repo, "commit", "-qam", "reword\n\nEval-Unchanged: a typo outside the text")
    (repo / other).write_text("X = 2\n")
    _git(repo, "commit", "-qam", "an unrelated change")
    assert guard.main(["--base", start]) == 0
    assert "waived by commit trailer" in capsys.readouterr().out

    (repo / helper).write_text("NOTE = 'Alt text was:'\n")
    _git(repo, "commit", "-qam", "reword again")  # the helper's text, no trailer
    assert guard.main(["--base", start]) == 1


def test_a_prompt_held_in_python_and_the_converter_checks_are_watched(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`verifier.EQUATION_INSTRUCTIONS` is prompt text and `validate.py` decides what is flagged
    though it sets no `Status`: both need their reports; re-wrapping the text needs nothing."""
    verifier = repo / "src/readablestem/models/verifier.py"
    validate = repo / "src/readablestem/pipeline/validate.py"
    words = "Compare the mathematics they express and ignore font, spacing and size. "
    instructions = f'EQUATION_INSTRUCTIONS = ("{words}" "A name written as letters differs.")\n'
    check_source = "def check_mathml(root):\n    return [x for x in root if x == 1]\n"
    verifier.parent.mkdir(parents=True, exist_ok=True)
    verifier.write_text(instructions)
    validate.write_text(check_source)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "the two modules")

    verifier.write_text(
        f'EQUATION_INSTRUCTIONS = ("{words}"\n    "A name written as letters differs."\n)\n'
    )
    validate.write_text("# a comment\n" + check_source.replace("[x ", "[ x "))
    _git(repo, "commit", "-qam", "re-wrapped")
    assert guard.main(["--base", "HEAD~1"]) == 0  # the same text and the same code

    verifier.write_text(instructions.replace("differs", "is different"))
    validate.write_text(check_source.replace("== 1", "== 2"))
    _git(repo, "commit", "-qam", "reworded, and another check")
    assert guard.main(["--base", "HEAD~2"]) == 1
    out = capsys.readouterr().out
    assert "latest-equations.json: inline prompt models/verifier.py: EQUATION_INSTRUCTIONS" in out
    assert "burden-corpus.json: acceptance rule pipeline/validate.py: check_mathml()" in out

    (repo / "data/eval/latest-equations.json").write_text('{"made": "again"}')
    (repo / RECORD).write_text('{"made": "again"}')
    _git(repo, "commit", "-qam", "the reports")
    assert guard.main(["--base", "HEAD~3"]) == 0


def test_the_closed_list_and_a_module_that_asks_it_are_acceptance_rules(repo: Path) -> None:
    """A row of `core/triage.py` moves what a person is asked to decide, and so does a module
    that only calls `triage` for a tier: both need the replay record; a comment in them does not."""
    (repo / TRIAGE).write_text("# a comment\n" + TRIAGE_SOURCE)
    (repo / RECONCILE).write_text(RECONCILE_SOURCE + "\n# only a comment\n")
    _git(repo, "commit", "-qam", "comments")
    assert guard.main(["--base", "main"]) == 0

    (repo / TRIAGE).write_text(TRIAGE_SOURCE.replace('"style_mismatch"', ""))
    _git(repo, "commit", "-qam", "one reason no longer asks")
    assert guard.main(["--base", "main"]) == 1
    (repo / RECORD).write_text('{"made": "again"}')
    _git(repo, "commit", "-qam", "re-make the record")
    assert guard.main(["--base", "main"]) == 0

    (repo / RECONCILE).write_text(RECONCILE_SOURCE.replace("0.5", "0.6"))
    _git(repo, "commit", "-qam", "a bar of a module that asks the list")
    assert guard.main(["--base", "HEAD~1"]) == 1


FALLBACK = "src/readablestem/pipeline/fallback_step.py"
FALLBACK_SOURCE = """
from readablestem.core.types import Status

_OWED_BELOW = 0.9


def _owes_main_reading(fix):
    return fix.confidence < _OWED_BELOW


def transcribe(fix):
    owed = fix.disagrees or _owes_main_reading(fix)
    return Status.NEEDS_REVIEW if owed else Status.ACCEPTED
"""
NOT_EQUATION = "src/readablestem/pipeline/not_equation.py"
ORCHESTRATOR = "src/readablestem/pipeline/run.py"


def test_a_deciding_module_counts_whole_and_watched_modules_are_rules(repo: Path) -> None:
    """A fallback reading's escalation lives in private helpers that set no status: reverting
    it must still need the record, whatever the helper or constant is called. The router of
    "not an equation" boxes counts whole, and so does the orchestrator: an image page's
    fallback flag it passes moves the tier though it sets no status."""
    (repo / FALLBACK).write_text(FALLBACK_SOURCE)
    (repo / NOT_EQUATION).write_text("TIED = 2\n\n\ndef _words(box):\n    return box.words\n")
    (repo / ORCHESTRATOR).write_text(
        "from readablestem.pipeline import image_page\n\n"
        "def _build(read, settings):\n"
        "    return image_page.build(read, fallback=image_page.read_by_fallback(read, settings))\n"
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "the modules")
    _git(repo, "tag", "modules")

    def asks_for_the_record(source: str, path: str) -> bool:
        (repo / path).write_text(source)
        _git(repo, "commit", "-qam", "change")
        asked = guard.main(["--base", "modules"]) == 1
        _git(repo, "reset", "-q", "--hard", "modules")
        return asked

    revert = FALLBACK_SOURCE.replace("fix.disagrees or _owes_main_reading(fix)", "fix.disagrees")
    assert asks_for_the_record(revert, FALLBACK)  # the escalation of a fallback reading, reverted
    assert asks_for_the_record(FALLBACK_SOURCE.replace("0.9", "0.5"), FALLBACK)  # private constant
    assert asks_for_the_record("TIED = 3\n\n\ndef _words(box):\n    return 1\n", NOT_EQUATION)
    run = (repo / ORCHESTRATOR).read_text()
    unflagged = run.replace("image_page.read_by_fallback(read, settings)", "False")
    assert asks_for_the_record(unflagged, ORCHESTRATOR)  # review 100 N3: the flag reverted
    assert not asks_for_the_record("# a note\n" + run, ORCHESTRATOR)


def _moved(repo: Path, files: dict[str, tuple[str, str]], capsys: pytest.CaptureFixture[str]):
    """Commit `files` (path -> (before, after)) as they were, then as changed; the guard's exit
    code and its output for that change."""
    for rel, (before, _) in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(before)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "before", "--allow-empty")
    capsys.readouterr()
    for rel, (_, after) in files.items():
        (repo / rel).write_text(after)
    _git(repo, "commit", "-qam", "after")
    code = guard.main(["--base", "HEAD~1"])
    return code, capsys.readouterr().out


def test_the_conversion_identity_and_the_speech_modules_are_watched(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """What `run._CONVERSION_MODULES` hashes (read from `run.py`, so a module added there is
    watched at once) and the speech modules move what is spoken and accepted though they set no
    `Status`: a changed function or constant needs the replay record; a comment does not."""
    run = 'ANYTHING = 1\n_CONVERSION_MODULES = ("eval/equations.py",)\n'
    code, out = _moved(
        repo,
        {
            "src/readablestem/pipeline/run.py": (run, run),
            "src/readablestem/eval/equations.py": (
                "def normalize(x):\n    return x\n",
                "def normalize(x):\n    return x.strip()\n",
            ),
            "src/readablestem/pipeline/speech_units.py": (
                "UNITS = ('Hz',)\n",
                "UNITS = ('Hz', 'eV')\n",
            ),
            "src/readablestem/eval/judge.py": (
                "def score(x):\n    return x\n",
                "def score(x):\n    return 0\n",
            ),
        },
        capsys,
    )
    assert code == 1
    assert "acceptance rule eval/equations.py: normalize()" in out
    assert "acceptance rule pipeline/speech_units.py: UNITS" in out
    assert "judge.py" not in out  # a scorer the identity does not hash makes no fix
    comment = (
        "def normalize(x):\n    return x.strip()\n",
        "# a note\ndef normalize(x):\n    '''Doc.'''\n    return x.strip()\n",
    )
    assert _moved(repo, {"src/readablestem/eval/equations.py": comment}, capsys)[0] == 0


def test_a_helper_a_deciding_module_imports_is_watched(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = _moved(
        repo,
        {
            STEP: (
                STEP_SOURCE + "\nfrom readablestem.pipeline.shaper import shape\n",
                STEP_SOURCE + "\nfrom readablestem.pipeline.shaper import shape\n",
            ),
            "src/readablestem/pipeline/shaper.py": (
                "def shape(x):\n    return x\n",
                "def shape(x):\n    return x + 1\n",
            ),
            "src/readablestem/pipeline/other.py": (
                "def shape(x):\n    return x\n",
                "def shape(x):\n    return 0\n",
            ),
        },
        capsys,
    )
    assert code == 1 and "acceptance rule pipeline/shaper.py: shape()" in out
    assert "other.py" not in out  # nothing a deciding module imports


def test_the_text_a_request_is_built_from_is_found_by_what_reaches_it(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Nested tuples (`EQUATION_CHOICES`), an f-string and text put together in a function are
    sent to a model, however short; the codes, a log line and a regex beside them are not."""
    verifier = "src/readablestem/models/verifier.py"
    step = "src/readablestem/pipeline/figure_step.py"
    choices = 'CHOICES = (("a", "Same."), ("b", ("A difference", "that matters.")))\nMATCH = "a"\n'
    request = (
        "NOTE = 'Alt text:'\n"
        "def figure_request(alt):\n"
        "    log.info('sending %s', 'one')\n"
        "    return VisionRequest(instructions=NOTE, context_text=f'{NOTE} {alt}' + TAIL)\n"
        "TAIL = ' Done.'\n"
        "CODE = 'figure_flag'\n"
    )
    code, out = _moved(
        repo,
        {
            verifier: (choices, choices.replace("Same.", "The same.")),
            step: (
                request,
                request.replace("'sending %s', 'one'", "'sent'").replace(
                    "figure_flag", "other_flag"
                ),
            ),
        },
        capsys,
    )
    assert code == 1 and "inline prompt models/verifier.py: CHOICES" in out
    assert "figure_request()" not in out and "CODE" not in out  # log text and a code: not sent
    code, out = _moved(repo, {step: (request, request.replace(" Done.", " Finished."))}, capsys)
    assert code == 1 and "latest-figures.json: inline prompt pipeline/figure_step.py: TAIL" in out
    code, out = _moved(repo, {step: (request, request.replace("{alt}", "{alt.strip()}"))}, capsys)
    assert code == 1 and "pipeline/figure_step.py: figure_request()" in out

    # a text taken from another module of the product is followed one step into it
    helper = "src/readablestem/pipeline/figure_texts.py"
    uses = (
        "from readablestem.pipeline import figure_texts\n"
        "def figure_request(alt):\n"
        "    return VisionRequest(instructions=figure_texts.NOTE, context_text=alt)\n"
    )
    code, out = _moved(
        repo,
        {
            helper: ("NOTE = 'Alt text:'\n", "NOTE = 'Alt text is:'\n"),
            step: (uses, uses),
        },
        capsys,
    )
    assert code == 1 and "pipeline/figure_step.py: figure_texts.NOTE" in out

    # a helper that builds the text with `parts.append(...)`, and the number that cuts it
    built = (
        "LIMIT = 600\n"
        "def context(labels):\n"
        "    parts = []\n"
        "    parts.append(f'Labels: {labels[:LIMIT]}')\n"
        "    return ' '.join(parts)\n"
        "def figure_request(labels):\n"
        "    return VisionRequest(instructions='Describe.', context_text=context(labels))\n"
    )
    code, out = _moved(repo, {step: (built, built.replace("600", "4000"))}, capsys)
    assert code == 1 and "latest-figures.json: inline prompt pipeline/figure_step.py: LIMIT" in out

    # the same text with its cut unpacked from a pair and set by key
    built = (
        "LIMIT = 600\n"
        "def context(labels):\n"
        "    cut, _ = LIMIT, 0\n"
        "    parts = {}\n"
        "    parts['labels'] = f'Labels: {labels[:cut]}'\n"
        "    return ' '.join(parts.values())\n"
        "def figure_request(labels):\n"
        "    return VisionRequest(instructions='Describe.', context_text=context(labels))\n"
    )
    code, out = _moved(repo, {step: (built, built.replace("600", "4000"))}, capsys)
    assert code == 1 and "latest-figures.json: inline prompt pipeline/figure_step.py: LIMIT" in out
