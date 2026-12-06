"""The page witness call (`pipeline/page_witness.py`): anchors, dense pages, a refusal, the
budget, and the request it sends, with a stand-in client. Offline: no model is called."""

from __future__ import annotations

from readablestem.config import Settings
from readablestem.core.budget import BudgetExceeded, InMemorySpendGuard, JobBudget
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import page_witness
from readablestem.pipeline.page_math import PageRow


def settings(**kw) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg]


def row(row_id: str, text: str) -> PageRow:
    return PageRow(row_id, text, tuple(range(len(text))))


def client_with(*formulas: dict, **kw) -> FakeVisionClient:
    return FakeVisionClient(defaults={"page_witness": {"formulas": list(formulas)}}, **kw)


ROWS = [
    row("L0", "The cell M0 = 47.8 g and the speed v = 5 m/s."),
    row("L1", "a = (v - v0) / t"),
    row("L2", "Figure 1: the force F net on a block"),
]


# ------------------------------------------------------------------------ settings, request


def test_the_request_carries_the_image_and_the_rows_fenced_as_context_not_instructions():
    client = client_with()
    page_witness.run_page(client, settings(), ROWS, b"png")
    (request,) = client.requests
    assert request.step == "page_witness"
    assert request.model == "claude-opus-5-5"
    assert request.images == [b"png"]
    assert request.max_output_tokens == 12288
    assert request.prompt_version == page_witness.PROMPT_VERSION
    assert (request.context_text or "").startswith("L0 | The cell M0 = 47.8 g")
    assert "The cell M0" not in request.instructions  # document text is never in the instructions
    assert "table cells" in request.instructions and "figure labels" in request.instructions


# ---------------------------------------------------------------------- a dense page


def dense(n: int) -> list[PageRow]:
    return [row(f"L{i}", f"{i}: " + "y = m x + b, " * 6) for i in range(n)]


# ------------------------------------------------------------------------------- refusal


def test_a_refusal_twice_is_recorded_and_leaves_the_page_without_formulas():
    # Asked once more of the other model (`models.router`); no third call.
    client = FakeVisionClient(defaults={"page_witness": None})
    page = page_witness.run_page(client, settings(model_provider="anthropic"), ROWS, b"png")
    assert page.failed == "refused" and page.formulas == []
    assert page.stats.refused == 1 and len(client.requests) == 2


# -------------------------------------------------------------------------------- budget


def test_a_cap_too_small_for_one_call_stops_the_page_and_the_pass_keeping_earlier_pages():
    pages = {n: ([row("L0", f"page {n}: x = {n} + 1")], lambda: b"png") for n in range(3)}

    class StopsOnSecond(FakeVisionClient):
        def run(self, request, schema, *, is_fallback=False):
            if "page 1" in (request.context_text or ""):
                raise BudgetExceeded("job_usd", "cap")
            return super().run(request, schema, is_fallback=is_fallback)

    client = StopsOnSecond(defaults={"page_witness": {"formulas": []}})
    result = page_witness.run(client, settings(), pages, concurrency=1)
    assert result.stopped is not None and result.stopped.scope == "job_usd"
    assert result.plan.pages[0].failed is None
    assert result.plan.pages[1].failed == "budget_exceeded"

    tight = JobBudget(guard=InMemorySpendGuard(cap_usd=0.001), max_usd=0.001, max_calls=10)
    page = page_witness.run_page(client_with(budget=tight), settings(), ROWS, b"png")
    assert page.stopped is not None and page.failed == "budget_exceeded"
