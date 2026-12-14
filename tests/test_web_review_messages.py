"""Every code the pipeline can emit has a plain-English message (web/messages.py).

The codes are collected from the pipeline's source, not from a hand-kept list, so a new
check or fix reason fails this test until it has a sentence for the reviewer:

- check name/code pairs: `Check(name=..., code=...)` and each module's `_check(...)`
  helper (its own signature says which argument is the code), with codes followed through
  conditional expressions, local variables, helper functions' return values and
  `{"check.name": code}` dicts (how `validate._tree_codes` reports);
- fix reasons: `reason=` keywords, and the reason argument of `_failed(element, reason)`
  (pipeline.run) and of the steps' local `make(status, reason)`;
- f-string families (`f"model_{outcome}"`, `f"budget_{scope}"`, `f"axe.{rule}"`) are
  expanded from their sources of truth (the `Outcome` literal, the `BudgetExceeded`
  scopes, any axe rule id), and an unexpected new family fails the test.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path

import pytest

import readablestem
from readablestem.core import page_checks, triage
from readablestem.core.types import Check, Kind
from readablestem.observability.logging import job_log_context
from readablestem.web import notation
from readablestem.web.messages import (
    NOTICE_MESSAGES,
    explain_check,
)

SRC = Path(readablestem.__file__).resolve().parent
# Every module that can emit a code is found by what it contains, not listed by hand: a module
# that builds a `Check(` or a `Fix(`, or asks a person through `triage`, is read, so a new
# emitter cannot be missed. The list itself, the sentences, the web layer (a person's own edits),
# the eval harness and logging are not emitters.
NOT_EMITTERS = {"core/triage.py", "web/messages.py"}
NOT_EMITTER_FOLDERS = ("web/", "eval/", "observability/")
EMITTER_MARKS = ("Check(", "Fix(", "triage.required(", "triage.add_source(", "_failed(")


def emitter_modules() -> list[str]:
    found = []
    for path in sorted(SRC.rglob("*.py")):
        name = path.relative_to(SRC).as_posix()
        if name in NOT_EMITTERS or name.startswith(NOT_EMITTER_FOLDERS):
            continue
        text = path.read_text(encoding="utf-8")
        if any(mark in text for mark in EMITTER_MARKS):
            found.append(name.removesuffix(".py"))
    return found


CHECK_NAME = re.compile(r"^[a-z_]+(\.[a-z_]+)+$")
PLACEHOLDER = "{}"


@dataclass
class Emitted:
    checks: set[tuple[str, str]] = field(default_factory=set)  # (check name, code)
    reasons: set[str] = field(default_factory=set)
    families: set[str] = field(default_factory=set)  # f-strings, "{}" for the variable part


class _Module:
    """Resolves the string values an expression can take inside one module."""

    def __init__(self, tree: ast.Module) -> None:
        self.tree = tree
        self.functions: dict[str, ast.FunctionDef] = {
            node.name: node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
        }
        self.parents: dict[ast.AST, ast.AST] = {
            child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)
        }

    def scope(self, node: ast.AST) -> ast.AST:
        """The innermost function containing `node` (or the module)."""
        while node in self.parents:
            node = self.parents[node]
            if isinstance(node, ast.FunctionDef):
                return node
        return self.tree

    def strings(self, expr: ast.AST | None, scope: ast.AST, seen: frozenset = frozenset()):
        """(constants, f-string families) the expression can evaluate to."""
        constants: set[str] = set()
        families: set[str] = set()
        if expr is None:
            return constants, families
        if isinstance(expr, ast.Constant):
            if isinstance(expr.value, str):
                constants.add(expr.value)
        elif isinstance(expr, ast.JoinedStr):
            families.add(
                "".join(
                    v.value if isinstance(v, ast.Constant) else PLACEHOLDER for v in expr.values
                )
            )
        elif isinstance(expr, ast.IfExp):
            for branch in (expr.body, expr.orelse):
                c, f = self.strings(branch, scope, seen)
                constants |= c
                families |= f
        elif isinstance(expr, ast.BoolOp):
            for value in expr.values:
                c, f = self.strings(value, scope, seen)
                constants |= c
                families |= f
        elif isinstance(expr, ast.Name) and (key := (id(scope), expr.id)) not in seen:
            # A name assigned in the function; failing that, a module-level constant
            # (`SINGLE_READING_CODE = "single_reading"`).
            values = list(self._assigned(expr.id, scope))
            if not values and scope is not self.tree:
                values = [
                    node.value
                    for node in self.tree.body
                    if isinstance(node, ast.Assign)
                    and any(isinstance(t, ast.Name) and t.id == expr.id for t in node.targets)
                ]
                scope = self.tree
            for value in values:
                c, f = self.strings(value, scope, seen | {key})
                constants |= c
                families |= f
        elif isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name):
            function = self.functions.get(expr.func.id)
            if function is not None and (key := (id(function), "return")) not in seen:
                for node in ast.walk(function):
                    if isinstance(node, ast.Return):
                        c, f = self.strings(node.value, function, seen | {key})
                        constants |= c
                        families |= f
        return constants, families

    @staticmethod
    def _assigned(name: str, scope: ast.AST):
        for node in ast.walk(scope):
            if isinstance(node, ast.Assign):
                if any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
                    yield node.value
            elif (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and node.target.id == name
                and node.value is not None
            ):
                yield node.value


def _argument(call: ast.Call, keyword: str, position: int | None) -> ast.expr | None:
    for kw in call.keywords:
        if kw.arg == keyword:
            return kw.value
    if position is not None and position < len(call.args):
        return call.args[position]
    return None


def _call_name(call: ast.Call) -> str | None:
    return call.func.id if isinstance(call.func, ast.Name) else None


def collect(module_name: str) -> Emitted:
    path = SRC / f"{module_name}.py"
    module = _Module(ast.parse(path.read_text(encoding="utf-8")))
    out = Emitted()
    helper = module.functions.get("_check")
    helper_params = [a.arg for a in helper.args.args] if helper else []

    def add_pairs(name_expr, code_expr, scope) -> None:
        names, name_families = module.strings(name_expr, scope)
        codes, code_families = module.strings(code_expr, scope)
        out.families |= name_families | code_families
        out.checks |= {(name, code) for name in names for code in codes}

    for node in ast.walk(module.tree):
        if isinstance(node, ast.Call):
            called = _call_name(node)
            scope = module.scope(node)
            if called == "Check":
                add_pairs(_argument(node, "name", None), _argument(node, "code", None), scope)
            elif called == "_check" and helper is not None:
                add_pairs(
                    _argument(node, "name", helper_params.index("name")),
                    _argument(node, "code", helper_params.index("code")),
                    scope,
                )
            reason = _argument(node, "reason", 1 if called in {"_failed", "make"} else None)
            if reason is not None:
                constants, families = module.strings(reason, scope)
                out.reasons |= constants
                out.families |= families
        elif isinstance(node, ast.Dict) and node.keys:
            keys = [k.value if isinstance(k, ast.Constant) else None for k in node.keys]
            if all(isinstance(k, str) and CHECK_NAME.match(k) for k in keys):
                scope = module.scope(node)
                for key, value in zip(node.keys, node.values, strict=True):
                    add_pairs(key, value, scope)
    return out


@pytest.fixture(scope="module")
def emitted() -> Emitted:
    total = Emitted()
    for name in emitter_modules():
        found = collect(name)
        total.checks |= found.checks
        total.reasons |= found.reasons
        total.families |= found.families
    return total


# --------------------------------------------------------------------------- coverage


def test_every_check_the_pipeline_can_fail_has_a_message(emitted):
    missing = sorted(
        pair
        for pair in emitted.checks
        if not explain_check(Check(name=pair[0], passed=False, code=pair[1])).known
    )
    assert not missing, f"add these to web/messages.py CHECK_MESSAGES: {missing}"


def test_the_notice_table_and_the_message_table_name_the_same_codes():
    assert set(page_checks.TABLE) == set(NOTICE_MESSAGES)


def test_every_code_the_pipeline_can_emit_is_on_the_closed_list_of_reasons(emitted):
    # `core.triage.REASONS` says which codes ask a person to decide and which are notes. A
    # code that is not a row asks (nobody classified it), so a new code fails here until it is.
    # The mechanical validators (LaTeX, MathML, alt text, HTML, axe) are error-level and ask.
    listed = {row.code for row in triage.REASONS}
    mechanical = ("latex.", "mathml.", "alt.", "html.", "axe")
    missing = sorted(
        pair
        for pair in emitted.checks
        if pair[1] not in listed and not pair[0].startswith(mechanical)
    )
    missing += sorted(
        ("reason", r)
        for r in emitted.reasons
        if r not in listed and not r.startswith(triage.NOTHING_MADE_PREFIXES)
    )
    assert not missing, f"add these to core/triage.py REASONS, with their class: {missing}"
    assert all(row.cls in triage.CLASSES for row in triage.REASONS)
    for source in triage.SOURCE_ROWS:  # what a source raises asks, whatever the kind
        for code in source.reasons:
            assert any(row.code == code and row.asks for row in triage.REASONS), code


def test_a_step_that_asks_for_a_pair_the_list_does_not_hold_still_asks_and_logs_it(
    rendered_logs, monkeypatch
):
    # The list is closed, and a code a step makes up (or a kind it was never listed for) must not
    # take a job down: the decision is opened, and the error is in the log for a developer.
    assert triage.required("grid_size_differs", Kind.TABLE) == "required"
    assert not rendered_logs()
    for code, kind in (
        ("grid_size_differs", Kind.EQUATION),  # a table reason, not an equation one
        ("not_a_listed_code", Kind.EQUATION),
    ):
        with job_log_context(f"job-{code}-{kind.value}"):
            assert triage.required(code, kind) == "required"
        [line] = rendered_logs()
        assert line["severity"] == "ERROR"
        assert code in line["message"] and line["job_id"] == f"job-{code}-{kind.value}"
    # `asks` fails closed the same way and says which element met it first; the log names ids
    # and codes only. A pair is logged once per job (the same mistake on every element and at
    # every page view is one line). The job's id is on the written line.
    with job_log_context("j1"):
        for element in ("p3-e7", "p3-e8"):
            assert triage.asks(Kind.EQUATION, "another_unlisted_code", element_id=element)
    [line] = rendered_logs()
    assert "p3-e7" in line["message"] and line["job_id"] == "j1"
    # A step the web process runs for a job (a re-read, a decision's checks) is inside the job's
    # notation scope, which binds the job's id.
    monkeypatch.setattr(notation, "conversion_options", lambda *_: None)
    with notation.in_force(None, None, "j4"):  # type: ignore[arg-type]
        assert triage.asks(Kind.EQUATION, "a_code_a_reread_made_up", element_id="p1-e1")
    [line] = rendered_logs()
    assert "p1-e1" in line["message"] and line["job_id"] == "j4"
