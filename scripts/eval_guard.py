"""Fail a pull request that changes a model, a prompt or an acceptance rule without its eval.

    python3 scripts/eval_guard.py --base origin/main [--head HEAD] [--labels-json '["x"]']

Run by `.github/workflows/eval-guard.yml`. The CI eval gate compares the committed
`data/eval/latest-<task>.json` with its baseline, so a change to a model constant or a
prompt cannot fail it by itself: nothing re-measures. This guard closes that hole. A change
is "a model constant" when a setting in `src/readablestem/config.py` that changes what a
model answers (the model ids, and the effort and output-token settings of each step: see
`is_answer_setting`) has another parsed value than on the base; runtime knobs (timeouts,
concurrency, call limits) are not. It is "a prompt" when a `.md` file under
`src/readablestem/models/prompts/` (or a folder in it) is added, changed or removed; a
file only moved without a change of content is not. Either
needs the matching `latest-*.json` reports in the same pull request (`docs/eval.md`, "How
to rerun"), made with the change that needs them, judged by content and not by the order of the
commits. Let R be the commit the report says made it (`made_at`): the `provenance.commit` of a
report or record (the top-level `commit` of a measured record when it has none), when the tree it
was made on had no changes (`clean`) and git has the commit (`git cat-file -e`). R is that commit
whether or not it is an ancestor of the head: in the range, on main before the branch, on another
branch, or on a main commit the branch has not merged. A report with no stamp, a stamp of a
tree with changes, a stamp that is no full sha, or a stamp of a commit this repository does not
have (amended, squashed or rebased away, or on a branch that was never pushed or was deleted or
force-pushed since: `fetch-depth: 0` fetches the branches on GitHub, the tags and the pull
request's ref) falls back to the last commit of the range that changes it, which is the commit
that brought it in; the log says which way each report was judged and why. A report missing at
the head keeps all its reasons. The reasons are worked out again from R to the head, tree to
tree (`git diff R head`, R itself the base, not the merge-base: the same functions,
`reasons_between`), and the report counts as updated when none of the reasons it is needed for
is among them (`updated_reports`), that is when the rule, the prompt text, the
prompt file or the model setting it is needed for is the same in R as at the head. So a report
made after the change counts, one made together with it counts, a comment-only commit after it
changes nothing, a clean merge of main is not a change, and a stamped record made without the
change does not count however it arrived (merge, cherry-pick, copy, revert), as long as the
commit it names is in the clone. Where it is not, the fallback cannot tell an honest record whose
commit was amended, squashed or rebased (which passes, as it should) from one made at the old rule
on a branch that was never pushed and brought in by cherry-pick or copy (which passes too). A
record one resolved by hand in a merge counts from the merge. The stamp
says what code made the numbers only if the writer took it before the run began
(`run_record.source_state`), and checked it again when it wrote the report
(`run_record.source_at_write`): a tree that differs at write time (another commit, or changes it
did not have at the start) is stamped as having changes; a branch switched and switched back, or
an edit undone, during the run is not seen.

A change can also move what a student is given without moving a model or a prompt: a rule
that decides whether a reading is taken as it stands or goes to a person. That is an
acceptance rule, and it needs the run record of the replay (`REPLAY_RECORD`, made
by `readablestem eval burden` from the recorded answers, and from a recorded run when the
replay would leave uploads out; the CI eval gate re-makes it and
fails on a difference). What counts (`rule_changes`) is read from the code, not from a list
of modules or lines: a module of `src/readablestem/pipeline/` or `src/readablestem/source/`
that decides what is accepted, asked or flagged, which is one with a function that sets
`Status.ACCEPTED` or `Status.NEEDS_REVIEW`, makes a `Check` (what is flagged), asks the closed
list of reasons which tier a reading gets (a call of `triage.asks`, `asks_check`, `tier_for`,
`ask_if_checked`, `required` or `add_source`) or routes a "not an equation" box (a call of
`not_equation.*`), counts whole: every module-level constant (an ALL_CAPS name, a leading
underscore included), every function and every method, private ones too, by parsed value. A
helper such as a fallback's `_owes_main_reading` or a step's `transcribe` decides nothing by
what it sets, but a change to it moves what is accepted. The orchestrator `pipeline/run.py`
counts whole too: it passes the arguments that move a tier (an image page's `fallback`) and
decides which earlier answers are used again (`reusable`, `_PageAnswers`), and none of that
sets a status. A module that decides without such a function also counts whole
(`WATCHED_MODULES`): `pipeline/not_equation.py` (which box becomes words or a figure),
`pipeline/validate.py` (the checks of a converted reading) and `pipeline/text_layer_compare.py`
(a reading against the page); so does the closed list itself, `src/readablestem/core/triage.py`
(its rows say which readings ask a person, so a row moved is a rule moved). A setting of
`config.py` with "accept" in its name (the confidence a reading must reach) counts. A module
that decides nothing of this kind, and a comment, a docstring or the formatting of any, is not
a change.

More modules decide, or are spoken, without a function that sets a `Status` (`watched_paths`;
there every function and constant counts, by parsed value, as in `WATCHED_MODULES`):

- the conversion identity: the `eval/` modules `pipeline/run.py` hashes into `code_identity`
  (`_CONVERSION_MODULES`, read from that file, so a module added there is watched at once): the
  converter's normal form, the scorers' symbols, the tree distance;
- the speech modules (`pipeline/speech*.py`): what is spoken;
- the helpers the deciding modules import: a module of `core/` or `pipeline/` that a deciding
  module (above, or one of `WATCHED_MODULES`) imports, one step (what a helper itself imports is
  not followed: the closure is most of the package).

A prompt can also live in Python, and the text a request is built from is found by what reaches
the request, not by how long a string is (`model_texts`): in the modules of `core/`, `models/`,
`pipeline/` and `source/` (the packages `code_identity` hashes), every function that makes a
request (`REQUEST_TYPES`: a `VisionRequest`, a `DecisionRequest`, a `TextPart`, a `Question`, a
`Choice`) and every constant or helper such a function names, all the way down: the strings in
nested tuples and dicts (`verifier.EQUATION_CHOICES`), f-strings and text put together by
`+`, and the numbers that cut it (`LATEX_LIMIT`). In a module of `models/` every module-level
string is one, whatever its length (`EQUATION_INSTRUCTIONS`). Comments, docstrings, line
breaks and the messages of a `raise`, an `assert` or a log call are not text. A change of it
needs the reports of its task (`inline_prompt_reports`: `EQUATION*` the equations report,
`FIGURE*` the figures report, a module `equation*` the equations and document reports, and so
on; any other the document report).

Opt-out for a change that does not alter what a model is asked or which model answers (a
rename, a comment, a typo that is not in the prompt text the model sees): the label
`eval-unchanged` on the pull request (it waives the whole pull request), or a commit trailer
`Eval-Unchanged: <reason>` (the reason is required). A trailer counts only for the change it sits
on: it waives the check only when every commit of the pull request that changes a file that makes
a report necessary (a prompt `.md`, `config.py`, a module whose acceptance rule moved or that
holds a moved inline prompt, the modules whose text that prompt reads: `trigger_files`) carries
one. A merge commit counts for the files its own resolution changes, not for those it merged (a
clean merge lists none, also when main and the pull request edited the same file in different
places: `git log --diff-merges=remerge`, git 2.36 or newer). A commit that changes only reports,
data or docs neither waives nor needs one. The opt-out is printed in the log so a reviewer sees it.

Standard library only. Exit 0: fine or opted out. Exit 1: reports missing.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from pathlib import Path
from typing import NamedTuple

CONFIG = "src/readablestem/config.py"
PROMPTS_DIR = "src/readablestem/models/prompts/"
PIPELINE_DIR = "src/readablestem/pipeline/"
# Where a module that decides a reading's tier lives, and the closed list it asks.
RULE_DIRS = (PIPELINE_DIR, "src/readablestem/source/")
TRIAGE = "src/readablestem/core/triage.py"
# Modules that count whole whatever their functions set: `not_equation` routes a reading to
# another step, `validate` turns the checks of a converted reading into a verdict, and
# `text_layer_compare` compares a reading with the page (numbers, case, letter styles), and the
# orchestrator `run` passes the arguments that move a tier and decides which answers are reused.
WATCHED_MODULES = (
    "src/readablestem/pipeline/run.py",
    "src/readablestem/pipeline/not_equation.py",
    "src/readablestem/pipeline/validate.py",
    "src/readablestem/pipeline/text_layer_compare.py",
)
# The run record of the $0 replay that CI's eval gate re-makes and compares
# (`readablestem eval burden --against data/eval/burden-corpus.json --same`).
REPLAY_RECORD = "burden-corpus.json"
EVAL_DIR = "data/eval/"
OPT_OUT_LABEL = "eval-unchanged"
TRAILER = re.compile(r"^Eval-Unchanged:[ \t]*(\S.*)$", re.IGNORECASE)

# Settings of config.py that change what a model is asked or answers. Everything else with
# "model" in its name (timeouts, retries, concurrency, call limits, fake_models,
# preload_table_models, model_config) is a runtime knob and needs no new report.
ANSWER_SETTINGS = frozenset(
    {
        "main_model",
        "cheap_model",
        "anthropic_main_model",
        "anthropic_cheap_model",
        "decisions_model",
        "claude_check_model",
        "claude_check_effort",
        "page_order_model",
        "image_pages_model",
        "page_reader_model",
        "figure_model_max_edge_px",
    }
)
_ACCEPT_SETTING = re.compile(r"\w*accept\w*")
_DECIDES = frozenset({"ACCEPTED", "NEEDS_REVIEW"})  # the `Status` members that settle a reading
_CONSTANT = re.compile(r"_?[A-Z][A-Z0-9_]*")
# What a module calls on `core.triage` to find which tier a reading gets.
_TIER_CALLS = frozenset(
    {"asks", "asks_check", "tier_for", "ask_if_checked", "required", "add_source"}
)
# Text that lives in Python and is sent to a model (`model_texts`). The packages are the ones
# `pipeline.run.code_identity` hashes; a function that makes one of these is a request builder.
SRC = "src/readablestem/"
MODELS_DIR = "src/readablestem/models/"
RUN_MODULE = "src/readablestem/pipeline/run.py"
SPEECH_MODULES = re.compile(r"src/readablestem/pipeline/speech\w*\.py")
HELPER_DIRS = ("core", "pipeline")  # where a helper of a deciding module is looked for
TEXT_DIRS = ("core", "models", "pipeline", "source")
REQUEST_TYPES = frozenset({"VisionRequest", "DecisionRequest", "TextPart", "Question", "Choice"})
_LOGGING = frozenset({"debug", "info", "warning", "error", "exception", "critical"})
_ANSWER_PATTERNS = (
    re.compile(r"anthropic_effort_\w+"),
    re.compile(r"\w*max_output_tokens\w*"),
    re.compile(r"\w*(thinking|reasoning)\w*"),
)

ANTHROPIC_REPORTS = (
    "latest-equations.json",
    "latest-headings.json",
    "latest-figures.json",
    "latest-document.json",
)
# The page reader (`pipeline/page_reader*.py`) runs only under the production profile, so the
# one committed record that sends its requests is the replay record; the `latest-*` reports are
# made at the code defaults, where it is off.
PAGE_READER_REPORTS = (REPLAY_RECORD,)
# The two records that run the whole pipeline: the document task (code defaults) and the replay
# (production profile). Text every request carries is measured by both.
WHOLE_PIPELINE_REPORTS = ("latest-document.json", REPLAY_RECORD)
# What no table maps: no report is assumed to send it, so the guard refuses the change and says
# which table to add it to (with the report that sends it), instead of passing on a report that
# never sends it.
UNMAPPED = "unmapped: "
# Prompt file (without .md) -> the committed reports that send it. A prompt that is not listed
# fails (`DEFAULT_PROMPT_REPORTS`). Listed nowhere on purpose: `figure_facts`,
# `figure_long_facts`, `figure_exam_facts` and `table_facts` (off in every report and in
# production: whoever turns one on measures it and maps it here).
PROMPT_REPORTS: dict[str, tuple[str, ...]] = {
    "equation": ("latest-equations.json", "latest-document.json"),
    "equation_line": ("latest-equations.json", "latest-document.json"),
    "equation_notation": ("latest-equations.json", "latest-document.json"),
    "equation_file": ("latest-equations.json", "latest-document.json"),
    "check_equation": ("latest-equations.json",),
    "check_equation_file": ("latest-equations.json",),
    "figure": ("latest-figures.json", "latest-document.json"),
    "figure_exam": ("latest-figures.json", "latest-document.json"),
    "figure_long": ("latest-figures.json", "latest-document.json"),
    "check_figure": ("latest-figures.json",),
    "judge_figure": ("latest-figures.json",),
    "judge_long_description": ("latest-figures.json",),
    "table": ("latest-tables-local.json", "latest-document.json"),
    # The scanned and handwritten pages pass is not in the document task's sections (typed
    # PDFs), so its report is the practice-set run of the pass itself (docs/eval-handwriting.md).
    "image_page": ("latest-image-pages.json",),
    "image_page_notation": ("latest-image-pages.json",),
    # The two handwritten-expression readers (`pipeline.image_page_reconcile` reads each crop
    # with one of them): measured with the same practice-set run.
    "math_reader": ("latest-image-pages.json",),
    "math_reader_claude": ("latest-image-pages.json",),
    "page_reader": PAGE_READER_REPORTS,
    "page_reader_figure": PAGE_READER_REPORTS,
    # Page order is always on (`config.page_order_model`), so the document task sends it.
    "page_order": ("latest-document.json",),
}
DEFAULT_PROMPT_REPORTS = (f"{UNMAPPED}PROMPT_REPORTS",)
# Text built in Python: by the start of the constant's name (`verifier.EQUATION_*` is the
# first-pass check of an equation, as `check_equation.md` is for the second), then by a part of
# the module's path, first match (`equation_step.py` builds the equation prompts; the page
# reader's modules come before `figure`, which `page_reader_figures.py` also holds). Any other
# fails (`inline_prompt_reports`).
INLINE_PROMPT_REPORTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("EQUATION", PROMPT_REPORTS["check_equation"]),
    ("FIGURE", PROMPT_REPORTS["check_figure"]),
)
MODULE_REPORTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("pipeline/page_reader", PAGE_READER_REPORTS),
    ("pipeline/page_order", PROMPT_REPORTS["page_order"]),
    # The first-pass and second checks of a reading (`check_equation.md`, `check_figure.md`).
    ("models/verifier", (*PROMPT_REPORTS["check_equation"], *PROMPT_REPORTS["check_figure"])),
    (
        "models/claude_verifier",
        (*PROMPT_REPORTS["check_equation"], *PROMPT_REPORTS["check_figure"]),
    ),
    # What every request carries (the untrusted-data notice, the question format, the client's
    # headers and retries).
    ("models/base", WHOLE_PIPELINE_REPORTS),
    ("models/anthropic_client", WHOLE_PIPELINE_REPORTS),
    ("models/question", WHOLE_PIPELINE_REPORTS),
    ("models/router", WHOLE_PIPELINE_REPORTS),
    # Not sent to a model: the offline fake answers and the price table.
    ("models/__init__", ()),
    ("models/pricing", ()),
    ("equation", PROMPT_REPORTS["equation"]),
    ("figure", PROMPT_REPORTS["figure"]),
    ("table", PROMPT_REPORTS["table"]),
    ("image_page", PROMPT_REPORTS["image_page"]),
    ("math_readers", PROMPT_REPORTS["math_reader"]),
)
# Model constant (name, lower case) -> the reports that record those models. The OpenAI
# pair is recorded by the tables report (a local run, no model); the Claude pair by the
# model tasks. A model setting that is not listed fails (`DEFAULT_MODEL_REPORTS`). Listed
# nowhere on purpose: `decisions_model` (the Decisions API is OpenAI's; no report sends it).
MODEL_REPORTS: dict[str, tuple[str, ...]] = {
    "main_model": ("latest-tables-local.json",),
    "cheap_model": ("latest-tables-local.json",),
    "anthropic_main_model": ANTHROPIC_REPORTS,
    "anthropic_cheap_model": ANTHROPIC_REPORTS,
    "anthropic_effort_main": ANTHROPIC_REPORTS,
    "anthropic_effort_cheap": ANTHROPIC_REPORTS,
    "anthropic_effort_equation": PROMPT_REPORTS["equation"],
    "anthropic_effort_figure": PROMPT_REPORTS["figure"],
    "figure_model_max_edge_px": PROMPT_REPORTS["figure"],
    "claude_check_model": (*PROMPT_REPORTS["check_equation"], *PROMPT_REPORTS["check_figure"]),
    "claude_check_effort": (*PROMPT_REPORTS["check_equation"], *PROMPT_REPORTS["check_figure"]),
    "page_order_model": PROMPT_REPORTS["page_order"],
    "anthropic_effort_page_order": PROMPT_REPORTS["page_order"],
    "page_order_max_output_tokens": PROMPT_REPORTS["page_order"],
    "image_pages_model": ("latest-image-pages.json",),
    "anthropic_effort_image_pages": ("latest-image-pages.json",),
    "page_reader_model": PAGE_READER_REPORTS,
}
DEFAULT_MODEL_REPORTS = (f"{UNMAPPED}MODEL_REPORTS",)


def is_answer_setting(name: str) -> bool:
    """Whether the config name (any case) is a model id or an effort, output-token, thinking
    or reasoning setting."""
    lowered = name.lower()
    return lowered in ANSWER_SETTINGS or any(p.fullmatch(lowered) for p in _ANSWER_PATTERNS)


def is_accept_setting(name: str) -> bool:
    """Whether the config name (any case) is a bar a reading must reach to be accepted."""
    return bool(_ACCEPT_SETTING.fullmatch(name.lower()))


def _value(node: ast.expr) -> str:
    """The parsed value of a right-hand side: `Field(default=x, ...)` is x, so a change of
    a bound or a description is not a change of the value."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Field":
        for keyword in node.keywords:
            if keyword.arg == "default":
                node = keyword.value
                break
    return ast.dump(node)


def model_assignments(
    source: str, wanted: Callable[[str], bool] = is_answer_setting
) -> dict[str, set[str]]:
    """Setting (lower case) that `wanted` names -> every parsed value it is assigned in
    `source`, in the module and in class bodies. Comments, spacing and line breaks do not
    matter (`ast`)."""
    found: dict[str, set[str]] = {}
    scopes: list[Sequence[ast.stmt]] = []
    tree = ast.parse(source)
    scopes.append(tree.body)
    scopes += [n.body for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]
    for body in scopes:
        for node in body:
            if isinstance(node, ast.AnnAssign) and node.value is not None:
                targets = [node.target]
            elif isinstance(node, ast.Assign):
                targets = node.targets
            else:
                continue
            for target in targets:
                if isinstance(target, ast.Name) and wanted(target.id):
                    value = _value(node.value)  # type: ignore[arg-type]
                    found.setdefault(target.id.lower(), set()).add(value)
    return found


def changed_model_names(
    base_source: str, head_source: str, wanted: Callable[[str], bool] = is_answer_setting
) -> list[str]:
    """Names of settings (answer settings, or what `wanted` names) added, removed or given
    another value."""
    before = model_assignments(base_source, wanted)
    after = model_assignments(head_source, wanted)
    return sorted(
        name for name in before.keys() | after.keys() if before.get(name) != after.get(name)
    )


def _decides(node: ast.stmt) -> bool:
    """A function that settles a reading (it sets `Status.ACCEPTED` or `Status.NEEDS_REVIEW`),
    flags one (it makes a `Check`), asks the closed list which tier it gets, or routes a "not an
    equation" box."""
    if not isinstance(node, ast.FunctionDef):
        return False
    for part in ast.walk(node):
        if isinstance(part, ast.Attribute) and part.attr in _DECIDES:
            return True
        if (
            isinstance(part, ast.Call)
            and isinstance(part.func, ast.Name)
            and part.func.id == "Check"
        ):
            return True  # what is flagged
        if (
            isinstance(part, ast.Call)
            and isinstance(part.func, ast.Attribute)
            and part.func.attr in _TIER_CALLS
            and isinstance(part.func.value, ast.Name)
            and part.func.value.id == "triage"
        ):
            return True
        if (
            isinstance(part, ast.Attribute)
            and isinstance(part.value, ast.Name)
            and part.value.id == "not_equation"
        ):
            return True  # the route of a box the main model says is not an equation
    return False


def is_rule_module(path: str) -> bool:
    """A module whose acceptance rules are read (`acceptance_rules`): one of `RULE_DIRS`, or
    the closed list."""
    return path.startswith(RULE_DIRS) or path == TRIAGE


def _functions(tree: ast.Module) -> Iterable[tuple[str, ast.FunctionDef]]:
    """Every function of the module, and every method of its classes, by name."""
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            yield node.name, node
        elif isinstance(node, ast.ClassDef):
            for part in node.body:
                if isinstance(part, ast.FunctionDef):
                    yield f"{node.name}.{part.name}", part


def acceptance_rules(source: str, force: bool = False) -> dict[str, str]:
    """Rule name -> parsed value, for a module that decides whether a reading is accepted,
    asked or flagged (`_decides`): its module-level constants (private ones too) and every
    function and method, private helpers too (a fallback's `_owes_main_reading` sets no status
    and still moves what is accepted). `force`: the module counts although none of its
    functions decides (`WATCHED_MODULES`, the closed list itself and `watched_paths`). A
    function is its arguments and its body without the docstring, so a comment, a docstring
    or the formatting is not a change. Any other module has no rules."""
    tree = ast.parse(source)
    functions = list(_functions(tree))
    if not (force or any(_decides(node) for _, node in functions)):
        return {}
    rules: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and node.value is not None:
            targets = [node.target]
        elif isinstance(node, ast.Assign):
            targets = node.targets
        else:
            continue
        for target in targets:
            if isinstance(target, ast.Name) and _CONSTANT.fullmatch(target.id):
                rules[target.id] = _value(node.value)  # type: ignore[arg-type]
    for name, node in functions:
        body = node.body
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
            body = body[1:]  # the docstring
        rules[f"{name}()"] = ast.dump(node.args) + "".join(ast.dump(part) for part in body)
    return rules


def rule_changes(base_source: str, head_source: str, force: bool = False) -> list[str]:
    """Names of the acceptance rules of a module added, removed or changed."""
    before = acceptance_rules(base_source, force)
    after = acceptance_rules(head_source, force)
    return sorted(
        name for name in before.keys() | after.keys() if before.get(name) != after.get(name)
    )


def _joined(node: ast.AST) -> str | None:
    """The text of a string expression put together in the source (a literal, an f-string, a
    sum of them), or None for anything else. A field of an f-string, or a name added to text, is
    kept as its expression, so another variable in the prompt is a change; how the source breaks
    the text into pieces is not."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts = []
        for part in node.values:
            if isinstance(part, ast.FormattedValue):
                spec = ast.dump(part.format_spec) if part.format_spec else ""
                parts.append("{" + ast.dump(part.value) + str(part.conversion) + spec + "}")
            else:
                parts.append(_joined(part) or "")
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _joined(node.left), _joined(node.right)
        if left is not None and right is not None:
            return left + right
        if left is not None or right is not None:  # text + a name: the name is part of it
            return (left or "{" + ast.dump(node.left) + "}") + (
                right or "{" + ast.dump(node.right) + "}"
            )
    return None


def _children(node: ast.AST) -> list[ast.AST]:
    """The parts of a node that can hold text: a function, class or module without its
    docstring."""
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Module):
        body = node.body
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
            body = body[1:]  # the docstring
        rest = [c for c in ast.iter_child_nodes(node) if c not in node.body]
        return [*rest, *body]
    return list(ast.iter_child_nodes(node))


def _leaves(node: ast.AST, out: list[str], numbers: bool) -> None:
    """The text under `node`, in order (and, with `numbers`, its other literals: a limit that
    cuts the text is part of what is sent). Nothing under a `raise`, an `assert` or a log call."""
    if isinstance(node, ast.Raise | ast.Assert):
        return
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in _LOGGING
    ):
        return
    text = _joined(node)
    if text is not None:
        out.append(text)
        return
    if isinstance(node, ast.Constant):
        if numbers and not isinstance(node.value, str):
            out.append(repr(node.value))
        return
    for child in _children(node):
        if not isinstance(child, ast.expr_context):
            _leaves(child, out, numbers)


def _callee(call: ast.Call) -> str:
    func = call.func
    return func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")


_DATA = (
    ast.Constant,
    ast.JoinedStr,
    ast.FormattedValue,
    ast.BinOp,
    ast.Add,
    ast.Tuple,
    ast.List,
    ast.Dict,
    ast.Set,
    ast.Name,
    ast.Load,
)


# Methods that put a value into the list, set or dict they are called on: text a helper builds
# with `parts.append(f"...")` is a value of `parts` as much as `parts = [...]` is.
_FILLS = frozenset({"append", "extend", "insert", "add", "update", "setdefault"})


def _root(node: ast.AST) -> str | None:
    """The local name a target or a receiver is: `parts` for `parts` and `parts[k]`. An
    attribute (`out.text`, `element.label = ...`) is not followed: a function sets one on a
    parameter after its request is made (`equation_step.transcribe`), and counting that as the
    request's text would name reports nothing changed (review 161)."""
    while isinstance(node, ast.Subscript | ast.Starred):
        node = node.value
    return node.id if isinstance(node, ast.Name) else None


def _targets(target: ast.AST) -> list[ast.AST]:
    """The single targets of an assignment: each name of `a, b = ...` on its own."""
    if isinstance(target, ast.Tuple | ast.List):
        return [t for elt in target.elts for t in _targets(elt)]
    return [target]


def _local_values(function: ast.AST) -> dict[str, list[ast.AST]]:
    """Local name -> the expressions put into it in a function: assigned (`x = ...`,
    `x += ...`, `x[k] = ...` with its key, `a, b = ...`) or added by a method that fills it
    (`x.append(...)`, `_FILLS`)."""
    found: dict[str, list[ast.AST]] = {}
    for node in ast.walk(function):
        if isinstance(node, ast.Assign | ast.AnnAssign | ast.AugAssign) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in (t for each in targets for t in _targets(each)):
                if (name := _root(target)) is None:
                    continue
                found.setdefault(name, []).append(node.value)
                if isinstance(target, ast.Subscript):
                    found[name].append(target.slice)
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in _FILLS
            and (name := _root(node.func.value)) is not None
        ):
            found.setdefault(name, []).extend([*node.args, *(k.value for k in node.keywords)])
    return found


def _flows_into(
    starts: Sequence[ast.AST], local: dict[str, list[ast.AST]], numbers: bool
) -> tuple[str, set[str], set[tuple[str, str]]]:
    """The text under `starts`, and under every local value they name, the module-level names
    they use, and the `name.attribute` reads (`prompts.NOTE`): what reaches a request, not the
    rest of the function."""
    out: list[str] = []
    names: set[str] = set()
    attributes: set[tuple[str, str]] = set()
    work = list(starts)
    followed: set[str] = set()
    while work:
        node = work.pop(0)
        _leaves(node, out, numbers)
        for ref in ast.walk(node):
            if isinstance(ref, ast.Attribute) and isinstance(ref.value, ast.Name):
                attributes.add((ref.value.id, ref.attr))
            if not isinstance(ref, ast.Name):
                continue
            if ref.id in local:
                if ref.id not in followed:
                    followed.add(ref.id)
                    work += local[ref.id]
            else:
                names.add(ref.id)
    return "\x00".join(out), names, attributes


Modules = Callable[[str], str]  # a dotted module name -> its source, "" for one not in `TEXT_DIRS`


def _module_index(tree: ast.Module) -> dict[str, ast.AST]:
    """`NAME` and `name()` -> the value or the function, for the top level of a module."""
    module: dict[str, ast.AST] = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            module[f"{node.name}()"] = node
        elif isinstance(node, ast.AnnAssign | ast.Assign) and node.value is not None:
            targets = [node.target] if isinstance(node, ast.AnnAssign) else node.targets
            for target in targets:
                if isinstance(target, ast.Name):
                    module[target.id] = node.value
    return module


def _import_aliases(tree: ast.Module) -> dict[str, tuple[str, str | None]]:
    """Name bound by an import of the product -> (dotted module, the name taken from it, or
    None for `import m as a`). `from p import m` is (p, m): a module or a name of `p`."""
    found: dict[str, tuple[str, str | None]] = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                found[alias.asname or alias.name] = (node.module, alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    found[alias.asname] = (alias.name, None)
    return found


def _other_module_reads(
    names: set[str],
    attributes: set[tuple[str, str]],
    imports: dict[str, tuple[str, str | None]],
    modules: Modules,
) -> list[tuple[str, str, str]]:
    """(label, dotted module, name) for each constant or helper of another module of the product
    that `names` (`from m import NAME`) and `attributes` (`m.NAME`) read."""
    found = []
    for alias, attribute in sorted(attributes):
        if alias in imports:
            module, taken = imports[alias]
            dotted = module if taken is None else f"{module}.{taken}"
            if modules(dotted):
                found.append((alias, dotted, attribute))
    for name in sorted(names):
        if name in imports:
            module, taken = imports[name]
            if taken is not None and not modules(f"{module}.{taken}") and modules(module):
                found.append((module.rpartition(".")[2], module, taken))
    return found


def _reach(
    module: dict[str, ast.AST],
    pending: list[str],
    prefix: str,
    texts: dict[str, str],
    others: tuple[dict[str, tuple[str, str | None]], Modules] | None,
) -> list[tuple[str, str, str]]:
    """Follow the constants and helpers of one module from `pending`, record the text of each
    under `prefix + name`; the reads of another module (`others`: the imports of this one and
    how to read the product) are returned, not followed."""
    reached: set[str] = set()
    elsewhere: list[tuple[str, str, str]] = []
    while pending:
        name = pending.pop(0)
        if name in reached or prefix + name in texts:
            continue
        reached.add(name)
        node = module[name]
        if name.endswith("()"):
            returned = [n.value for n in ast.walk(node) if isinstance(n, ast.Return) and n.value]
            text, names, attributes = _flows_into(returned, _local_values(node), True)
        else:
            text, names, attributes = _flows_into([node], {}, True)
        if text:
            texts.setdefault(prefix + name, text)
        pending.extend(k for n in sorted(names) for k in (n, f"{n}()") if k in module)
        if others:
            elsewhere += _other_module_reads(names, attributes, *others)
    return elsewhere


def model_texts(
    source: str, in_models: bool = False, modules: Modules | None = None
) -> dict[str, str]:
    """Name -> the text a request is built from, for a module of `TEXT_DIRS`. The roots are
    what a function that makes a request (`REQUEST_TYPES`; in a class or a function too:
    `Class.method()`) puts into it (the request's arguments, and what is assigned to the local
    names they use), and in a `models/` module every module-level string, tuple or dict of them,
    whatever its length. From each root, the module-level constants (`NAME`) it names are
    followed, and the helper functions (`name()`: what they return), so the constants and
    helpers a prompt is put together from count, and the rest of the module does not. A constant
    or helper it takes from another module of the product (`from m import NAME`, `m.name()`;
    `modules` reads one) is followed one step, into that module, as `m.NAME`. Compared by text
    (`_joined`, `_leaves`): a comment, a docstring, the line breaks and a log or an error message
    are not a change."""
    tree = ast.parse(source)
    module = _module_index(tree)
    others = (_import_aliases(tree), modules) if modules else None
    texts: dict[str, str] = {}
    pending: list[str] = []
    elsewhere: list[tuple[str, str, str]] = []

    def record(name: str, text: str, names: set[str], attributes: set[tuple[str, str]]) -> None:
        if text:
            texts.setdefault(name, text)
        pending.extend(k for n in sorted(names) for k in (n, f"{n}()") if k in module)
        if others:
            elsewhere.extend(_other_module_reads(names, attributes, *others))

    def find(body: Sequence[ast.stmt], prefix: str) -> None:
        for node in body:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                calls = [
                    c
                    for c in ast.walk(node)
                    if isinstance(c, ast.Call) and _callee(c) in REQUEST_TYPES
                ]
                if calls:
                    record(
                        f"{prefix}{node.name}()", *_flows_into(calls, _local_values(node), False)
                    )
                find(node.body, f"{prefix}{node.name}.")
            elif isinstance(node, ast.ClassDef):
                find(node.body, f"{prefix}{node.name}.")

    find(tree.body, "")
    if in_models:
        for name, value in module.items():
            if not name.endswith("()") and all(isinstance(n, _DATA) for n in ast.walk(value)):
                record(name, *_flows_into([value], {}, False))
    elsewhere += _reach(module, pending, "", texts, others)
    for label, dotted, name in sorted(set(elsewhere)):
        assert modules is not None
        index = _module_index(ast.parse(modules(dotted)))
        starts = [key for key in (name, f"{name}()") if key in index]
        _reach(index, starts, f"{label}.", texts, None)
    return {name: text for name, text in texts.items() if text}


def inline_prompt_changes(
    base_source: str,
    head_source: str,
    in_models: bool = False,
    base_modules: Modules | None = None,
    head_modules: Modules | None = None,
) -> list[str]:
    """Names of the texts a request is built from, in one module, added, removed or changed
    (the ones it takes from another module of the product too: `model_texts`)."""
    before = model_texts(base_source, in_models, base_modules)
    after = model_texts(head_source, in_models, head_modules)
    return sorted(
        name for name in before.keys() | after.keys() if before.get(name) != after.get(name)
    )


def inline_prompt_reports(where_name: str) -> tuple[str, ...]:
    """The reports that measure a text held in Python, from `module path: name`: by the name
    (`EQUATION_*`), then by the module (`equation_step.py`)."""
    where, _, name = where_name.rpartition(": ")
    for prefix, reports in INLINE_PROMPT_REPORTS:
        if name.startswith(prefix):
            return reports
    for prefix, reports in MODULE_REPORTS:
        if prefix in where:
            return reports
    return (f"{UNMAPPED}MODULE_REPORTS",)


def conversion_modules(run_source: str) -> list[str]:
    """The `eval/` modules `pipeline/run.py` hashes into `code_identity` (`_CONVERSION_MODULES`),
    as paths from the repository root."""
    for node in ast.parse(run_source).body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "_CONVERSION_MODULES" for t in node.targets
        ):
            return [
                SRC + element.value
                for element in getattr(node.value, "elts", [])
                if isinstance(element, ast.Constant) and isinstance(element.value, str)
            ]
    return []


def _imported(
    path: str, source: str, files: Collection[str], dirs: Sequence[str] = HELPER_DIRS
) -> set[str]:
    """The files of `files` that `source` (the file `path`) imports from `dirs` (`HELPER_DIRS`):
    the module, and what `from m import name` names when `name` is a module itself."""
    package = path[len("src/") : path.rindex("/")].replace("/", ".")
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            if node.level:
                parts = package.split(".")[: len(package.split(".")) - (node.level - 1)]
                base = ".".join([*parts, *([node.module] if node.module else [])])
            else:
                base = node.module or ""
            names = [base, *(f"{base}.{alias.name}" for alias in node.names)]
        elif isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        else:
            continue
        for name in names:
            stem = "src/" + name.replace(".", "/")
            found |= {f for f in (f"{stem}.py", f"{stem}/__init__.py") if f in files}
    return {f for f in found if f.startswith(tuple(f"{SRC}{d}/" for d in dirs))}


def watched_paths(files: Sequence[str], read: Callable[[str], str]) -> set[str]:
    """The modules whose every function and constant is a rule, beyond `WATCHED_MODULES`: the
    conversion identity, the speech modules, and the helpers the deciding modules import (module
    docstring). `files` lists the repository, `read` gives a file's text."""
    known = set(files)
    watched = {f for f in conversion_modules(read(RUN_MODULE) if RUN_MODULE in known else "")}
    watched |= {f for f in files if SPEECH_MODULES.fullmatch(f)}
    for path in sorted(known):
        if not (path.endswith(".py") and is_rule_module(path)):
            continue
        source = read(path)
        if acceptance_rules(source, force=path == TRIAGE or path in WATCHED_MODULES):
            watched |= _imported(path, source, known)
    return {f for f in watched if f in known}


def _in_text_dirs(path: str) -> bool:
    return path.endswith(".py") and path.startswith(tuple(f"{SRC}{d}/" for d in TEXT_DIRS))


def text_modules_to_read(
    changed: Iterable[str], files: Sequence[str], read: Callable[[str], str]
) -> list[str]:
    """The modules of `TEXT_DIRS` whose request texts may have moved: the ones changed, and the
    ones that import a changed one (a request built from a helper in another module)."""
    moved = {path for path in changed if _in_text_dirs(path)}
    known = set(files)
    found = set(moved)
    for path in sorted(known):
        if (
            moved
            and path not in moved
            and _in_text_dirs(path)
            and _imported(path, read(path), known, TEXT_DIRS) & moved
        ):
            found.add(path)
    return sorted(found)


def _module_reader(ref: str, files: Sequence[str]) -> Modules:
    """Read a module of `TEXT_DIRS` of the product, from its dotted name, at `ref`."""
    known = set(files)

    def read(dotted: str) -> str:
        stem = "src/" + dotted.replace(".", "/")
        for path in (f"{stem}.py", f"{stem}/__init__.py"):
            if path in known and _in_text_dirs(path):
                return _show(ref, path)
        return ""

    return read


def prompt_name(path: str) -> str | None:
    """`equation` for `src/readablestem/models/prompts/equation.md` (also in a subfolder),
    else None."""
    if not path.startswith(PROMPTS_DIR) or not path.endswith(".md"):
        return None
    rest = path[len(PROMPTS_DIR) : -len(".md")]
    return rest.rsplit("/", 1)[-1] or None  # a file in a subfolder counts by its own name


class Reason(NamedTuple):
    """Why a report is needed: the words for the log, and the files the reason comes from (the
    prompt, `config.py`, the module whose rule or inline prompt moved, the modules whose text it
    reads). The waiver by trailer (`trigger_files`) looks at the files; `updated_reports` at
    the text, to tell whether the same reason is still there after the report was made."""

    text: str
    files: frozenset[str]


def _module_path(where: str) -> str:
    """`pipeline/page_labels.py` (as `where: name` has it) -> the path from the repository root."""
    return where if where.startswith(SRC) else SRC + where


def required_reports(
    changed_files: Iterable[str],
    config_names_changed: Sequence[str],
    rules_changed: Sequence[str] = (),
    inline_changed: Sequence[str] = (),
    inline_sources: Mapping[str, Collection[str]] | None = None,
) -> dict[str, list[Reason]]:
    """Report file name -> the reasons it must change, for this change set. `rules_changed`
    names the acceptance rules the change moves (`rule_changes`), each as `where: name`;
    `inline_changed` the prompts the code holds itself (`inline_prompt_changes`), the same way,
    and `inline_sources` the changed modules whose text such a prompt reads (`text_sources`),
    by that name. The one place that ties a reason to its files."""
    needed: dict[str, list[Reason]] = {}
    for rule in rules_changed:
        files = frozenset({_module_path(rule.partition(": ")[0])})
        needed.setdefault(REPLAY_RECORD, []).append(
            Reason(f"acceptance rule {rule} changed", files)
        )
    for where_name in inline_changed:
        files = frozenset(
            {
                _module_path(where_name.partition(": ")[0]),
                *(inline_sources or {}).get(where_name, ()),
            }
        )
        for report in inline_prompt_reports(where_name):
            needed.setdefault(report, []).append(
                Reason(f"inline prompt {where_name} changed", files)
            )
    for path in sorted(set(changed_files)):
        name = prompt_name(path)
        if name is None:
            continue
        for report in PROMPT_REPORTS.get(name, DEFAULT_PROMPT_REPORTS):
            needed.setdefault(report, []).append(
                Reason(f"prompt {name}.md changed", frozenset({path}))
            )
    for name in config_names_changed:
        for report in MODEL_REPORTS.get(name, DEFAULT_MODEL_REPORTS):
            needed.setdefault(report, []).append(
                Reason(f"{CONFIG}: {name} changed", frozenset({CONFIG}))
            )
    return needed


def updated_reports(
    needed: Mapping[str, Sequence[Reason]],
    changed_files: Iterable[str],
    still_needed: Mapping[str, Collection[str]] | None = None,
) -> set[str]:
    """The reports of `needed` that the change updates: the report differs from the base and the
    change it is needed for is no longer there after the commit that made it. `still_needed` gives
    for each report the texts of the reasons that `reasons_between(R, head)` still finds, R being
    the commit the report names, or the last one that changes it (`made_at`); the report counts
    when none of its reasons is among them. With none given (a caller that has only the changed
    files), a changed report counts."""
    changed = set(changed_files)
    return {
        report
        for report, reasons in needed.items()
        if f"{EVAL_DIR}{report}" in changed
        and (
            still_needed is None
            or not {reason.text for reason in reasons} & set(still_needed.get(report, ()))
        )
    }


def trailer_reason(message: str) -> str | None:
    """The reason of the `Eval-Unchanged: <reason>` trailer in one commit message, or None.
    A trailer sits in the last paragraph, after the subject and a body or blank line."""
    paragraphs = [p for p in re.split(r"\n\s*\n", message.strip()) if p.strip()]
    if len(paragraphs) < 2:
        return None
    for line in paragraphs[-1].splitlines():
        found = TRAILER.match(line.strip())
        if found:
            return found.group(1).strip()
    return None


def trigger_files(needed: Mapping[str, Sequence[Reason]], changed_files: Iterable[str]) -> set[str]:
    """The changed files that make a report necessary: the files behind the reasons of `needed`
    (`required_reports`): a prompt `.md`, `config.py` when a model or acceptance setting moved,
    a module whose rule moved or that holds a moved inline prompt, and the modules whose text
    that prompt reads. A commit that changes only reports, data or docs touches none."""
    behind = {path for reasons in needed.values() for reason in reasons for path in reason.files}
    return behind & set(changed_files)


def opt_out(
    labels: Iterable[str],
    commits: Iterable[tuple[str, Collection[str]]],
    triggers: Collection[str],
) -> str | None:
    """Why the check is waived (the label, or the trailers' reasons), or None.

    The label waives the whole pull request. A trailer counts only for the change it sits on:
    every commit that changes a file of `triggers` (`trigger_files`) must carry one, and a
    commit that changes none of them neither waives nor needs one. `commits` holds each
    commit's message and the files it changes."""
    if any(label.strip().lower() == OPT_OUT_LABEL for label in labels):
        return f"label {OPT_OUT_LABEL}"
    reasons: list[str] = []
    for message, files in commits:
        if not set(files) & set(triggers):
            continue
        reason = trailer_reason(message)
        if reason is None:
            return None
        if reason not in reasons:
            reasons.append(reason)
    if not reasons:
        return None
    return "commit trailer Eval-Unchanged on every commit that changes it: " + "; ".join(reasons)


def needed_reports(
    changed_files: Sequence[str],
    base_config: str,
    head_config: str,
    rules_changed: Sequence[str] = (),
    inline_changed: Sequence[str] = (),
    inline_sources: Mapping[str, Collection[str]] | None = None,
) -> dict[str, list[Reason]]:
    """The reports a change needs, with their reasons: the acceptance rules and inline prompts
    the caller read from the two versions of the code, and what `changed_files` and the two
    versions of `config.py` say (`required_reports`). The one place the reasons come from, for
    the pull request and for what is left of it after a report was made."""
    names = changed_model_names(base_config, head_config) if CONFIG in changed_files else []
    if CONFIG in changed_files:
        names_rules = changed_model_names(base_config, head_config, is_accept_setting)
        rules_changed = [*rules_changed, *(f"{CONFIG}: {name}" for name in names_rules)]
    return required_reports(changed_files, names, rules_changed, inline_changed, inline_sources)


def check(
    changed_files: Sequence[str],
    base_config: str,
    head_config: str,
    labels: Iterable[str] = (),
    commits: Iterable[tuple[str, Collection[str]]] = (),
    rules_changed: Sequence[str] = (),
    inline_changed: Sequence[str] = (),
    inline_sources: Mapping[str, Collection[str]] | None = None,
    still_needed: Mapping[str, Collection[str]] | None = None,
) -> tuple[int, list[str]]:
    """(exit code, lines to print). `rules_changed`: the acceptance rules of the pipeline the
    change moves, each as `where: name`; `inline_changed`: the prompts held in a `models/`
    module that it rewords, the same way; the caller reads both from the two versions of each
    changed module (`main`), and `inline_sources` the modules whose text those read. `commits`:
    each commit of the pull request as (message, files it changes), for the trailers (`opt_out`).
    `still_needed`: for each changed report, the reasons that are still there after the commit
    that made it (`updated_reports`)."""
    needed = needed_reports(
        changed_files, base_config, head_config, rules_changed, inline_changed, inline_sources
    )
    commits = list(commits)
    if not needed:
        return 0, [
            "eval guard: no model constant, prompt or acceptance rule changed; nothing to check"
        ]
    updated = updated_reports(needed, changed_files, still_needed)
    missing = {report: why for report, why in needed.items() if report not in updated}
    made = {f[len(EVAL_DIR) :] for f in changed_files if f.startswith(EVAL_DIR)}
    if not missing:
        return 0, ["eval guard: every report this change needs is updated: " + ", ".join(needed)]

    def describe(report: str, why: Sequence[Reason]) -> str:
        text = ", ".join(reason.text for reason in why)
        if report.startswith(UNMAPPED):
            table = report.removeprefix(UNMAPPED)
            return (
                f"  no report is mapped to it: {text}. Add it to {table} in scripts/eval_guard.py "
                "with the report(s) that send it, then update those"
            )
        before = ""
        if report in made:
            before = " (the report was made without the change that needs it)"
        return f"  {EVAL_DIR}{report}: {text}{before}"

    waiver = opt_out(labels, commits, trigger_files(needed, changed_files))
    if waiver:
        lines = [f"eval guard: waived by {waiver}", "reports not updated:"]
        lines += [describe(report, why) for report, why in missing.items()]
        return 0, lines
    lines = [
        "eval guard: this change alters a model, a prompt or an acceptance rule but not its "
        "eval report(s):"
    ]
    lines += [describe(report, why) for report, why in sorted(missing.items())]
    lines += [
        "",
        "Re-run the task(s), promote the report `--as latest` and commit it with the change, or",
        "after it (a report made without the change, before it or on a branch that lacks it, does",
        "not count):",
        'docs/eval.md, section "How to rerun" (`readablestem eval pipeline`, then',
        "`readablestem eval promote ... --as latest`).",
        "For an acceptance rule, re-make the replay record "
        f'{EVAL_DIR}{REPLAY_RECORD} (docs/eval.md, "The replay record":',
        "`readablestem eval burden --out ...`) and read what it says it left out. A change that",
        "asks the model something new (a reading the main model now owes, a route for a box)",
        "leaves each upload that asks it out of the count (`uploads.not_recorded`): measuring",
        "it needs a recorded run that holds those answers, so a re-make at no cost is not enough.",
        "",
        "If the change does not alter what a model is asked, which model answers or what a",
        f"rule accepts (a rename, a comment), add the label `{OPT_OUT_LABEL}` to the pull",
        "request, or a commit trailer `Eval-Unchanged: <reason>` on every commit that changes a",
        "file that needs a report (a trailer waives only the commit it sits on). Both are",
        'documented in docs/eval.md, "Eval guard".',
    ]
    return 1, lines


def _git(*args: str, cwd: Path | None = None) -> str:
    done = subprocess.run(["git", *args], capture_output=True, text=True, check=False, cwd=cwd)
    if done.returncode != 0:
        raise SystemExit(f"error: git {' '.join(args)}: {done.stderr.strip()}")
    return done.stdout


def _show(ref: str, path: str) -> str:
    done = subprocess.run(
        ["git", "show", f"{ref}:{path}"], capture_output=True, text=True, check=False
    )
    return done.stdout if done.returncode == 0 else ""


def changed_files(
    base: str, head: str, cwd: Path | None = None, *, tree_to_tree: bool = False
) -> tuple[list[str], str]:
    """(the paths the pull request changes since it branched from `base`, the path the base
    had `config.py` under). A file moved with its content unchanged (a rename of the package
    folder) is not a change of that file; `git diff -M` tells. `tree_to_tree`: `base` itself is
    the start (`git diff base head`), not the commit where `head` branched from it."""
    files: list[str] = []
    config_path = CONFIG
    dots = ".." if tree_to_tree else "..."
    for line in _git("diff", "--name-status", "-M", f"{base}{dots}{head}", cwd=cwd).splitlines():
        status, *paths = line.split("\t")
        if status.startswith("R"):
            if paths[1] == CONFIG:
                config_path = paths[0]
            if status == "R100":
                continue
            files.append(paths[1])
        else:
            files.append(paths[-1])
    return files, config_path


def commits_with_files(
    base: str, head: str, cwd: Path | None = None
) -> list[tuple[str, list[str]]]:
    """Each commit of `base..head` as (its message, the files it changes), for the trailers
    (`opt_out`), from one `git log`. A merge commit lists the files its own resolution changes
    (`--diff-merges=remerge`: how the merge differs from the one git makes by itself, git 2.36
    or newer), not the files of the commits it merged, which are in the range. A clean merge
    lists none, also when main and the pull request edited the same file in different places
    (`dense-combined` listed that file)."""
    out = _git(
        "-c",
        "core.quotepath=off",
        "log",
        "--diff-merges=remerge",
        "--no-renames",
        "--name-only",
        "--format=%x1e%B%x1f",
        f"{base}..{head}",
        cwd=cwd,
    )
    commits = []
    for chunk in out.split("\x1e")[1:]:
        message, _, names = chunk.partition("\x1f")
        commits.append((message, [line for line in names.splitlines() if line]))
    return commits


def text_sources(
    inline_changed: Iterable[str],
    changed: Collection[str],
    files: Collection[str],
    read: Callable[[str, str], str],
    refs: Sequence[str],
) -> dict[str, set[str]]:
    """For each changed inline prompt `where: label.NAME` (the text of another module, followed
    one step: `model_texts`), the changed modules of `TEXT_DIRS` that `where` imports as `label`
    (an alias, or the module's own name), at any of `refs` (the base and the head: an import may
    be the change). A prompt of `where` itself (`NAME`) reads no other module. The files behind
    the reason beside `where`, so one unrelated changed module is none of them."""
    known = set(files) | set(changed)
    found: dict[str, set[str]] = {}
    for entry in inline_changed:
        where, _, name = entry.partition(": ")
        label, dot, _ = name.partition(".")
        if not dot:
            continue
        dotted: set[str] = set()
        for ref in refs:
            source = read(ref, _module_path(where))
            for alias, (module, taken) in (
                _import_aliases(ast.parse(source)) if source else {}
            ).items():
                if alias == label:
                    dotted.add(module if taken is None else f"{module}.{taken}")
                if taken is not None and module.rpartition(".")[2] == label:
                    dotted.add(module)
        stems = ["src/" + d.replace(".", "/") for d in dotted]
        paths = {f for stem in stems for f in (f"{stem}.py", f"{stem}/__init__.py") if f in known}
        found[entry] = {path for path in paths if path in changed and _in_text_dirs(path)}
    return found


class Change(NamedTuple):
    """What a range changes, as `check` takes it: the changed files, `config.py` at the base and
    at the head, the acceptance rules and inline prompts that moved, and the modules whose text
    those read."""

    files: list[str]
    base_config: str
    head_config: str
    rules: list[str]
    inline: list[str]
    sources: dict[str, set[str]]


def read_change(
    base_ref: str,
    head: str,
    files: Sequence[str],
    watched: Collection[str],
    *,
    tree_to_tree: bool = False,
) -> Change:
    """What the range from where `head` branched off `base_ref` changes; with `tree_to_tree`,
    what `head` has that the commit `base_ref` itself lacks, which need not be an ancestor of
    `head`. `files` lists the product at `head`, `watched` the modules whose every function
    counts (`watched_paths`). The one reader of the two versions of the code: the pull request,
    and the change from the commit that made a report (`reasons_between`)."""
    changed, config_path = changed_files(base_ref, head, tree_to_tree=tree_to_tree)
    base = base_ref if tree_to_tree else _git("merge-base", base_ref, head).strip()
    rules = [
        f"{path.removeprefix(SRC)}: {name}"
        for path in sorted(set(changed))
        if path.endswith(".py") and (is_rule_module(path) or path in watched)
        for name in rule_changes(
            _show(base, path),
            _show(head, path),
            force=path == TRIAGE or path in WATCHED_MODULES or path in watched,
        )
    ]
    inline = [
        f"{path.removeprefix(SRC)}: {name}"
        for path in text_modules_to_read(changed, files, lambda p: _show(head, p))
        for name in inline_prompt_changes(
            _show(base, path),
            _show(head, path),
            path.startswith(MODELS_DIR),
            _module_reader(base, files),
            _module_reader(head, files),
        )
    ]
    sources = text_sources(inline, changed, files, _show, (base, head))
    return Change(changed, _show(base, config_path), _show(head, CONFIG), rules, inline, sources)


def reasons_between(
    base_ref: str, head: str, files: Sequence[str], watched: Collection[str]
) -> dict[str, list[Reason]]:
    """The reports that the change from the commit `base_ref` to `head` needs, with their
    reasons, read tree to tree: `base_ref` need not be an ancestor of `head` (a report made on
    another branch). For an ancestor the answer is the same as reading from where `head`
    branched off."""
    return needed_reports(*read_change(base_ref, head, files, watched, tree_to_tree=True))


SHA = re.compile(r"[0-9a-f]{40}")


def report_stamp(text: str) -> tuple[str | None, str]:
    """(the commit a report says made it, why none): `provenance.commit` of a report or record
    (`run_record.provenance`), or the top-level `commit` of a measured record (`measure.stamps`)
    when there is no `provenance`. A commit counts when it is a full sha and the tree it was
    made on had no changes (`provenance.clean`, no `+changes` after the top-level commit)."""
    try:
        record = json.loads(text)
    except ValueError:
        return None, "it does not parse"
    if not isinstance(record, dict):
        return None, "it is no record"
    made = record.get("provenance")
    if isinstance(made, dict) and made.get("commit") is not None:
        sha, clean = str(made["commit"]), made.get("clean") is True
    elif isinstance(record.get("commit"), str):
        top = record["commit"]
        sha, clean = top.removesuffix("+changes"), not top.endswith("+changes")
    else:
        return None, "it names no commit"
    if not SHA.fullmatch(sha):
        return None, f"its commit {sha[:12]!r} is no sha"
    if not clean:
        return None, f"its commit {sha[:12]} was made on a tree with changes"
    return sha, ""


def made_at(head: str, path: str, base_ref: str) -> tuple[str, str]:
    """(R, how it was judged): the commit a report is counted from. The commit the report names
    (`report_stamp`) when git has it (`git cat-file -e`), an ancestor of `head` or not (in
    `base_ref..head`, on main before the branch, on another branch, a main commit the branch has
    not merged): the change from it to `head` is what counts, read tree to tree
    (`reasons_between`). Otherwise (no stamp, a stamp of a tree with changes, a stamp that is no
    full sha, or a commit this repository does not have: amended, squashed or rebased away, or
    on a branch a fresh fetch does not hold) the last commit of `base_ref..head` that changes
    the report, which is the commit that brought it in. An honest record whose commit was
    rewritten is counted that way and passes; so does a record made on a branch that was never
    pushed and brought in by cherry-pick or copy, which the guard cannot tell from it. R is ""
    for a report that is missing at `head`, or has no commit in the range."""
    text = _show(head, path)
    if not text:
        return "", "missing at head, all its reasons stay"
    stamped, why = report_stamp(text)
    if stamped:
        known = subprocess.run(
            ["git", "cat-file", "-e", f"{stamped}^{{commit}}"], capture_output=True, check=False
        )
        if known.returncode == 0:
            ancestor = subprocess.run(
                ["git", "merge-base", "--is-ancestor", stamped, head],
                capture_output=True,
                check=False,
            )
            where = "an ancestor" if ancestor.returncode == 0 else "not an ancestor of head"
            return stamped, f"counted from the commit it names, {stamped[:12]} (clean, {where})"
        why = (
            f"the commit it names, {stamped[:12]}, is not in this repository: amended, squashed, "
            "rebased, or made on a branch that was never pushed"
        )
    last = _git("log", "-1", "--format=%H", f"{base_ref}..{head}", "--", path).strip()
    if not last:
        return "", f"{why}, and no commit of the range changes it: all its reasons stay"
    return last, f"counted from the last commit that changed it, {last[:12]} ({why})"


def still_needed(
    base_ref: str,
    head: str,
    needed: Mapping[str, Sequence[Reason]],
    changed: Collection[str],
    files: Sequence[str],
    watched: Collection[str],
) -> tuple[dict[str, set[str]], dict[str, str]]:
    """For each report of `needed` that the range changes: the texts of the reasons that are
    still there when the range is read from R (`made_at`) to `head`, and how R was found. A
    reason that is in both was not made with the report; one that is not in R...head (a rule, a
    prompt text, a model setting that is the same in R as at `head`) was. A report with no R keeps
    all its reasons."""
    found: dict[str, set[str]] = {}
    how: dict[str, str] = {}
    again: dict[str, dict[str, list[Reason]]] = {}
    for report, reasons in needed.items():
        path = f"{EVAL_DIR}{report}"
        if path not in changed:
            continue
        start, how[report] = made_at(head, path, base_ref)
        if not start:
            found[report] = {reason.text for reason in reasons}
            continue
        if start not in again:
            again[start] = reasons_between(start, head, files, watched)
        found[report] = {reason.text for reason in again[start].get(report, ())}
    return found, how


EPILOG = (
    "A report counts as updated when the change it is needed for is no longer there after the "
    "commit that made it: the commit the report names when it is clean and git has it (on "
    "another branch too); with no stamp, a stamp of a tree with changes, a stamp that is no "
    "full sha, or a commit git does not have (amended, squashed, rebased, never pushed), the "
    "last commit of the range that changes it. The reasons are worked out again from that "
    "commit (rule, prompt text, prompt file, model setting), and "
    "a report made before the change, or on a branch that lacks it, does not count; the order "
    "of the commits does not matter. A report missing at the head keeps all its reasons. A "
    "trailer waives the commit it sits on; a merge commit counts for the files its own "
    "resolution changes."
)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0], epilog=EPILOG)
    parser.add_argument("--base", required=True, help="the base ref, e.g. origin/main")
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--labels-json", default="[]", help="JSON list of the pull request labels")
    args = parser.parse_args(argv)
    try:
        labels = [str(x) for x in json.loads(args.labels_json)]
    except ValueError:
        parser.error("--labels-json must be a JSON list of strings")
    files = _git("ls-tree", "-r", "--name-only", args.head, "src/readablestem").split()
    watched = watched_paths(files, lambda path: _show(args.head, path))
    change = read_change(args.base, args.head, files, watched)
    needed = needed_reports(*change)
    left, how = still_needed(args.base, args.head, needed, change.files, files, watched)
    for report, judged in how.items():
        print(f"eval guard: {EVAL_DIR}{report}: {judged}")
    code, lines = check(
        change.files,
        change.base_config,
        change.head_config,
        rules_changed=change.rules,
        inline_changed=change.inline,
        inline_sources=change.sources,
        labels=labels,
        commits=commits_with_files(args.base, args.head),
        still_needed=left,
    )
    print("\n".join(lines))
    if code:
        print(
            "::error::eval guard: re-run the eval for the changed model, prompt or acceptance "
            "rule (docs/eval.md, How to rerun)"
        )
    return code


if __name__ == "__main__":
    sys.exit(main())
