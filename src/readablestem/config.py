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
from typing import TYPE_CHECKING, Annotated, Literal, cast, get_args

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

if TYPE_CHECKING:
    from readablestem.ops.profile import Profile

# The OpenAI pair Harish chose on 2026-10-07 (ADR 0002), used when MODEL_PROVIDER=openai.
# Each model is the other's fallback.
MAIN_MODEL = "gpt-6.1-sol"
CHEAP_MODEL = "gpt-6-luna"
# The Claude models used when MODEL_PROVIDER=anthropic (the default, as in production):
# the main model reads first, and each is the other's fallback, as with the OpenAI pair.
ANTHROPIC_MAIN_MODEL = "claude-opus-5-6"
ANTHROPIC_CHEAP_MODEL = "claude-sonnet-5-6"
# The page reader and its figure close-up, whatever the pair above is set to: the model they
# may run on (`pipeline.page_reader.MEASURED`).
PAGE_READER_MODEL = "claude-sonnet-5-6"
Provider = Literal["openai", "anthropic"]
# Who may sign in (`Settings.signup_mode`, docs/web.md "Sign-up modes"): "allowlist" admits
# only people an admin added; "open" admits anyone whose Google (or allowed Microsoft)
# identity is verified, with smaller daily limits for those who were not invited.
SignupMode = Literal["allowlist", "open"]
# The job spend caps differ by provider, because a call's worst-case reservation does: about
# $0.03 on gpt-6.1-sol, about $0.22 on claude-opus-5-6 (a figure's long description, a
# 2,048-token thinking allowance and the crop's size). Up to `model_concurrency` (8) calls are
# held at once; a one-page job holds as many as its cap allows, four on Claude
# (`ops.limits.affordable_concurrency`). Used for a cap
# the environment does not set (`Settings._provider_limits`); the measurements and the
# reasoning are in docs/deploy.md, "Spend limits".
PROVIDER_LIMIT_DEFAULTS: dict[str, dict[str, float]] = {
    "openai": {"max_usd_per_job": 6.0, "max_usd_per_page": 0.30},
    "anthropic": {"max_usd_per_job": 6.0, "max_usd_per_page": 1.0},
}
Effort = Literal["low", "medium", "high", "xhigh", "max"]
# The steps whose model can be set on its own (`Settings.anthropic_step_models`).
ModelStep = Literal["equation", "figure", "table", "page_order", "page_reader", "second_look"]


# The Postgres volume in production (`postgresVolume` in .railway/railway.ts); raise both together.
POSTGRES_VOLUME_MB = 5000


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
    # Which provider answers the model requests. "anthropic" (the default)
    # uses ANTHROPIC_API_KEY with ANTHROPIC_MAIN_MODEL / ANTHROPIC_CHEAP_MODEL; "openai" uses
    # OPENAI_API_KEY with MAIN_MODEL / CHEAP_MODEL. Either way the rest of the code reads
    # `main_model` and `cheap_model`: with "anthropic" they are set from the Anthropic pair
    # (`_resolve_models`), and MAIN_MODEL / CHEAP_MODEL are ignored.
    model_provider: Provider = "anthropic"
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
    # How hard the Claude models think (`output_config.effort`). They cannot
    # turn thinking off, so effort is the control; the cheap model is asked to be less
    # careful than the main one and any other.
    anthropic_effort_main: Effort = "medium"
    anthropic_effort_cheap: Effort = "low"
    # A model of its own for one step, with its effort after a colon when the step's own is not
    # wanted: ANTHROPIC_STEP_MODELS={"figure": "claude-opus-5-6:high"}. A step it does not name
    # keeps its role's model (`model_for`). The main model is such a model's fallback.
    anthropic_step_models: dict[ModelStep, str] = Field(default_factory=dict)
    # Effort of the image page pass (ADR 0007). Unset: `pipeline.image_page.DEFAULT_EFFORT`.
    anthropic_effort_image_pages: Effort | None = None
    # The fixed untrusted-text notice rides in the cached system block instead of in every
    # request's user message (T3-23). Claude only. On by default: the same answers on the
    # development sets, 6-10% less per call once the cache is warm (docs/eval.md "Model cost").
    anthropic_notice_in_system: bool = True
    # The table search without its time limit (pipeline.tables.DetectorBudget), for evals and
    # replays only (eval.measure.replay_settings): a score must not depend on how busy the
    # machine was. A job keeps the limit; a page it stops is listed in the job's facts.
    table_search_unlimited: bool = False
    # A figure crop is scaled down to this many pixels on its long side before it goes to the
    # model (T3-24); review and the HTML keep the full crop. None: sent as it is.
    figure_model_max_edge_px: int | None = Field(default=None, ge=256)
    # Seconds one model send may take, at least: a send that may write a long answer gets longer
    # (`models.base.send_timeout_s`: 30 s plus its output limit, thinking included, at 60 tokens a
    # second; a table's 16,384 tokens get about 5 minutes).
    model_timeout_s: float = Field(default=60.0, gt=0)
    model_max_retries: int = Field(default=2, ge=0, le=5)
    # How many equation, figure and table steps of one conversion run at once (model calls
    # are I/O-bound; each holds a worst-case spend reservation while its request is out).
    # 8 shortens a dense document by about 40% against 4 (docs/deploy.md, "Concurrency").
    # The web worker lowers it for a job whose caps could not hold that many reservations
    # (`ops.limits.affordable_concurrency`), and a 429 pauses every request of the process
    # for the provider's retry-after (`models.base.RateGate`). Eval runs keep
    # their own registered setting (4); this one is for the app and the convert command.
    model_concurrency: int = Field(default=8, ge=1, le=16)
    # An equation only the fallback model could read asks a person when its confidence is lower.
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
    # nothing. Ignored with FAKE_MODELS. Refused in production. MODEL_ANSWERS_LIVE_USD
    # bounds what one process pays for answers the file lacks: past it a miss is refused.
    model_answers_file: Path | None = None
    model_answers_offline: bool = False
    model_answers_live_usd: float | None = Field(default=None, ge=0)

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
    # The part of that pool one open-tier account may use per UTC day, so one person cannot
    # take the whole of it. A document that reaches it keeps every page: the pages left are
    # converted without the model and can be asked again the next day.
    open_tier_user_daily_spend_cap_usd: float = Field(default=1.0, gt=0)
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
    # together. Railway documents no request-size limit (docs/deploy-railway.md). Equal to the
    # limits above, it turns the feature off (the file is refused, as before).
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
    # The database's size (`storage.database_bytes`): over it new uploads are refused until the
    # hourly purge has caught up. 40% of the volume and not more: the daily backup restores the
    # dump into a second database on the same volume (`restore_check`), so the volume holds the
    # database twice while it runs, plus the write-ahead log; two copies at 40% leave a fifth of
    # the volume for that and for the results of conversions already running.
    storage_global_max_mb: int = Field(default=POSTGRES_VOLUME_MB * 40 // 100, gt=0)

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
    # Earlier SESSION_SECRET values, comma-separated, accepted for checking a session cookie
    # only (new cookies are signed with SESSION_SECRET). For rotating the secret without
    # signing everyone out: docs/security.md "Rotating the session secret".
    session_secret_previous: SecretStr | None = None
    # Run the background worker thread inside the web process (one web service).
    run_worker: bool = True
    worker_poll_s: float = Field(default=2.0, gt=0)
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
    # of X-Forwarded-For (web/abuse.py): 1 with the platform's front end alone
    # (Railway), 2 with another proxy such as Cloudflare's as well, 0 with none (the peer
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

    # --- content features. Each is off by default in code until its eval says it helps (which
    # ones production turns on: ops/production.profile.toml). The page reader's three are on, as
    # in production, so that the CLI, the tests and the evals run the product people get.
    # Scanned and handwritten pages (`page_type`) can be read from an image of the page by one
    # vision call each and put into the document as elements that are all review items (ADR 0007,
    # pipeline/image_page.py). In the web app this flag only OFFERS the option: the upload form
    # shows "Convert scanned or handwritten pages", a job converts them only when its owner ticked
    # it (`Job.image_pages`), and a job without it keeps such pages as images marked "Not
    # converted", as before. For the CLI and the eval it turns the pass on for the whole run.
    # `image_pages_model` None: the main model.
    feature_image_pages: bool = False
    # The page reader (wave 16, `pipeline/page_reader*`): with it on, typed pages with maths,
    # (with `page_reader_typed_pages`) every other typed page and (with `page_reader_scans`) the
    # pages the image-page pass would read (a scan, handwriting, a picture page) are read by one
    # free-text call each that gives the page as HTML in a closed vocabulary plus a page report,
    # and land as one `image_page.Built` per page. A page whose answer cannot be used goes the
    # image-page way; a typed one stays as layout read it.
    # Off: layout reads every typed page. `model_for("page_reader")` reads the page and the
    # figure close-up, and `_page_reader_measured` refuses a start whose model and prompt version
    # were never measured together. It runs on Claude only: with another provider it is off
    # unless the setting asks for it, which is refused.
    feature_page_reader: bool = True
    # Which pages the page reader takes besides typed pages with maths (route R2). Off: every
    # scanned, handwritten, picture or mixed page is read by the image-page pass exactly as with
    # the reader off. On: the reader also takes the pages the image-page pass would read, where
    # that pass runs (`feature_image_pages` and the job's own choice). It matters only when
    # `feature_page_reader` is on.
    page_reader_scans: bool = True
    # Every typed page (route R3, `reader_route`). Off: of the typed pages only those with maths
    # are the reader's, and layout reads the rest. On: the reader takes every typed page that has
    # something on it, whatever `page_reader_scans` and the job's choice say. It sends
    # pictures of pages the privacy notice did not name before, so it has its own row
    # (`web.recipients`, `page_reader_typed`), and a production start with it on is refused before
    # the day that row names. It matters only when `feature_page_reader` is on.
    page_reader_typed_pages: bool = True
    # The second look (`pipeline.second_look`): once a document is built, each page read from its
    # picture is compared with that picture again, and what would mislead a student becomes a
    # required decision. About 2 cents a page. It matters only with `feature_page_reader` on.
    feature_second_look: bool = False
    # LaTeX source uploads (`readablestem.source`): a `.tex` file or a zip of a
    # project, converted by LaTeXML in a sandbox. Off until `readablestem ops sandbox-probe`
    # passes on the deployed image and the image was built with INSTALL_LATEXML (docs/security.md,
    # "Running uploaded TeX").
    feature_latex_source: bool = False
    # Word (.docx) uploads read from the file itself, not from a LibreOffice PDF of it
    # (`source.docx_reader`): headings, lists, tables with their header rows and spans, footnotes,
    # links, the picture alt text the author wrote and the equations typed in Word (read exactly,
    # no model). pandoc runs in the sandbox, so it needs the same conditions as LaTeX source
    # (`FEATURE_LATEX_SOURCE` is not required, the sandbox and pandoc are). Off: a Word file goes
    # to the PDF route as before, which also stays the route for any file the reader cannot take
    # (it is refused or fails to start). On, the reader's result is the document; no PDF is made
    # and no second reading is compared with it (WS18.19 to WS18.21 are not built).
    feature_word_source: bool = False
    # Course grants (`web.shares`, WS27.1): the owner of a course gives a person (by the address
    # they sign in with) the right to view or review every document in it, now and later, from
    # the course page's "People" section.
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
    # On a handwritten page whose ink is vector (`page_type` says handwritten and `ink_strokes`
    # read strokes from it), make that comparison with the strokes, which sees pale ink
    # (`image_page_vector`).
    image_pages_vector_checks: bool = True
    # What a job that asked for its scanned and handwritten pages to be converted may spend, per
    # PDF page of the document, and at most per job. Measured with the main model: $0.106 a page
    # on the development pages, $0.136 on the real-world held-out papers (about $0.33 for the
    # densest), so $0.25 leaves room for a dense document (docs/eval-image-pages.md). It replaces
    # MAX_USD_PER_JOB and MAX_USD_PER_PAGE for such a job when it is larger; the daily caps and the
    # open-tier pool bound it all the same (`web.worker.job_caps`).
    image_pages_usd_per_page: float = Field(default=0.25, gt=0)
    image_pages_max_usd_per_job: float = Field(default=7.5, gt=0)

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
            *(
                (f"ANTHROPIC_STEP_MODELS {step}", self._step_model(step)[0])
                for step in self.anthropic_step_models
            ),
            *([("IMAGE_PAGES_MODEL", self.image_pages_model)] if self.image_pages_model else []),
        )
        for step in self.anthropic_step_models:
            effort = self._step_model(step)[1]
            if effort and effort not in get_args(Effort):
                raise ValueError(f"ANTHROPIC_STEP_MODELS {step}: no effort {effort!r}")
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
                + ": priced only so that recordings made with it can be costed, and not used"
                " (models/pricing.py)"
            )
        self.main_model = self.anthropic_main_model
        self.cheap_model = self.anthropic_cheap_model
        return self

    @model_validator(mode="after")
    def _page_reader_measured(self) -> Settings:
        """The page reader runs only on a (model, prompt version) pair that was measured, and
        only on Anthropic: web, worker and CLI all refuse to start otherwise, so a changed
        main model or an edited prompt cannot put an unmeasured reader in front of students.
        With another provider the default is off, and with the reader off so are the defaults of
        the pages it takes: the privacy notice says what is sent from these three. (As in
        `_provider_limits`, a default changed here does not count as set.)"""
        if self.model_provider != "anthropic" and (
            "feature_page_reader" not in self.model_fields_set
        ):
            self.__dict__["feature_page_reader"] = False
        if not self.feature_page_reader:
            for pages in {"page_reader_scans", "page_reader_typed_pages"} - self.model_fields_set:
                self.__dict__[pages] = False
            return self
        from readablestem.pipeline import page_reader, page_reader_figures

        if self.model_provider != "anthropic":
            raise ValueError(
                "FEATURE_PAGE_READER needs MODEL_PROVIDER=anthropic "
                f"(it is {self.model_provider!r});"
                " the page reader was measured only on Claude"
            )
        model = self.model_for("page_reader")
        effort = self.anthropic_effort_for("page_reader", model, page_reader.EFFORT)
        for name, version, measured in (
            ("page reader", page_reader.PROMPT_VERSION, page_reader.MEASURED),
            ("figure close-up", page_reader_figures.PROMPT_VERSION, page_reader_figures.MEASURED),
        ):
            if (model, version) not in measured or effort != page_reader.EFFORT:
                pairs = ", ".join(f"{m} with {v}" for m, v in sorted(measured))
                raise ValueError(
                    f"FEATURE_PAGE_READER: the {name} was never measured on "
                    f"{model!r} at effort {effort!r} with prompt {version}; "
                    f"the measured pairs, at {page_reader.EFFORT!r}, are {pairs}"
                )
        return self

    @model_validator(mode="after")
    def _second_look_measured(self) -> Settings:
        """The same rule for the second look: only the measured model, prompt and effort."""
        if not (self.feature_page_reader and self.feature_second_look):
            return self
        from readablestem.pipeline import second_look

        model = self.model_for("second_look")
        effort = self.anthropic_effort_for("second_look", model, second_look.EFFORT)
        if (model, second_look.PROMPT_VERSION) not in second_look.MEASURED or (
            effort != second_look.EFFORT
        ):
            raise ValueError(
                f"FEATURE_SECOND_LOOK was never measured on {model!r} at effort {effort!r} "
                f"with prompt {second_look.PROMPT_VERSION}"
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
        """Fallback model per primary model: each of the two models covers the other, and the
        main model covers one set for a step."""
        return {
            **{self._step_model(s)[0]: self.main_model for s in self.anthropic_step_models},
            self.main_model: self.cheap_model,
            self.cheap_model: self.main_model,
        }

    def _step_model(self, step: ModelStep) -> tuple[str, str]:
        """The model and the effort set for `step`; "" for what is not set."""
        if self.model_provider != "anthropic":
            return "", ""
        model, _, effort = self.anthropic_step_models.get(step, "").partition(":")
        return model, effort

    def model_for(self, step: ModelStep) -> str:
        """The model `step` asks first: the one set for it, else its role's."""
        role = {
            "page_order": self.cheap_model,
            "page_reader": PAGE_READER_MODEL,
            "second_look": PAGE_READER_MODEL,
        }
        return self._step_model(step)[0] or role.get(step, self.main_model)

    def anthropic_effort_for(self, step: str, model: str, own: str | None) -> str:
        """The effort to ask `model` for in `step`: the one set with the step's model, else
        the request's `own`, else the cheap model's or, for any other, the main model's."""
        name = "page_reader" if step == "page_reader_figure" else step
        if name in get_args(ModelStep):
            wanted, effort = self._step_model(cast(ModelStep, name))
            if effort and wanted == model:
                return effort
        cheap = model == self.cheap_model != self.main_model
        return own or (self.anthropic_effort_cheap if cheap else self.anthropic_effort_main)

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

    def production_profile(self) -> Settings:
        """These settings with every behaviour setting at its production value (the production
        profile, `ops/production.profile.toml`); secrets, addresses and limits are kept. Evals
        run under it with `--profile production`; unit tests keep the code defaults."""
        from readablestem.ops.profile import load

        return load().apply(self)

    def check_production(self, profile: Profile | None = None) -> None:
        """Fail fast on a production start that would run without its safety limits.

        The Microsoft sign-in settings are checked in every environment: half of them set
        is always a mistake (`_check_microsoft`).
        Last, the behaviour settings are compared with the production profile (`profile`, the
        shipped one when None; `ops.profile.check_start`): each one that differs is logged by
        name, and the start is refused only when the profile is confirmed.
        """
        self._check_microsoft()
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
                (self.provider_key_name, self.provider_key()),
                ("CONTACT_EMAIL", self.contact_email),
            ]
            if _blank(value)
        ]
        if missing:
            raise ConfigError("production start refused; missing: " + ", ".join(missing))
        if self.analytics_enabled:
            from readablestem.ops.launch import analytics_notice_problem

            if (problem := analytics_notice_problem(self)) is not None:
                raise ConfigError(
                    f"ANALYTICS_ENABLED=true is refused in production: {problem}. "
                    "Update the notice (web/templates/privacy.html) first"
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
    """`base` with another provider and/or other role models, for one eval run.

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
