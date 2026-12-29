"""Do the spend limits fit the model provider? One place that answers it.

Every model call reserves its worst-case cost before it is sent (`core.budget`), and the
reservations count against the job's and the day's caps like spend does. The worst case is
not the same on every provider: a call on claude-opus-5-6 holds about $0.30 (a thinking
allowance on top of the answer, and a large image), against about $0.03 on gpt-6.1-sol.
Caps sized for one provider therefore break the other: with OpenAI's $0.30 per page, a
one-page document on Claude could not hold two calls at once and its elements would come
back "not converted" although the real cost was a cent.

`spend_findings(settings)` compares the configured limits with the worst-case reservation
of the models in use and with the measured cost of a page (`PLANNING_USD_PER_PAGE`):

- an *error* is a setting under which a document cannot be converted as designed; the
  web app refuses to start with one in production (`Settings.check_production`);
- a *warning* is a setting that works but is probably not what was meant (a normal
  document close to a cap, a runaway job allowed far past a normal one); `readablestem ops
  launch-check` lists them.

Measurements behind the numbers: docs/deploy.md, "Spend limits".
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from readablestem.config import Settings

# What a page costs with every typed page read (`PAGE_READER_TYPED_PAGES`): the mean of 125 pages of
# other courses' files at list price, figures' close-ups included (docs/deploy.md, 2026-12-25).
PLANNING_USD_PER_PAGE = 0.057
# What the second look (`FEATURE_SECOND_LOOK`) adds to a page read from its picture: the mean of 71
# calls at list price, reading the reader's cached picture (docs/page-reader.md, "The second look",
# 2026-12-29).
SECOND_LOOK_USD_PER_PAGE = 0.013

# The two figures the sentences about cost on the public pages are built from: an ordinary page
# (between that sample's median, $0.035, and its mean) and the range of a page dense with
# equations or figures (its upper quarter to its 90th percentile). `eval cost` prints them beside
# what it measured, and they are changed here and nowhere else.
TYPICAL_PAGE_USD = 0.05
DENSE_PAGE_USD = (0.054, 0.11)

# The page reader's reservation (`largest_reservation_usd`): the most text layer a page sends
# (a dense page is a few thousand characters; this is several times that) and the characters a
# token is counted as for the close-up's draft, which is at most one answer long.
READER_TEXT_LAYER_CHARS = 40_000
CHARS_PER_TOKEN = 4

# A job cap this many times a full-size normal document is no longer "stops a runaway".
RUNAWAY_FACTOR = 25

# What is set aside for a page while two documents convert, in planning rates
# (`set_aside_usd`): the dearest recorded file cost 1.8 of them a page.
SET_ASIDE_FACTOR = 2.0


@dataclass(frozen=True)
class Finding:
    severity: str  # "error" or "warning"
    text: str

    def __str__(self) -> str:
        return f"{self.severity}: {self.text}"


def largest_reservation_usd(settings: Settings, *, optional_steps: bool = True) -> float:
    """Worst-case cost of the dearest single call the enabled steps can make: equations
    and short figure answers always; long descriptions and tables when `optional_steps`
    is True. The images are priced at their largest, a 2048 px crop (what
    the pipeline's crops are cut to), and the neighbouring text at its largest."""
    from readablestem.models.base import fence_untrusted
    from readablestem.models.pricing import (
        RESERVATION_OUTPUT_TOKENS,
        UnknownModelError,
        estimate_max_cost_usd,
        reservation_usd,
    )
    from readablestem.pipeline import equation_step, figure_step, run

    context = fence_untrusted("x" * (run.CONTEXT_CHARS + 64))
    largest = 0.0
    models = {settings.main_model, settings.cheap_model}
    models |= {settings.model_for(step) for step in ("equation", "figure", "table")}
    for model in models:
        try:
            limits = [
                ("equation", equation_step.output_limit(model)),
                ("figure", figure_step.MAX_OUTPUT_TOKENS),
            ]
            # The ordinary reservation of each step: the roomy second ask of a cut-off long
            # answer (`figure_step.LONG_RETRY_MAX_OUTPUT_TOKENS`) and a table asked for more
            # than its row was sized for each hold the row plus the extra output they ask for
            # when they happen, and are skipped or refused when the budget cannot hold it, so
            # they do not size how many calls of a job run at once.
            if optional_steps:
                limits.append(("figure", figure_step.LONG_MAX_OUTPUT_TOKENS))
                limits.append(("table", RESERVATION_OUTPUT_TOKENS["table"]))
            for step, tokens in limits:
                worst = estimate_max_cost_usd(
                    model, n_images=1, text_chars=len(context), max_output_tokens=tokens
                )
                largest = max(largest, reservation_usd(step, model, worst, tokens))
        except UnknownModelError:  # refused at the first call anyway
            continue
    # The image page pass (ADR 0007), offered: one page picture and a page of output on the
    # model that reads pages (the main model unless IMAGE_PAGES_MODEL says otherwise).
    if settings.feature_image_pages:
        from readablestem.pipeline import image_page

        page_model = settings.image_pages_model or settings.main_model
        with contextlib.suppress(UnknownModelError):  # refused at the first call anyway
            largest = max(
                largest,
                reservation_usd(
                    "image_page",
                    page_model,
                    estimate_max_cost_usd(
                        page_model,
                        n_images=1,
                        text_chars=0,
                        max_output_tokens=image_page.MAX_OUTPUT_TOKENS,
                    ),
                ),
            )
    # The page reader (wave 16) reserves on its own model, not the main model: one whole-page
    # call (the picture, the page's text layer, `max_tokens` with thinking included) and the
    # figure close-up (a 400 dpi picture, the reader's figure as the draft). The image-page
    # entry above stays for the pages that pass goes on to read.
    if settings.feature_page_reader:
        from readablestem.pipeline import page_reader, page_reader_figures, second_look

        reader_model = settings.model_for("page_reader")
        with contextlib.suppress(UnknownModelError):  # refused at the first call anyway
            for step, text_chars, max_tokens in (
                (page_reader.STEP, READER_TEXT_LAYER_CHARS, page_reader.MAX_OUTPUT_TOKENS),
                (
                    page_reader_figures.STEP,
                    page_reader_figures.MAX_OUTPUT_TOKENS * CHARS_PER_TOKEN,
                    page_reader_figures.MAX_OUTPUT_TOKENS,
                ),
                # (the finished page in two lists: about twice the page's text)
                *(
                    [
                        (
                            second_look.STEP,
                            2 * READER_TEXT_LAYER_CHARS,
                            second_look.MAX_OUTPUT_TOKENS,
                        )
                    ]
                    if settings.feature_second_look
                    else []
                ),
            ):
                worst = estimate_max_cost_usd(
                    reader_model,
                    n_images=1,
                    text_chars=text_chars,
                    max_output_tokens=max_tokens,
                    output_includes_thinking=True,
                )
                largest = max(largest, reservation_usd(step, reader_model, worst, max_tokens))
    return largest


def planning_page_usd(settings: Settings) -> float:
    """What a page costs on average with the steps that are on."""
    if settings.feature_page_reader and settings.feature_second_look:
        return round(PLANNING_USD_PER_PAGE + SECOND_LOOK_USD_PER_PAGE, 3)
    return PLANNING_USD_PER_PAGE


def set_aside_usd(settings: Settings, pages: int, *, image_pages: bool = False) -> float:
    """What `pages` pages of a dear document cost: kept free for a document while another one
    converts beside it (`web.spend.DbSpendGuard.short_of`)."""
    usd = pages * SET_ASIDE_FACTOR * planning_page_usd(settings)
    return max(usd, settings.image_pages_estimate(pages)) if image_pages else usd


def run_cap_problem(settings: Settings, cap_usd: float) -> str | None:
    """Why a run cap of `cap_usd` is too small, or None: it is below one reservation, so the
    first call would be refused. Steps that run at once wait for each other's holds
    (`core.budget.JobBudget.reserve`), so they need no more."""
    largest = largest_reservation_usd(settings)
    if cap_usd >= largest:
        return None
    return f"${cap_usd:.4f} is below what one call may cost (${largest:.4f}); raise the cap"


def spend_findings(settings: Settings) -> list[Finding]:
    """Errors and warnings about the spend limits for the provider in use."""
    out: list[Finding] = []
    largest = largest_reservation_usd(settings)
    who = f"MODEL_PROVIDER={settings.model_provider} (worst case ${largest:.2f} per call)"

    def error(text: str) -> None:
        out.append(Finding("error", f"{text}; {who}"))

    def warning(text: str) -> None:
        out.append(Finding("warning", f"{text}; {who}"))

    page_usd = planning_page_usd(settings)
    normal_job = settings.max_pages_per_job * page_usd
    # What a full-size job is really allowed (`web.worker.job_caps`): the job cap, lowered by
    # the page cap times the page count.
    full_job_cap = min(
        settings.max_usd_per_job, settings.max_pages_per_job * settings.max_usd_per_page
    )
    if settings.max_usd_per_page < largest:
        error(
            f"MAX_USD_PER_PAGE ${settings.max_usd_per_page:.2f} is below one call's "
            f"reservation, so no page could be converted"
        )
    # A cap below the calls of every step that runs at once is no finding: a call that does not
    # fit waits for an open hold to settle (`core.budget.JobBudget.reserve`).
    if settings.max_usd_per_job < largest:
        error(
            f"MAX_USD_PER_JOB ${settings.max_usd_per_job:.2f} is below one call's "
            f"reservation, so no document could be converted"
        )
    elif full_job_cap < normal_job + largest:
        warning(
            f"MAX_USD_PER_JOB ${settings.max_usd_per_job:.2f} is below what a "
            f"{settings.max_pages_per_job}-page document needs "
            f"(${normal_job:.2f} spent plus the last call's hold, ${largest:.2f})"
        )
    elif full_job_cap > RUNAWAY_FACTOR * normal_job:
        warning(
            f"MAX_USD_PER_JOB ${settings.max_usd_per_job:.2f} is more than {RUNAWAY_FACTOR}x "
            f"a {settings.max_pages_per_job}-page document (${normal_job:.2f}): a "
            f"runaway document would run on far past a normal one"
        )
    daily = settings.daily_spend_cap_usd
    if daily is not None:
        if daily < largest:
            error(
                f"DAILY_SPEND_CAP_USD ${daily:.2f} is below one call's reservation, so no "
                f"document could be converted"
            )
        elif daily < settings.max_usd_per_job:
            warning(
                f"DAILY_SPEND_CAP_USD ${daily:.2f} is below one document's cap "
                f"(${settings.max_usd_per_job:.2f})"
            )
        quota = settings.per_user_daily_page_quota
        if quota is not None and daily < quota * page_usd:
            warning(
                f"DAILY_SPEND_CAP_USD ${daily:.2f} is below what one user at the page quota "
                f"needs ({quota} pages x ${page_usd})"
            )
    quota = settings.per_user_daily_page_quota
    if quota is not None and quota < settings.max_pages_per_job:
        warning(
            f"PER_USER_DAILY_PAGE_QUOTA {quota} is below MAX_PAGES_PER_JOB "
            f"{settings.max_pages_per_job}: a full-size document is refused"
        )
    if (
        settings.feature_image_pages
        and settings.image_pages_max_usd_per_job < settings.max_usd_per_job
    ):
        warning(
            f"IMAGE_PAGES_MAX_USD_PER_JOB ${settings.image_pages_max_usd_per_job:.2f} is below "
            f"MAX_USD_PER_JOB ${settings.max_usd_per_job:.2f}: a document that asked for its "
            f"scanned pages would be allowed less than one that did not"
        )
    if settings.signup_open:
        _open_signup_findings(settings, largest, warning)
    return out


def _open_signup_findings(
    settings: Settings, largest: float, warning: Callable[[str], None]
) -> None:
    """What open sign-up (`SIGNUP_MODE=open`) adds to the limits. All warnings: each setting
    works, but these combinations are probably not what was meant."""
    pool = settings.open_tier_daily_spend_cap_usd
    daily = settings.daily_spend_cap_usd
    if 0 < pool < largest:
        warning(
            f"OPEN_TIER_DAILY_SPEND_CAP_USD ${pool:.2f} is below one call's reservation, so "
            f"no conversion for a new account could start (use 0 to close it on purpose)"
        )
    if settings.open_tier_user_daily_spend_cap_usd < largest:
        warning(
            f"OPEN_TIER_USER_DAILY_SPEND_CAP_USD "
            f"${settings.open_tier_user_daily_spend_cap_usd:.2f} is below one call's "
            f"reservation, so no conversion for a new account could start"
        )
    if daily is not None and pool > daily:
        warning(
            f"OPEN_TIER_DAILY_SPEND_CAP_USD ${pool:.2f} is above DAILY_SPEND_CAP_USD "
            f"${daily:.2f}: the daily cap still applies to new accounts, so the pool is never "
            f"the limit"
        )
    if settings.open_tier_daily_page_quota < settings.max_pages_per_job:
        warning(
            f"OPEN_TIER_DAILY_PAGE_QUOTA {settings.open_tier_daily_page_quota} is below "
            f"MAX_PAGES_PER_JOB {settings.max_pages_per_job}: a full-size document is refused "
            f"for a new account"
        )
    invited = settings.per_user_daily_page_quota
    if invited is not None and settings.open_tier_daily_page_quota > invited:
        warning(
            f"OPEN_TIER_DAILY_PAGE_QUOTA {settings.open_tier_daily_page_quota} is above "
            f"PER_USER_DAILY_PAGE_QUOTA {invited}: new accounts would get more than invited ones"
        )
