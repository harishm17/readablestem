"""Settings, read from the environment (and `.env` in the project root).

Every cost limit is a setting, not a constant, so the numbers live in one place. The web
app refuses to start in production unless the spend cap, the page quota, the session
secret and the Google sign-in credentials are all set (`Settings.check_production`).
CLI runs (convert, eval) take explicit `--max-usd` limits instead of the daily cap.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

if TYPE_CHECKING:
    from readablestem.ops.profile import Profile

# The OpenAI pair Harish chose on 2026-10-07 (ADR 0002), used when MODEL_PROVIDER=openai,
# which is the default in code. What production runs is in the production profile
# (ops/production.profile.toml).
# Each model is the other's fallback.
MAIN_MODEL = "gpt-6.1-sol"
CHEAP_MODEL = "gpt-6-luna"
# The Claude models used when MODEL_PROVIDER=anthropic:
# the main model reads first, and each is the other's fallback, as with the OpenAI pair.
ANTHROPIC_MAIN_MODEL = "claude-opus-5-5"
ANTHROPIC_CHEAP_MODEL = "claude-haiku-5-5"
Provider = Literal["openai", "anthropic"]
# Who may sign in (`Settings.signup_mode`, docs/web.md "Sign-up modes"): "allowlist" admits
# only people an admin added; "open" admits anyone whose Google (or allowed Microsoft)
# identity is verified, with smaller daily limits for those who were not invited.
SignupMode = Literal["allowlist", "open"]
# The job spend caps differ by provider, because a call's worst-case reservation does: about
# $0.03 on gpt-6.1-sol, about $0.14 on claude-opus-5-5 ($0.22 with long descriptions; a
# 2,048-token thinking allowance and the crop's size). Up to `model_concurrency` (8) calls are
# held at once; a one-page job holds as many as its cap allows, seven on Claude and four with
# long descriptions (`ops.limits.affordable_concurrency`). Used for a cap
# the environment does not set (`Settings._provider_limits`); the measurements and the
# reasoning are in docs/deploy.md, "Spend limits".
PROVIDER_LIMIT_DEFAULTS: dict[str, dict[str, float]] = {
    "openai": {"max_usd_per_job": 6.0, "max_usd_per_page": 0.30},
    "anthropic": {"max_usd_per_job": 6.0, "max_usd_per_page": 1.0},
}
Effort = Literal["low", "medium", "high", "xhigh", "max"]


MIN_CRON_TOKEN_CHARS = 32  # the scheduler's shared secret in production


class ConfigError(RuntimeError):
    """A required setting is missing or inconsistent."""


class Settings(BaseSettings):
    # env_ignore_empty: `NAME=` (as in .env.example) means "not set", so an optional number
    # left blank falls back to its default instead of failing validation.
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        env_ignore_empty=True,
    )

    env: Literal["dev", "test", "prod"] = "dev"

    # --- models
    # Which provider answers the model requests. "openai" (the default) uses
    # OPENAI_API_KEY with MAIN_MODEL / CHEAP_MODEL; "anthropic" uses ANTHROPIC_API_KEY with
    # ANTHROPIC_MAIN_MODEL / ANTHROPIC_CHEAP_MODEL. Either way the rest of the code reads
    # `main_model` and `cheap_model`: with "anthropic" they are set from the Anthropic pair
    # (`_resolve_models`), and MAIN_MODEL / CHEAP_MODEL are ignored.
    model_provider: Provider = "openai"
    openai_api_key: SecretStr | None = None
    main_model: str = MAIN_MODEL
    cheap_model: str = CHEAP_MODEL
    anthropic_api_key: SecretStr | None = None
    # Sent as the `anthropic-workspace-id` header on every Anthropic request. Needed for an
    # organisation-level key (one not scoped to a workspace), which the API refuses
    # without it; leave unset for a workspace-scoped key.
    anthropic_workspace_id: str | None = None
    anthropic_main_model: str = ANTHROPIC_MAIN_MODEL
    anthropic_cheap_model: str = ANTHROPIC_CHEAP_MODEL
    # How hard the Claude models think (`output_config.effort`). claude-opus-5-5 cannot
    # turn thinking off, so effort is the control; the main model is asked to be more
    # careful than the cheap one.
    anthropic_effort_main: Effort = "medium"
    anthropic_effort_cheap: Effort = "low"
    # Effort of the equation and the figure step, whichever model answers (T3-22). Unset:
    # the model's own effort above. The measurement is in docs/eval.md "Model cost".
    anthropic_effort_equation: Effort | None = None
    anthropic_effort_figure: Effort | None = None
    # Effort of the page math pass (ADR 0006). Unset: low.
    anthropic_effort_page_math: Effort | None = None
    # Effort of the page witness pass (`pipeline/page_witness.py`). Unset: medium.
    anthropic_effort_page_witness: Effort | None = None
    # Effort of the page order step (`pipeline/page_order.py`). Unset: medium.
    anthropic_effort_page_order: Effort | None = None
    # Effort of the page audit (`pipeline/page_audit.py`). Unset: low.
    anthropic_effort_page_audit: Effort | None = None
    # Effort of the image page pass (ADR 0007). Unset: `pipeline.image_page.DEFAULT_EFFORT`.
    anthropic_effort_image_pages: Effort | None = None
    # The fixed untrusted-text notice rides in the cached system block instead of in every
    # request's user message (T3-23). Claude only. On by default: the same answers on the
    # development sets, 6-10% less per call once the cache is warm (docs/eval.md "Model cost").
    anthropic_notice_in_system: bool = True
    # An inline equation is also sent as its whole line with the span boxed, and the model writes
    # the formula the box is part of (`layout.crop_line`, prompt `equation_line`): the text
    # layer's span is cut where its characters are (a radical, an integral sign or the left side
    # of a relation on a line object of its own), the author's formula is not. Off by
    # default in code (docs/eval-equation-round3.md); production's value is in the profile.
    equation_line_context: bool = False
    # The glyphs of an equation are read with it (`layout.line_glyphs`, `Element.glyphs`): a
    # reading that reaches past the box (the line context's) is checked against the glyphs it
    # covers, not the box's text, and each letter's style in the reading (italic, upright, bold,
    # bold italic, script, double-struck) against the glyph's font. Off by default in code
    # (docs/steps.md, "Letter styles from the glyphs"); production's value is in the profile.
    equation_glyph_checks: bool = False
    # A reading is corrected from the PDF's own glyphs where they are plain (`pipeline/
    # glyph_reconcile.py`, needs EQUATION_GLYPH_CHECKS): one named lookalike symbol of a TeX-made
    # PDF, a unit the line context added after the box, a printed slash kept as a slash, a
    # display's equation number taken out of its LaTeX, a script face written `\mathscr`, and a
    # bold-italic letter of a table's maths cell. No request changes. Each correction is a note
    # on the fix and keeps the reading before it. Off by default in code
    # (docs/eval-dev-baseline-2026-11-03.md, "Reading push"); production's value is in the
    # profile.
    equation_glyph_reconcile: bool = False
    # The equation request carries the characters the file stores under the box, glyph by glyph,
    # as the file's own account (`pipeline/file_account.py`, prompt `equation_file`), and the
    # second check is given the same account (SW55 a and b). Needs EQUATION_GLYPH_CHECKS, which
    # reads the glyphs. Off: every request is what it was. Turning it on changes the equation
    # request, so the recorded answers of the equations with glyphs stop matching; it comes with a
    # re-recording and a PIPELINE_VERSION bump. Production's value is in the profile.
    equation_file_facts: bool = False
    # One printed display, one element (`layout.analyze(display_grouping=True)`, docs/layout.md):
    # two formulas joined by "and"/"for all", the right half of a long aligned row, a row that
    # starts with "=", and a trailing ellipsis stay together. Off: output is byte-identical to
    # before. Production's value is in the profile. Turning it on changes equation crops and
    # requests on TeX papers with such displays, so PIPELINE_VERSION must be bumped in the
    # change that enables it.
    layout_display_grouping: bool = False
    # Inline formulas kept whole (`layout.analyze(inline_joins=True)`, docs/layout.md "Inline
    # formulas kept whole"): a maths word and its operand ("a mod n"), a label before a formula
    # ("H0:") and a colon inside a bracket no longer end an inline formula. Off: output is
    # byte-identical to before. Production's value is in the profile. Turning it on moves
    # equation boxes, so the recorded answers of the pages it moves stop matching, and
    # PIPELINE_VERSION must be bumped in the change that enables it.
    layout_inline_joins: bool = False
    # The panels of one captioned figure are one figure, and the panel marks beside it are its
    # labels (`layout.analyze(join_panels=True)`, docs/layout.md "Panels of one figure"). Off:
    # output is byte-identical to before. Turning it on moves figure crops, so the recorded
    # figure answers of the pages it moves stop matching and `PIPELINE_VERSION` must be bumped
    # in the change that enables it.
    layout_join_panels: bool = False
    # Which art is a figure and which rows are its labels (`layout.analyze(figure_art=True)`,
    # docs/layout.md "Art a clip hides" and "A row cut by a drawing's edge"): the drawings of a
    # page are read without the paint no clip lets through, and a short row the edge of a figure's
    # box cuts through is its label unless it is a list item or a line of a column of text; a
    # hand-drawn figure that typed labels name is a figure, not handwriting ("Pen figures"). Off:
    # output is byte-identical to before. Production's value is in the profile (on since 0.5.22).
    # Turning it on moves figure boxes and the text they take, so the recorded figure answers of
    # the pages it moves stop matching; it came with a re-recording and a `PIPELINE_VERSION` bump.
    layout_figure_art: bool = False
    # What stands under a matching exercise is read after it (`layout.analyze(matching_under=True)`,
    # docs/layout.md "The region tree", rule 8), with `REGION_TREE` on: the exercise's two columns
    # end where the numbers of their labels stop counting, so the line under them ("8. ...") is no
    # cell of the terms. Off: output is byte-identical to before. Production's value is in the
    # profile (on since 0.5.22). Turning it on changes the text that goes with the figure or the
    # equation under such an exercise, so the recorded answers of the pages it moves stop
    # matching; it came with a re-recording and a `PIPELINE_VERSION` bump.
    layout_matching_under: bool = False
    # A model groups and orders each page's text (`pipeline/page_order.py`, docs/layout.md "The
    # model's page order"): one call a page with the page picture and the items layout found,
    # whose answer is checked and then laid over layout's rules (`layout.analyze(page_order=...)`).
    # Off: nothing is asked and output is byte-identical to before. It is a switch of the
    # kind that sends whole pages to a model, so it is listed with what is sent
    # (`web.recipients`); turning it on changes the text of the page the reading is made from,
    # and `PIPELINE_VERSION` must be bumped in the change that enables it. `page_order_model`
    # None: the cheap model.
    feature_layout_model_order: bool = False
    page_order_model: str | None = None
    # Output limit of one page's call, thinking included: 16,000 is what the development
    # measurement ran with (a page of a hundred lines answers with about as many numbers).
    page_order_max_output_tokens: int = Field(default=16000, ge=1024, le=32000)
    # How the reader finds columns (`layout.analyze(region_tree=True)`, docs/layout.md "The
    # region tree"): "off" looks for one gutter on the page and merges lines; "on" builds a
    # tree of regions from the unmerged line fragments first and orders the pages by it. Off:
    # output is byte-identical to before. Production's value is in the profile. A changed box
    # changes a crop, so the recorded model answers of the pages it moves stop matching, and
    # changing it comes with a re-recording and a `PIPELINE_VERSION` bump.
    region_tree: Literal["off", "on"] = "off"
    # What the file knows goes with a request (SW55 parts c, d and f, WS6.12 part 3; docs/steps.md,
    # docs/tables.md). Each is its own switch because the paid run measures each arm alone. Off:
    # every request and every output is byte for byte what it was before. On, a switch that
    # changes a request also changes its prompt (`models/prompts/*_facts.md`, beside today's),
    # so the recorded answers of the requests it changes stop matching, and `PIPELINE_VERSION`
    # must be bumped in the change that turns it on.
    # (c) The table reader is given the words the PDF prints inside the table's box with their
    # places, its cell text is compared with them both ways, the prompt no longer calls a table of
    # sentences a non-table, and a table whose answer would pass the output limit is not asked of
    # the main model.
    table_file_facts: bool = False
    # (d) A scan's own text layer checks the page read (never sent, never text): a read lacking
    # 15 % of the layer's words gets the notice `image_page_layer_differs`. No request changes;
    # a page's notices do.
    scan_layer_check: bool = False
    # (f) The page check is given the counts code makes of the page (`<page_signals>`).
    page_check_signals: bool = False
    # WS6.12 part 3: the labels printed inside a figure go with every figure request, not only
    # with long descriptions, and all three figure prompts say what they are for.
    figure_labels_always: bool = False
    # The table search without its time limit (pipeline.tables.DetectorBudget), for evals and
    # replays only (eval.measure.replay_settings): a score must not depend on how busy the
    # machine was. A job keeps the limit; a page it stops is listed in the job's facts.
    table_search_unlimited: bool = False
    # The codes of symbol and TeX fonts read as what the font draws, by the font's name
    # (`pipeline/font_codes.py`, docs/layout.md): Symbol, Wingdings, MT-Extra and the APS
    # math font, TeX's ligatures and accents at control codes, and a glyph that starts several
    # lines as a bullet. Element text changes on the documents with these fonts, so the step keys
    # of their elements change and answers stored for them are asked again. Off: only the two
    # private-use bullets the code used to map by code point are mapped, as before.
    font_code_tables: bool = True
    # A figure crop is scaled down to this many pixels on its long side before it goes to the
    # model (T3-24); review and the HTML keep the full crop. None: sent as it is.
    figure_model_max_edge_px: int | None = Field(default=None, ge=256)
    # Accept bar per model (T2-19), model id -> confidence. A model not listed uses
    # `auto_accept_confidence`. The bar is applied to the model that wrote the answer.
    accept_confidence_by_model: dict[str, float] = Field(default_factory=dict)
    # Server-side refusal fallback on claude-opus-5-5 and claude-sonnet-5-5 (`fallbacks:
    # "default"`, beta header server-side-fallback-2026-07-01): a request a safety
    # classifier declines is re-run by Anthropic on the model it recommends. Turn off to
    # have a refusal come back as a refusal.
    anthropic_refusal_fallback: bool = True
    # Seconds one model send may take, at least: a send that may write a long answer gets longer
    # (`models.base.send_timeout_s`: 30 s plus its output limit, thinking included, at 60 tokens a
    # second; a table's 16,384 tokens get about 5 minutes). The checks that must stay short are
    # held to `claude_check_timeout_s` and `decisions_timeout_s`.
    model_timeout_s: float = Field(default=60.0, gt=0)
    model_max_retries: int = Field(default=2, ge=0, le=5)
    # How many equation, figure and table steps of one conversion run at once (model calls
    # are I/O-bound; each holds a worst-case spend reservation while its request is out).
    # 8 shortens a dense document by about 40% against 4 (docs/deploy.md, "Concurrency").
    # The web worker lowers it for a job whose caps could not hold that many reservations
    # (`ops.limits.affordable_concurrency`), and a 429 pauses every request of the process
    # for the provider's retry-after (`models.base.RateGate`). Proof and eval runs keep
    # their own registered setting (4); this one is for the app and the convert command.
    model_concurrency: int = Field(default=8, ge=1, le=16)
    # Confidence at or above which a validated fix is accepted without review.
    auto_accept_confidence: float = Field(default=0.85, ge=0, le=1)
    # Below this the step abstains instead of proposing a fix.
    abstain_confidence: float = Field(default=0.4, ge=0, le=1)
    # Answer every model request with the offline FakeVisionClient (placeholder output),
    # so the web app can be tried end to end without an OpenAI key. Dev and test only.
    fake_models: bool = False
    # Dev and test only: answer model requests from this JSON-lines file of recorded answers
    # (`eval/answers.py`), asking the real model only for a request the file lacks and
    # appending its answer, so a walkthrough or a browser test pays for each answer once.
    # With MODEL_ANSWERS_OFFLINE=true a miss is refused instead of asked, so a replay spends
    # nothing. Ignored with FAKE_MODELS. Refused in production. MODEL_ANSWERS_REKEY=true reads
    # a file recorded under the older key: a request found only under its old key is answered
    # from that row, and the row is written again under the new one. MODEL_ANSWERS_LIVE_USD
    # bounds what one process pays for answers the file lacks: past it a miss is refused.
    model_answers_file: Path | None = None
    model_answers_offline: bool = False
    model_answers_rekey: bool = False
    model_answers_live_usd: float | None = Field(default=None, ge=0)

    # --- second automated check: the OpenAI Decisions API (ADR 0005, docs/steps.md)
    # All the DECISIONS_* settings take effect only with MODEL_PROVIDER=openai
    # (`models.verifier.any_check_enabled`); under anthropic they do nothing.
    # Only gpt-6-luna serves /v1/decisions. Answers come back in ~0.15 s, so a short
    # timeout: a slow check is skipped (fail-open), it never holds up a conversion.
    decisions_model: str = CHEAP_MODEL
    decisions_timeout_s: float = Field(default=10.0, gt=0)
    # Figures: ask whether an accepted alt text matches the image. Default on: the result
    # is only an optional note on an otherwise accepted figure (never a required decision,
    # never a status change), any failure leaves the figure as it is today, it costs about
    # $0.0001 per figure (2-3% of describing it), and the model's own confidence cannot
    # tell a wrong alt text from a right one (every real figure: 0.95-0.99), so without
    # it nothing ever points a reviewer at a factual error. Set false to turn it off.
    decisions_figure_verify: bool = True
    # Pre-registered rule (2026-10-08): a note when min(P(ok), 1 - P(factual error)) is
    # below this. Not calibrated on Harish's labels yet (docs/eval.md).
    decisions_figure_flag_below: float = Field(default=0.5, ge=0, le=1)
    # Equations: shadow mode only. P(meaning_changing) is recorded on the fix and counted
    # in the aggregates; it never changes a status, a confidence or a tier.
    decisions_equation_shadow: bool = True
    # Shadow only: P(meaning_changing) at or above this counts as "would flag" in the
    # aggregates and the eval (research value, tuned in-sample; not a gate).
    decisions_equation_flag_at: float = Field(default=0.2, ge=0, le=1)
    # A daily drift canary (ops/canary.py): ~20 fixed requests, at most once per UTC day; an
    # answer that moves by more than 0.02 logs an ERROR. Only the HTTP cron route runs it,
    # not `ops cron`, and not with MODEL_PROVIDER=anthropic.
    decisions_canary: bool = True

    # --- second automated check on Claude (T2-20; docs/steps.md "Second check on Claude")
    # The Decisions API above is OpenAI's, so under MODEL_PROVIDER=anthropic alt text and
    # equations had no second look. This one asks a different Claude model (not the one
    # that read the page), with a different prompt written as an audit (prompts
    # `check_figure.md`, `check_equation.md`), whether the proposal matches the image.
    #   off     - never asked. The default: the first real-model walkthrough (2026-11-09)
    #             showed the shadow check changed no output and cost about 16% of the spend;
    #   shadow  - asked and recorded (agreement is counted in the aggregates and the eval),
    #             nothing about the output changes. Turn it on for a measured run;
    #   enforce - figures only: a flagged alt text gets the optional note "a second
    #             automated check found a possible mismatch", as the Decisions check does.
    #             Never a required decision, never a status change. Equations stay shadow.
    claude_second_check: Literal["off", "shadow", "enforce"] = "off"
    # Must not be the model that read the page (the cheap and main models) for the check to
    # be independent; sonnet is neither by default.
    claude_check_model: str = "claude-sonnet-5-5"
    claude_check_effort: Effort = "low"
    # Which equations the check looks at: "accepted" (the proposals that reach a student
    # without a person's decision, which is what a second look is for; figures are always
    # only accepted ones) or "all" (also those already waiting for review: more spend, used
    # to measure the check against the first pass's own doubt).
    claude_check_scope: Literal["accepted", "all"] = "accepted"
    # A slow check is skipped (fail-open), it never holds up a conversion; no retries.
    claude_check_timeout_s: float = Field(default=45.0, gt=0)
    # Daily canary of the Claude check on fixed synthetic cases with known answers
    # (ops/claude_canary.py); about 12 requests, at most once per UTC day. Only the HTTP
    # cron route runs it, not `ops cron` (what production runs).
    claude_canary: bool = True
    # More cases than this answered against their known truth is drift (an ERROR line).
    claude_canary_max_misses: int = Field(default=1, ge=0)

    # --- cost and abuse limits (no defaults for the money ones on purpose)
    # MAX_USD_PER_JOB and MAX_USD_PER_PAGE: the values below are OpenAI's; with
    # MODEL_PROVIDER=anthropic, a value the environment does not set becomes the Claude
    # one (`PROVIDER_LIMIT_DEFAULTS`).
    daily_spend_cap_usd: float | None = Field(default=None, gt=0)
    per_user_daily_page_quota: int | None = Field(default=None, gt=0)
    # --- open sign-up (SIGNUP_MODE=open; docs/web.md "Sign-up modes"). The defaults are the
    # production values: they only apply in open mode, and the first three only to accounts
    # that were not invited ("open tier"). Invited people keep PER_USER_DAILY_PAGE_QUOTA.
    # Pages an open-tier account may submit per UTC day.
    open_tier_daily_page_quota: int = Field(default=150, gt=0)
    # Model reads from review (a marked equation region, a table cell read as maths) an
    # open-tier account may start per UTC day. Each one costs model spend that no page count
    # bounds. 0 turns them off for that tier.
    open_tier_daily_rereads: int = Field(default=30, ge=0)
    # New accounts the whole service takes per UTC day; sign-ups are paused for the rest of
    # the day once it is reached (people who already have an account are not affected). 0
    # pauses sign-up altogether.
    max_new_accounts_per_day: int = Field(default=100, ge=0)
    # Model spend per UTC day that jobs of open-tier accounts may use together. It is checked
    # in addition to DAILY_SPEND_CAP_USD (their spend counts toward that cap too), so
    # strangers can never use more than this of the instructors' budget. 0 closes it.
    open_tier_daily_spend_cap_usd: float = Field(default=4.0, ge=0)
    max_usd_per_job: float = Field(default=6.0, gt=0)
    # 1200: a 100-page document of our own densest test pages (equations, figures, tables on
    # most pages) made 652 calls with the offline client, and real Claude documents 2 to 2.7
    # a page (docs/deploy.md, "Sizing"); the old 400 would have stopped it at 61 pages.
    max_model_calls_per_job: int = Field(default=1200, gt=0)
    # A job's caps are also at most this much per page of the upload (web.worker.job_caps),
    # so a short document cannot use a long one's allowance. Measured average: about
    # $0.004 and a few calls per PDF page; these leave room for equation-dense pages.
    max_usd_per_page: float = Field(default=0.30, gt=0)
    max_model_calls_per_page: int = Field(default=80, gt=0)
    max_pages_per_job: int = Field(default=100, gt=0)
    max_upload_mb: int = Field(default=50, gt=0)
    # Larger than a conversion takes (MAX_PAGES_PER_JOB pages, MAX_UPLOAD_MB): a file up to
    # this many MB and pages is kept so the person can choose which pages to convert, in
    # parts that each fit (web/pending.py). Also the most one upload request may carry, files
    # together. The old 30 was chosen under Cloud Run's 32 MiB request limit; Railway documents no
    # request-size limit (docs/deploy-railway.md). Equal to the limits above, it
    # turns the feature off (the file is refused, as before).
    max_large_upload_mb: int = Field(default=100, gt=0)
    max_source_pages: int = Field(default=500, gt=0)
    # Word and PowerPoint uploads (T3-30): converted to a tagged PDF by LibreOffice in a
    # sandboxed child process (`web.office_convert`). Taken only when LibreOffice is
    # installed (the production image has it only when built with INSTALL_LIBREOFFICE=true,
    # docs/deploy.md); SOFFICE_PATH names the program when it is not `soffice` on PATH.
    office_input_enabled: bool = True
    soffice_path: str | None = None
    # How long LibreOffice may take for one file, in seconds (it is killed after that).
    office_timeout_s: float = Field(default=90.0, gt=0, le=300)
    # The most memory (MB) one source conversion may use in all, as `ops sandbox-probe` works it out
    # (a cgroup's limit, else tasks x address space each, `source.latexml.LIMITS`); the probe fails
    # with --require-latexml when it is more.
    source_sandbox_max_total_mb: int = Field(default=2048, gt=0)
    # The web process runs the sandbox probe itself in the background at start when LaTeXML is
    # installed (web/sandbox_status.py); LaTeX source features take effect only after a PASS.
    sandbox_probe_at_startup: bool = True
    sandbox_probe_timeout_s: int = Field(default=240, gt=0)
    # Uploads taken in at once per instance (one per user); see web/uploads.py.
    max_concurrent_uploads: int = Field(default=3, gt=0)
    # Stored bytes (web/storage.py): uploads live in Postgres on a volume of fixed size (5000 MB,
    # .railway/railway.ts), and with 50 and 100 MB uploads one person could fill it. Per person,
    # by tier: everything they have stored (sources, crops, results, kept large files); a new
    # upload that would pass it is refused. The open tier's 250 holds a 100 MB file kept for
    # choosing pages and a 50 MB part cut from it; with 100 new accounts a day the global cap
    # below, not these, protects the volume.
    storage_per_user_mb: int = Field(default=300, gt=0)
    storage_open_tier_mb: int = Field(default=250, gt=0)
    # Stored upload bytes of everybody: over it new uploads are refused until the hourly purge
    # has caught up. 2000 and not more: the daily backup restores the dump into a second
    # database on the same volume (`restore_check`), so the volume holds about twice the data
    # while it runs; 2000 MB of uploads twice over, plus overhead, stays inside 5000 MB.
    storage_global_max_mb: int = Field(default=2000, gt=0)

    # --- storage and retention
    database_url: str = "sqlite:///.local/readablestem.db"
    retention_hours: int = Field(default=24, gt=0)
    opt_in_retention_days: int = Field(default=30, gt=0)

    # --- web, sign-in and cron
    base_url: str = "http://localhost:8000"
    session_secret: SecretStr | None = None
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    # "allowlist" (the default): only people an admin added may sign in; anyone else is
    # refused and nothing about them is stored. "open": anyone with a verified identity may
    # sign in; the first sign-in creates the account (tier "open"), within the open-tier
    # limits above. An admin can still block a person in either mode.
    signup_mode: SignupMode = "allowlist"
    # Comma-separated emails created as allowed admins at startup (the allowlist itself
    # lives in the database; manage it with `readablestem users allow EMAIL`).
    admin_emails: str = ""
    # Local-only sign-in shortcut (any email, no password). Refused outside env=dev.
    dev_login_enabled: bool = False
    # Microsoft (Entra ID) sign-in, next to Google. Only accounts of the listed tenants
    # (directory ids, comma-separated in the environment) may use it; with no tenant
    # listed it is off, even when a client id is set. The allowlist still applies.
    ms_client_id: str | None = None
    ms_client_secret: SecretStr | None = None
    ms_allowed_tenants: Annotated[list[str], NoDecode] = Field(default_factory=list)
    # Sign in by an emailed one-time link (T3-10). OFF, and no email provider is wired in:
    # sending mail is a new data processor, which is Harish's decision.
    # Turning it on needs EMAIL_SENDER to name a registered sender
    # (`web.email_senders`); production refuses to start without one that is meant for it.
    email_login_enabled: bool = False
    email_sender: str | None = None
    # How long an emailed link works, in minutes. It works once.
    email_link_minutes: int = Field(default=15, ge=5, le=60)
    # Shared secret that a scheduler sends to /internal/cron/* (header X-Cron-Token). Production
    # does not call that route: its cron service runs `readablestem ops cron` instead.
    cron_token: SecretStr | None = None
    # Earlier SESSION_SECRET values, comma-separated, accepted for checking a session cookie
    # only (new cookies are signed with SESSION_SECRET). For rotating the secret without
    # signing everyone out: docs/security.md "Rotating the session secret".
    session_secret_previous: SecretStr | None = None
    # Run the background worker thread inside the web process (one web service).
    run_worker: bool = True
    worker_poll_s: float = Field(default=2.0, gt=0)
    # Where conversions run. "inline": the web process starts the worker thread (`run_worker`),
    # as always. "service": the web process starts none and the `readablestem worker` command,
    # a process of its own, converts (`web.worker_service`); the web process then reads the
    # worker's liveness, the model provider's health and the sandbox probe from `ops_heartbeat`
    # (`web.worker_rows`). Rolling back is this one setting.
    worker_mode: Literal["inline", "service"] = "inline"
    # How many conversions the `worker` command runs at once (`worker_mode=service`); the web
    # process's own worker thread is always one.
    worker_slots: int = Field(default=1, ge=1, le=8)
    # Load the table detector and the structure model when the worker starts (production
    # only), while it waits for its first job, instead of inside that job: 4-5 s off the
    # first conversion after every start. Only for a conversion run in the web process: the
    # conversion child (`conversion_memory_mb`) loads its own.
    preload_table_models: bool = True
    # Address-space cap, in MiB, of the child process a conversion runs in (twice the PDF's
    # size is added); past it the job fails "conversion_oom" and the web process is not
    # touched. The web process and its child share the host's RAM (web/isolated_convert.py).
    conversion_memory_mb: int = Field(default=3072, ge=1536, le=16384)
    # How many proxies in front of the app write the caller's address into the right-hand end
    # of X-Forwarded-For (web/abuse.py): 1 with the platform's front end alone (Railway,
    # Cloud Run), 2 with another proxy such as Cloudflare's as well, 0 with none (the peer
    # address is used and the header is ignored).
    trusted_proxy_hops: int = Field(default=1, ge=0, le=5)
    # The per-address and per-person rate limits (web/abuse.py). On by default and required in
    # production; only a local load test or a browser test server has a reason to turn it off.
    rate_limits_enabled: bool = True

    # --- public pages
    source_url: str = "https://github.com/harishm17/readablestem"
    contact_email: str | None = None
    # Where the footer's "Feedback" link goes (http or https). Unset: an email to
    # CONTACT_EMAIL. A form service here is a new data processor: name it in the privacy
    # notice before setting it.
    feedback_url: str | None = None
    # The two optional questions after a download ("Will you post this for students?",
    # "About how many minutes did this save?"), stored as usage events: they need
    # EVENTS_ENABLED too.
    feedback_questions_enabled: bool = True
    # Content-free usage events (`events` table: a name, a code, a number; never text).
    events_enabled: bool = True
    # Product analytics (web/analytics.py): PostHog, loaded and sent through this app's own
    # /m/ proxy; page views and a few named funnel events, no session replay, no autocapture,
    # no document content. OFF until the privacy notice says so (its "Cookies" section
    # currently promises no analytics); the script also runs only on readablestem.com.
    analytics_enabled: bool = False

    # --- handwriting: reader B (models/math_readers, docs/math-readers.md). A second reading
    # of one handwritten expression, made to differ from the page pass's. Both readers are OFF
    # and the pipeline calls one only when `image_pages_second_reader` names it. Each sends the
    # crop to a model provider, so a
    # production start is refused while one is on and the privacy notice does not name that
    # provider (`ops.launch.recipients_notice_problem`). Timeout and retries are
    # `model_timeout_s` and `model_max_retries`.
    # Claude reader (ANTHROPIC_API_KEY): another model than the page pass, a prompt of its own
    # and one high-resolution crop of the expression, with no page text.
    math_reader_claude_enabled: bool = False
    math_reader_claude_model: str = "claude-sonnet-5-5"
    math_reader_claude_effort: Effort = "medium"
    # OpenAI reader (OPENAI_API_KEY); the model must be priced in models/pricing.py.
    math_reader_openai_enabled: bool = False
    math_reader_openai_model: str = "gpt-6-luna"
    # Local reader (models/math_readers/local_reader.py): TexTeller on CPU, no key and no
    # network. Off, and not a recipient of anything (it is not in `math_readers_on`).
    # `math_reader_local_dir` holds the model files (`python -m
    # readablestem.models.math_readers.local_weights` fetches them; the image does at build
    # with INSTALL_MATH_READER=true). `_threads` caps ONNX Runtime's threads; `_time_s` is
    # one read's time budget (a read past it returns no candidates, outcome "timeout").
    math_reader_local_enabled: bool = False
    math_reader_local_dir: Path | None = None
    math_reader_local_threads: int = Field(default=2, ge=1, le=8)
    math_reader_local_time_s: float = Field(default=20.0, gt=0, le=300)
    # What all readers together may reserve and spend on one job, inside the job's own caps, so
    # second readings cannot starve the conversion (`BudgetExceeded("reader_usd")`: no second
    # reading, not a failed job).
    math_reader_max_usd_per_job: float = Field(default=0.5, gt=0, le=100)
    # Which reader reads each handwritten expression's crop a second time, to compare with the
    # page reading (`pipeline.image_page_reconcile`): "off", or the name of a reader that is
    # also enabled above. Where the two differ the review card offers the other reading as a
    # choice; where they agree the item is still a decision. Only "local" runs in the hosted
    # conversion child (it has no keys and no network); the others run where a caller passes
    # readers in (`convert_pdf(readers=...)`).
    image_pages_second_reader: Literal["off", "local", "claude", "openai"] = "off"
    # The most wall time all second readings of one job may take together; expressions past it
    # are left with a note and no second reading (a read has its own time budget besides).
    image_pages_second_reader_time_s: float = Field(default=120.0, gt=0, le=1800)

    # --- content features. Each is off by default in code until its eval
    # says it helps (which ones production turns on: ops/production.profile.toml);
    # ConversionOptions.from_settings reads them for every conversion.
    # Rebuild data tables as <table> (off: a detected table is kept as an image of the
    # table with a required decision, "table not rebuilt").
    feature_tables: bool = False
    # Long descriptions and data tables for complex figures, and the colour-only flag.
    feature_long_descriptions: bool = False
    # Keep coloured text (colours adjusted to 4.5:1 contrast) and note colour references.
    feature_colour: bool = False
    # Write marked runs of the text (`Element.runs`: struck text as `<del>`, said as
    # "deleted"). On since F-509 was measured (docs/layout.md "Struck text"); off is the
    # old shadow rollout: the runs are found and counted in the trace, not written. Once it
    # has been on in production for a release the off branch goes (content model, WS16.1).
    content_runs: bool = True
    # Per-course notation memory: hints for the equation step, spoken readings, bold
    # letters in running text as maths, "remember for this course" on the review screen.
    feature_notation_memory: bool = False
    # A page math pass proposes where each page's equations start and end, grounded in the
    # PDF's text layer (ADR 0006, pipeline/page_math.py). Off until a fresh held-out set says
    # it helps. `page_math_model` None: the cheap model.
    feature_page_math: bool = False
    page_math_model: str | None = None
    # Output limit of one page's call (thinking is allowed on top of it). 4096 loses the pages
    # that hold more than about fifty expressions: on 114 real arXiv pages the answer ran into
    # the limit on 25 of them (docs/eval-realworld.md); a cheap model's output costs little.
    # When the crop's reading and the page pass's agree, raise the equation's confidence to the
    # accept bar (pipeline/equation_step.py). Both readings share the page pass's span, so
    # agreement says the symbols are right and nothing about the span's ends: on 114 real arXiv
    # pages it let wrong-at-the-edges equations through without a decision (docs/eval-realworld.md).
    page_math_agreement_lift: bool = True
    page_math_max_output_tokens: int = Field(default=4096, ge=1024, le=32000)
    # A page witness (`pipeline/page_witness.py`, `witness_reconcile.py`): one call per maths page
    # to a strong model with the page image and the numbered text-layer rows, which reads every
    # formula on the page (table cells, captions and figure labels included) as LaTeX anchored
    # in the text layer. Its readings are a second witness beside the crop's: agreement is a
    # note only (errors are correlated: D2), a formula only the witness found becomes a new
    # element, a disagreement is a decision showing both readings. Off: the dev run (E1,
    # docs/eval-equation-round5.md) found no accuracy gain; nothing reads these settings while
    # the flag is off.
    feature_page_witness: bool = False
    page_witness_model: str = "claude-opus-5-5"
    # Output limit of one witness call (thinking is allowed on top of it): a dense page lists
    # a hundred formulas or more, and a call that ends at the limit is split in two.
    page_witness_max_output_tokens: int = Field(default=12288, ge=1024, le=32000)
    # The page audit (`pipeline/page_audit.py`): one request a page that compares the page
    # with its output and answers with codes and places. It runs only from `readablestem
    # eval page-audit` in this release; no conversion reads these settings.
    page_audit_model: str = "claude-sonnet-5-5"
    page_audit_max_output_tokens: int = Field(default=1500, ge=256, le=8000)
    # The most one page's audit may cost at worst (`pricing.estimate_max_cost_usd`). A page
    # whose request could cost more is not sent and is stored as "not audited". The worst
    # case counts every token the reply may use, thinking included: $0.05 to $0.09 for a page
    # that costs about one cent (2026-11-11).
    page_audit_max_usd_per_page: float = Field(default=0.10, gt=0, le=1.0)
    # Seconds one witness call may take, at least: a call that may write a long answer gets longer
    # (`models.base.send_timeout_s`: 30 s plus its output room, thinking included, at 60 tokens a
    # second: 269 s at the default output limit, more than this). A dense page with thinking takes
    # a minute or more (the E1 dev run saw 58 s answers and timeouts at `model_timeout_s`), and a
    # timeout is charged its whole worst-case reservation.
    page_witness_timeout_s: float = Field(default=240.0, gt=0, le=600)
    # Scanned and handwritten pages (`page_type`) can be read from an image of the page by one
    # vision call each and put into the document as elements that are all review items (ADR 0007,
    # pipeline/image_page.py). In the web app this flag only OFFERS the option: the upload form
    # shows "Convert scanned or handwritten pages", a job converts them only when its owner ticked
    # it (`Job.image_pages`), and a job without it keeps such pages as images marked "Not
    # converted", as before. For the CLI and the eval it turns the pass on for the whole run.
    # `image_pages_model` None: the main model.
    feature_image_pages: bool = False
    # The page reader (wave 16, `pipeline/page_reader*`): with it on, typed pages with maths and
    # (with `page_reader_scans`) the pages the image-page pass would read (a scan, handwriting,
    # a picture page) are read by one free-text call each
    # that gives the page as HTML in a closed vocabulary plus a page report, and land as one
    # `image_page.Built` per page. A page whose answer cannot be used goes the image-page way.
    # Off: nothing changes. It only matters where the image-pages pass runs
    # (`feature_image_pages` and the job's own choice). With it on, `page_reader_model` reads
    # the page and the figure close-up, and `_page_reader_measured` refuses a start whose model
    # and prompt version were never measured together, or a provider other than Anthropic.
    feature_page_reader: bool = False
    # Which pages the page reader takes besides typed pages with maths (route R2). Off (the
    # default): only those; every scanned, handwritten, picture or mixed page is read by the
    # image-page pass exactly as with the reader off, because the reader drops lines on scanned
    # pages without saying so (OP-46). On: the reader also takes the pages the image-page pass
    # would read. It matters only when `feature_page_reader` is on.
    page_reader_scans: bool = False
    # How the pages `page_reader_scans` adds (a scan or handwriting page) are read. Off (the
    # default): one whole-page picture, shrunk to what the API keeps (about 199 dpi on a letter
    # page). On: two halves at once, each drawn at the highest dpi at which it fits the API
    # unshrunk (about 280 dpi on a letter page), for the small writing and subscripts a scan of
    # 100 dpi leaves a patch or two high. Typed pages are unchanged. It sends the same page, in
    # two pictures, to the same provider, so it has no privacy row of its own; it matters only
    # with `page_reader_scans` (`pipeline.page_reader.half_frame`).
    page_reader_split_scans: bool = False
    # The model the page reader and its figure close-up use, not `main_model`: every
    # measurement was made on it (`pipeline.page_reader.MEASURED`). The image-page path keeps
    # `image_pages_model`.
    page_reader_model: str = "claude-sonnet-5-5"
    # LaTeX and Beamer source uploads (`readablestem.source`): a `.tex` file or a zip of a
    # project, converted by LaTeXML in a sandbox. Off until `readablestem ops sandbox-probe`
    # passes on the deployed image and the image was built with INSTALL_LATEXML (docs/security.md,
    # "Running uploaded TeX").
    feature_latex_source: bool = False
    # A .zip of documents is a batch: each PDF and each LaTeX project in it becomes a document
    # (`web/batch_intake.py`, docs/web.md "Zip of documents and the batch page").
    feature_batch_zip: bool = False
    # Beamer decks within LaTeX source: frames become sections, overlay steps follow the slide-deck
    # rules (docs/web.md, "LaTeX source"). Only with FEATURE_LATEX_SOURCE; off until real decks
    # have been looked at (the spike used decks written for it).
    feature_beamer_source: bool = False
    # Word (.docx) uploads read from the file itself, not from a LibreOffice PDF of it
    # (`source.docx_reader`): headings, lists, tables with their header rows and spans, footnotes,
    # links, the picture alt text the author wrote and the equations typed in Word (read exactly,
    # no model). pandoc runs in the sandbox, so it needs the same conditions as LaTeX source
    # (`FEATURE_LATEX_SOURCE` is not required, the sandbox and pandoc are). Off: a Word file goes
    # to the PDF route as before, which also stays the route for any file the reader cannot take
    # (it is refused or fails to start). On, the reader's result is the document; no PDF is made
    # and no second reading is compared with it (WS18.19 to WS18.21 are not built).
    feature_word_source: bool = False
    # A class link (`web.links`, WS27.2): the owner of a finished document makes one link that
    # lets whoever holds it read the published student version, with no sign-in, until an end
    # date at most 180 days away. OFF: no section on the share page, `/s/...` answers 404 and
    # no link can exist. Not to be turned on until the privacy, terms and limits pages say what
    # a link holder can see and the service has terms for publishing and a takedown contact
    # (docs/deploy-railway.md, "Before FEATURE_CLASS_LINK is turned on").
    feature_class_link: bool = False
    # Course grants (`web.shares`, WS27.1): the owner of a course gives a person (by the address
    # they sign in with) the right to view or review every document in it, now and later, from
    # the course page's "People" section. Needs `FEATURE_NOTATION_MEMORY` (the course pages).
    # OFF: no People section, its routes answer 404 for everyone, and a grant row gives no right
    # even if one exists. Not to be turned on until the public pages say who can see a document
    # (docs/deploy-railway.md, "Before FEATURE_COURSE_GRANTS is turned on").
    feature_course_grants: bool = False
    image_pages_model: str | None = None
    # Seconds the model may take to write one page, at least (a dense page is a few thousand
    # tokens; `model_timeout_s` is for a crop's short answer): a send whose output room needs
    # longer at 60 tokens a second gets that (`models.base.send_timeout_s`).
    image_pages_timeout_s: float = Field(default=180.0, gt=0)
    # Resolution of the page picture the model reads (long side capped at 2,576 px, where
    # Claude stops scaling a picture down).
    image_pages_dpi: int = Field(default=200, ge=72, le=400)
    # Compare each converted page's ink with the regions its blocks account for, and make
    # a stretch the reading left out a required decision (`pipeline.image_page_omission`).
    image_pages_omission_check: bool = True
    # ... and read the stretch from a picture of just that part, so that what the first reading
    # left out is converted (with its own decision) and not only flagged
    # (`image_page.recover_omissions`). Costs a request only for a page the check flags.
    image_pages_recover_omissions: bool = True
    # OFF until measured. On a handwritten page whose ink is vector (`page_type` says
    # handwritten and `ink_strokes` read strokes from it), draw the picture of each expression
    # from the strokes alone, black on white at high resolution, for the model and the review
    # screen (`pipeline.image_page_vector`). The earlier experiment found the model read clean
    # vector renders no better than scans (0.595 against 0.662 exact, n=74), and the picture
    # changes what the model and the student file see, so it needs a measurement on real ink
    # first (docs/eval-handwriting.md, "Checks from strokes").
    image_pages_vector_crops: bool = False
    # ... and check the reading against the strokes: a letter in the other case, a script lost,
    # added or moved, ink no block accounts for (`image_page_vector`). Each only adds a reason
    # or an omission note; the maths stays a required decision.
    image_pages_vector_checks: bool = True
    # Read each `medium` block that holds a formula a second time from a picture of that line
    # alone (`pipeline.image_page_check`) and record whether the two readings agree. Costs one
    # request for every few such lines. OFF until the measurement in docs/eval-handwriting.md
    # decides.
    image_pages_second_reading: bool = False
    # What a job that asked for its scanned and handwritten pages to be converted may spend, per
    # PDF page of the document, and at most per job. Measured with the main model: $0.106 a page
    # on the development pages, $0.136 on the real-world held-out papers (about $0.33 for the
    # densest), so $0.25 leaves room for a dense document (docs/eval-image-pages.md). It replaces
    # MAX_USD_PER_JOB and MAX_USD_PER_PAGE for such a job when it is larger; the daily caps and the
    # open-tier pool bound it all the same (`web.worker.job_caps`).
    image_pages_usd_per_page: float = Field(default=0.25, gt=0)
    image_pages_max_usd_per_job: float = Field(default=7.5, gt=0)
    # Write each converted equation's stored speech text (`pipeline.speech`, the reading
    # shown on the review screen) as the `alttext` attribute of its <math>. OFF until a
    # person has checked it with NVDA + MathCAT (and ideally JAWS and VoiceOver): some
    # screen readers read `alttext` in place of the maths structure, which would take
    # away navigation inside the equation. Steps: docs/mathml-alttext.md.
    mathml_alttext: bool = False

    # The web process keeps the review screen's page and region pictures it just made, so a page
    # asked for again does not start MuPDF again (`web.page_images.RenderCache`). The bound is
    # the bytes of the pictures: a 144 dpi page is 100 to 400 KB, so 32 MB holds a 100-page
    # review, and the web process on the small production plan has little memory to give. 0
    # keeps nothing.
    page_image_cache_mb: int = Field(default=32, ge=0, le=512)

    # --- tracing (off by default; never on for private-inputs/ runs)
    tracing_enabled: bool = False
    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_host: str | None = None

    log_level: str = "INFO"

    @field_validator("signup_mode", mode="before")
    @classmethod
    def _signup_mode(cls, value: object) -> object:
        """SIGNUP_MODE=Open and " open " are the same as "open"."""
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("admin_emails")
    @classmethod
    def _lower(cls, value: str) -> str:
        return value.strip().lower()

    @field_validator("anthropic_workspace_id")
    @classmethod
    def _workspace_id(cls, value: str | None) -> str | None:
        """A header value: one token of plain characters, or unset when blank."""
        if value is None or not value.strip():
            return None
        value = value.strip()
        if not re.fullmatch(r"[A-Za-z0-9_\-]{1,128}", value):
            raise ValueError("ANTHROPIC_WORKSPACE_ID must be a workspace id like wrkspc_...")
        return value

    @model_validator(mode="after")
    def _resolve_models(self) -> Settings:
        """With the Anthropic provider the role models are the Anthropic pair, and each must
        have a price (the spend limits cannot work without one)."""
        if self.model_provider != "anthropic":
            return self
        from readablestem.models.pricing import ANTHROPIC_MODELS, COSTED_ONLY

        roles = (
            ("ANTHROPIC_MAIN_MODEL", self.anthropic_main_model),
            ("ANTHROPIC_CHEAP_MODEL", self.anthropic_cheap_model),
        )
        unpriced = [f"{name}={model!r}" for name, model in roles if model not in ANTHROPIC_MODELS]
        if unpriced:
            raise ValueError(
                "no price for "
                + ", ".join(unpriced)
                + "; the Claude models with a price are "
                + ", ".join(sorted(ANTHROPIC_MODELS))
                + " (add others to models/pricing.py)"
            )
        untried = [f"{name}={model!r}" for name, model in roles if model in COSTED_ONLY]
        if untried:
            raise ValueError(
                ", ".join(untried)
                + ": the model has a price so that a recording can be costed with it, and"
                " the client's requests have not been tried against it (models/pricing.py)"
            )
        self.main_model = self.anthropic_main_model
        self.cheap_model = self.anthropic_cheap_model
        return self

    @model_validator(mode="after")
    def _page_reader_measured(self) -> Settings:
        """The page reader runs only on a (model, prompt version) pair that was measured, and
        only on Anthropic: web, worker and CLI all refuse to start otherwise, so a changed
        main model or an edited prompt cannot put an unmeasured reader in front of students."""
        if not self.feature_page_reader:
            return self
        from readablestem.pipeline import page_reader, page_reader_figures

        if self.model_provider != "anthropic":
            raise ValueError(
                "FEATURE_PAGE_READER needs MODEL_PROVIDER=anthropic "
                f"(it is {self.model_provider!r});"
                " the page reader was measured only on Claude"
            )
        for name, version, measured in (
            ("page reader", page_reader.PROMPT_VERSION, page_reader.MEASURED),
            ("figure close-up", page_reader_figures.PROMPT_VERSION, page_reader_figures.MEASURED),
        ):
            if (self.page_reader_model, version) not in measured:
                pairs = ", ".join(f"{m} with {v}" for m, v in sorted(measured))
                raise ValueError(
                    f"FEATURE_PAGE_READER: the {name} was never measured on "
                    f"PAGE_READER_MODEL={self.page_reader_model!r} with prompt {version}; "
                    f"the measured pairs are {pairs}"
                )
        return self

    @model_validator(mode="after")
    def _second_reader_enabled(self) -> Settings:
        """A second reader that is not enabled has no model files or key to read with."""
        name = self.image_pages_second_reader
        if name != "off" and not getattr(self, f"math_reader_{name}_enabled"):
            raise ValueError(
                f"IMAGE_PAGES_SECOND_READER={name} needs MATH_READER_{name.upper()}_ENABLED=true"
            )
        return self

    @model_validator(mode="after")
    def _provider_limits(self) -> Settings:
        """A job cap the environment did not set takes the provider's default. Written to
        `__dict__` so it does not count as set: `with_provider` then lets a switch back to
        the other provider bring that provider's default."""
        for name, value in PROVIDER_LIMIT_DEFAULTS[self.model_provider].items():
            if name not in self.model_fields_set:
                self.__dict__[name] = value
        return self

    @field_validator("feedback_url")
    @classmethod
    def _web_url(cls, value: str | None) -> str | None:
        """A link in every page footer: only a web address, never javascript: or data:."""
        if value is None or not value.strip():
            return None
        value = value.strip()
        if not re.match(r"https?://[^\s\"'<>]+$", value):
            raise ValueError("FEEDBACK_URL must be an http or https address")
        return value

    @field_validator("ms_allowed_tenants", mode="before")
    @classmethod
    def _tenant_list(cls, value: object) -> object:
        """ "id1, id2" (the environment) or a list -> lower-case ids, blanks dropped."""
        if isinstance(value, str):
            value = value.split(",")
        if isinstance(value, list | tuple):
            return [str(v).strip().lower() for v in value if str(v).strip()]
        return value

    @property
    def previous_session_secrets(self) -> list[str]:
        """`SESSION_SECRET_PREVIOUS` as a list (blank entries dropped)."""
        raw = (
            self.session_secret_previous.get_secret_value() if self.session_secret_previous else ""
        )
        return [part.strip() for part in raw.split(",") if part.strip()]

    @property
    def admin_email_list(self) -> list[str]:
        return [e.strip() for e in self.admin_emails.split(",") if e.strip()]

    @property
    def upload_limit_mb(self) -> int:
        """The most one upload request may carry, in MB: a file between `max_upload_mb` and
        this is kept for choosing its pages (never below `max_upload_mb`)."""
        return max(self.max_large_upload_mb, self.max_upload_mb)

    @property
    def upload_limit_bytes(self) -> int:
        return self.upload_limit_mb * 1024 * 1024

    @property
    def source_page_limit(self) -> int:
        """The most pages of a file that can be kept for choosing its pages (never below
        `max_pages_per_job`)."""
        return max(self.max_source_pages, self.max_pages_per_job)

    def image_pages_for(self, asked: bool) -> bool:
        """Whether a job that did (or did not) tick the image-pages box gets the pass: only
        where the deployment offers it (`FEATURE_IMAGE_PAGES`). The one rule; every place that
        reads a job's choice goes through here."""
        return bool(asked) and self.feature_image_pages

    def image_pages_estimate(self, pages: int) -> float:
        """What reading `pages` scanned or handwritten pages may cost, in dollars: the per-page
        setting times the pages, at most the per-job setting. The price the upload and the job
        page say, and the cap a job that asked for them gets (`web.worker.job_caps`)."""
        return min(self.image_pages_max_usd_per_job, pages * self.image_pages_usd_per_page)

    @property
    def signup_open(self) -> bool:
        """Anyone with a verified identity may sign in (`SIGNUP_MODE=open`)."""
        return self.signup_mode == "open"

    @property
    def ms_sign_in_enabled(self) -> bool:
        """Microsoft sign-in is offered: client id, secret and at least one tenant set."""
        return not (_blank(self.ms_client_id) or _blank(self.ms_client_secret)) and bool(
            self.ms_allowed_tenants
        )

    @property
    def fallback_for(self) -> dict[str, str]:
        """Fallback model per primary model: each of the two models covers the other."""
        return {self.main_model: self.cheap_model, self.cheap_model: self.main_model}

    def anthropic_effort_for(self, model: str) -> Effort:
        """The effort to ask `model` for: the main model's, else the cheap model's."""
        if model == self.claude_check_model and model not in {self.main_model, self.cheap_model}:
            return self.claude_check_effort
        return (
            self.anthropic_effort_main if model == self.main_model else self.anthropic_effort_cheap
        )

    def accept_confidence_for(self, model: str | None) -> float:
        """The confidence from which an answer of `model` is accepted without review."""
        if model is not None and model in self.accept_confidence_by_model:
            return self.accept_confidence_by_model[model]
        return self.auto_accept_confidence

    def require_anthropic_key(self) -> str:
        key = self.anthropic_api_key
        if key is None or not key.get_secret_value().strip():
            raise ConfigError("ANTHROPIC_API_KEY is not set (put it in .env; never commit it)")
        return key.get_secret_value().strip()

    def require_provider_key(self) -> str:
        """The key of the selected provider (MODEL_PROVIDER); raises `ConfigError` if unset."""
        if self.model_provider == "anthropic":
            return self.require_anthropic_key()
        return self.require_openai_key()

    @property
    def provider_key_name(self) -> str:
        return "ANTHROPIC_API_KEY" if self.model_provider == "anthropic" else "OPENAI_API_KEY"

    def require_openai_key(self) -> str:
        if self.openai_api_key is None or not self.openai_api_key.get_secret_value():
            raise ConfigError("OPENAI_API_KEY is not set (put it in .env; never commit it)")
        return self.openai_api_key.get_secret_value()

    @property
    def math_readers_on(self) -> list[str]:
        """The enabled reader B names (each sends the crop to its provider), fixed order."""
        return [
            name
            for name, on in (
                ("claude", self.math_reader_claude_enabled),
                ("openai", self.math_reader_openai_enabled),
            )
            if on
        ]

    def production_profile(self) -> Settings:
        """These settings with every behaviour setting at its production value (the production
        profile, `ops/production.profile.toml`); secrets, addresses and limits are kept. Evals
        run under it with `--profile production`; unit tests keep the code defaults."""
        from readablestem.ops.profile import load

        return load().apply(self)

    def check_production(self, profile: Profile | None = None) -> None:
        """Fail fast on a production start that would run without its safety limits.

        The Microsoft sign-in settings are checked in every environment: half of them set
        is always a mistake (`_check_microsoft`); so is the email sign-in without a sender.
        Last, the behaviour settings are compared with the production profile (`profile`, the
        shipped one when None; `ops.profile.check_start`): each one that differs is logged by
        name, and the start is refused only when the profile is confirmed.
        """
        self._check_microsoft()
        self._check_email_login()
        if self.env != "prod":
            if self.dev_login_enabled and self.env not in {"dev", "test"}:
                raise ConfigError("DEV_LOGIN_ENABLED is only allowed with ENV=dev or test")
            return
        missing = [
            name
            for name, value in [
                ("DAILY_SPEND_CAP_USD", self.daily_spend_cap_usd),
                ("PER_USER_DAILY_PAGE_QUOTA", self.per_user_daily_page_quota),
                ("SESSION_SECRET", self.session_secret),
                ("GOOGLE_CLIENT_ID", self.google_client_id),
                ("GOOGLE_CLIENT_SECRET", self.google_client_secret),
                ("CRON_TOKEN", self.cron_token),
                (self.provider_key_name, self.provider_key()),
                ("CONTACT_EMAIL", self.contact_email),
            ]
            if _blank(value)
        ]
        if missing:
            raise ConfigError("production start refused; missing: " + ", ".join(missing))
        cron = self.cron_token.get_secret_value() if self.cron_token else ""
        if len(cron) < MIN_CRON_TOKEN_CHARS:
            raise ConfigError(
                f"CRON_TOKEN must be at least {MIN_CRON_TOKEN_CHARS} characters in production"
            )
        if self.analytics_enabled:
            from readablestem.ops.launch import analytics_notice_problem

            if (problem := analytics_notice_problem(self)) is not None:
                raise ConfigError(
                    f"ANALYTICS_ENABLED=true is refused in production: {problem}. "
                    "Update the notice (web/templates/privacy.html) first"
                )
        if self.math_readers_on:
            from readablestem.ops.launch import recipients_notice_problem

            if (problem := recipients_notice_problem(self)) is not None:
                raise ConfigError(
                    "a handwriting reader (MATH_READER_CLAUDE_ENABLED, "
                    f"MATH_READER_OPENAI_ENABLED) is refused in production: {problem}. "
                    "Update the notice (web/templates/privacy.html) and the vendor sheet "
                    "(docs/vendor-information.md) first"
                )
        # What the settings send to a model, and what the notice says is stored and deleted:
        # every kind of material that is on must be stated on the rendered privacy notice
        # and the vendor line, with the day it was first stated, and every statement about
        # storage must match its setting (`ops.launch`).
        from readablestem.ops.launch import privacy_claim_problems, sent_material_problems

        if problems := sent_material_problems(self) + privacy_claim_problems(self):
            raise ConfigError(
                "production start refused: "
                + "; ".join(problems)
                + ". State it on the page (web/templates/privacy.html, web/recipients.py) first"
            )
        if self.image_pages_second_reader != "off":
            from readablestem.ops.launch import second_reader_problem

            if (problem := second_reader_problem(self)) is not None:
                raise ConfigError(f"production start refused: {problem}")
        if self.dev_login_enabled:
            raise ConfigError("DEV_LOGIN_ENABLED must be false in production")
        if self.fake_models:
            raise ConfigError("FAKE_MODELS must be false in production")
        if self.model_answers_file is not None:
            raise ConfigError("MODEL_ANSWERS_FILE must be unset in production")
        if not self.rate_limits_enabled:
            raise ConfigError("RATE_LIMITS_ENABLED must be true in production")
        if self.database_url.startswith("sqlite"):
            raise ConfigError("production needs Postgres (DATABASE_URL=postgresql+psycopg://...)")
        if not self.base_url.startswith("https://"):
            raise ConfigError("BASE_URL must be https in production")
        from readablestem.ops.limits import spend_findings

        errors = [f.text for f in spend_findings(self) if f.severity == "error"]
        if errors:
            raise ConfigError("production start refused; spend limits: " + "; ".join(errors))
        from readablestem.ops.profile import check_start

        check_start(self, profile)

    def provider_key(self) -> SecretStr | None:
        return self.anthropic_api_key if self.model_provider == "anthropic" else self.openai_api_key

    def _check_email_login(self) -> None:
        """EMAIL_LOGIN_ENABLED needs a configured sender (in production, a real one)."""
        from readablestem.web.email_senders import sender_problem

        problem = sender_problem(self)
        if problem is not None:
            raise ConfigError(problem)

    def _check_microsoft(self) -> None:
        """A client id needs its secret; a secret needs the tenants it may sign in from
        (an empty list would quietly turn the sign-in off); tenants are directory ids."""
        has_id, has_secret = not _blank(self.ms_client_id), not _blank(self.ms_client_secret)
        if has_id and not has_secret:
            raise ConfigError("MS_CLIENT_ID is set but MS_CLIENT_SECRET is not")
        if has_secret and not has_id:
            raise ConfigError("MS_CLIENT_SECRET is set but MS_CLIENT_ID is not")
        if has_secret and not self.ms_allowed_tenants:
            raise ConfigError("MS_CLIENT_SECRET is set but MS_ALLOWED_TENANTS lists no tenant")
        bad = [t for t in self.ms_allowed_tenants if not _TENANT_ID.fullmatch(t)]
        if bad:
            raise ConfigError(
                "MS_ALLOWED_TENANTS must list directory (tenant) ids, like "
                "00000000-0000-0000-0000-000000000000"
            )


# An Entra ID directory (tenant) id: a GUID. "common" and "organizations" are not tenants.
_TENANT_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def _blank(value: object) -> bool:
    """None, "", whitespace, or a SecretStr holding one of those."""
    if isinstance(value, SecretStr):
        value = value.get_secret_value()
    return value is None or (isinstance(value, str) and not value.strip())


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def with_provider(
    base: Settings,
    provider: Provider | None = None,
    *,
    main_model: str | None = None,
    cheap_model: str | None = None,
) -> Settings:
    """`base` with another provider and/or other role models, for one eval or proof run.

    `main_model` and `cheap_model` name models of the provider the result uses. Everything
    else (keys, limits, flags) is copied. With no change asked for, `base` itself is returned.
    """
    if provider is None and main_model is None and cheap_model is None:
        return base
    chosen = provider or base.model_provider
    # A cap that was only a provider default is left out, so the new provider's applies.
    unset = {n for n in PROVIDER_LIMIT_DEFAULTS["openai"] if n not in base.model_fields_set}
    values = base.model_dump(exclude={"main_model", "cheap_model"} | unset)
    values["model_provider"] = chosen
    if chosen == "anthropic":
        if main_model:
            values["anthropic_main_model"] = main_model
        if cheap_model:
            values["anthropic_cheap_model"] = cheap_model
    else:
        if main_model:
            values["main_model"] = main_model
        if cheap_model:
            values["cheap_model"] = cheap_model
    return Settings(**values)
