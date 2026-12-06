"""Shadow mode of the second automated check on equations (ADR 0005, docs/steps.md).

For each transcribed equation, the job's verifier (`models.verifier`, the Decisions API)
is shown the original crop and the proposed LaTeX as text (no renderer) and asked one
fixed-order choice: "match", "cosmetic" or "meaning_changing". P(meaning_changing) is
recorded on the fix (`Fix.verifications`) for the final proposal, and the aggregates count
it. That is all it does: it never changes a status, a confidence, a review tier or a check,
because it runs after the fix is complete. Nor does it change
other elements: its requests hold dollars only, not the job's model calls
(`core.budget`, `count_call=False`), so it cannot use up the calls a later element or
reading needs.

Why only a shadow: on research data (2026-10-08) the choice question caught almost every
synthetic symbol error (signs, digits, exponents, Greek letters) that the text-layer
checks miss, but its threshold moved out of sample and across fonts (12-23% false flags
on correct equations), and no real non-bold error has been seen yet. It becomes a gate
only once real errors are found and false flags on real crops are at most 5%.
"""

from __future__ import annotations

from readablestem.config import Settings
from readablestem.core.types import Fix, Status, Verification
from readablestem.models.verifier import (
    MEANING_CHANGING,
    Verifier,
    VerifierVerdict,
    equation_check_on,
    verifier_of,
)


def record(
    fix: Fix,
    png: bytes,
    *,
    client: object,
    settings: Settings,
    facts: str | None = None,
) -> Fix:
    """`fix` with the shadow answer of the final proposal appended. `facts`
    (`EQUATION_FILE_FACTS`): the file's account of the box and the maths beside it
    (`file_account.account`), given to the check. (Results stored before the main model read
    every equation first also carry a "cheap" stage record: the first reading's.)"""
    verifier = verifier_of(client)
    if verifier is None or not equation_check_on(settings):
        return fix
    if (
        settings.model_provider == "anthropic"
        and settings.claude_check_scope == "accepted"
        and fix.status is not Status.ACCEPTED
    ):
        return fix  # a person looks at it anyway; the Claude check costs real money
    final_latex = fix.equation.latex if fix.equation is not None else None
    final = _match(verifier, png, final_latex, facts) if final_latex else None
    records: list[Verification] = []
    if final is not None:
        records.append(_record(final, "final", settings))
    if not records:
        return fix
    return fix.model_copy(update={"verifications": [*fix.verifications, *records]})


def _match(verifier: Verifier, png: bytes, latex: str, facts: str | None) -> VerifierVerdict:
    """One check; `facts` is passed only when there are some, so a verifier that knows nothing
    of them (and a request without them) is called as it always was."""
    if facts is None:
        return verifier.equation_match(png, latex=latex)
    return verifier.equation_match(png, latex=latex, facts=facts)


def _record(verdict: VerifierVerdict, stage: str, settings: Settings) -> Verification:
    p = verdict.probabilities.get(MEANING_CHANGING) if verdict.answered else None
    flagged = None if p is None else p >= settings.decisions_equation_flag_at
    return verdict.record(stage=stage, mode="shadow", flagged=flagged)
