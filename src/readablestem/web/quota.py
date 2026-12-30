"""Per-user daily page quota (abuse limit), counted at upload time.

One `quota_days` row per (user, UTC day). Pages are added with a single conditional
UPDATE (`... WHERE pages + n <= quota`), so two uploads racing each other cannot both
squeeze under the limit: the database decides, not a read-then-write in Python.

Pages are not refunded when a job fails or is deleted: the quota limits what a user can
submit, and refunds would let a failing upload be retried without bound. There are three
exceptions, all on the day the pages were counted (`give_back_pages`). A document canceled
before a worker began it; converting it again counts its pages again (`routes.jobs.retry_job`).
A LaTeX or Word file that stopped before any model work (`outcome.SOURCE_STOPS_GIVEN_BACK`): no
page of it was converted, and the message tells the person to upload the PDF, which counts its
own pages. One that used up its time or memory, or ran longer than `worker.SOURCE_STOP_FREE_S`,
stays counted, so that the quota still bounds those, and so does one that had asked a model in an
earlier try. And a document the conversion fails because every page is scanned or handwritten
(`pdf_probe.IMAGE_PAGE_REFUSALS`, `worker.Worker._finish_failed`, in the transaction that marks
the job failed): the upload refuses the same file without counting any page when its probe can
tell inside its allowance of path items (`page_type.PROBE_MAX_ITEMS`), so what the person pays
must not depend on whether it could. Neither of the last two gives a way to retry without bound:
the file is an accepted upload for the per-person rate rule (`web.abuse` `upload_user`, 15 or 60
in 10 minutes by tier; only a refusal in the request gives that count back), and such a file is
not offered "Try again". Running the same job again counts nothing: "Try again", "Convert it again"
and "Convert the missing items" (`web.retry`) send no new file, and the file's pages were
counted when it was uploaded; each is bounded by the job's own spend caps and by the tries or
versions it is offered for.

The same row counts the model reads started from the review screen on a person's documents
(`try_consume_reread`: a region marked as an equation, a table cell read as maths, "Read
again" on an equation; an open-tier account has an allowance, an invited one only the count),
and one `signup_days` row per UTC day counts the accounts open
sign-up made (`try_take_signup`). All three are one conditional UPDATE, so the database
decides who is over the limit. A page and a sign-up are not given back: what is counted is
what was asked for. A read that comes back with nothing is given back
(`give_back_reread`). Which limit a person has depends on their tier (`web.access`).
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from markupsafe import Markup
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from readablestem.web.database import insert_ignore, rowcount
from readablestem.web.db import QuotaDay, SignupDay
from readablestem.web.logsafe import log_event

logger = logging.getLogger(__name__)


# The rule, in a few words for every page that shows an allowance; no page types it again. It
# says what the code does and no more: a document canceled before a worker began it gives its
# pages back on the day of the upload (`give_back_pages`, `routes.jobs.cancel_job`); a canceled
# one a worker began, a deleted one and a failed one give nothing back, but for a file read from
# its source that stopped early (`worker.Worker._finish_failed`). (Where scans are not read, a
# file of only scans does as well.)
def pages_rule(*, latex: bool, word: bool) -> str:
    """`latex`, `word`: this server reads such a file itself (`AppContext.latex_source_on`,
    `word_source_on`). A Word file LibreOffice turns into a PDF is a PDF here: it stays counted."""
    kinds = " or ".join(name for name, on in (("LaTeX", latex), ("Word", word)) if on)
    if not kinds:
        return (
            "Pages count when you upload. They are returned the same day if you cancel before the "
            "conversion starts. Failed or deleted documents still count."
        )
    return (
        "Pages count when you upload. They are returned the same day if you cancel before the "
        f"conversion starts, or if a {kinds} file cannot be converted, unless it took too much "
        "time or memory. Other failed documents and deleted ones still count."
    )


def allowance_phrase(
    used: int, total: int | None, unit: str, resets_at: str | Markup | None = None
) -> str:
    """One allowance in one order, used then total then left: "0 of 150 pages used today,
    150 left. Resets at 4:00 PM." `unit` is the singular ("page", "model read"); `resets_at`
    is the time already written for the page (the `utc` filter's `<time>` or plain text).
    With no total: "12 pages used today, no limit set." Never "left of total"."""
    plural = unit if total == 1 else f"{unit}s"
    if total is None:
        text = f"{used} {unit if used == 1 else unit + 's'} used today, no limit set."
    else:
        text = f"{used} of {total} {plural} used today, {max(0, total - used)} left."
    if resets_at:
        return Markup("{} Resets {}.").format(text, resets_at)
    return text


def pages_today(
    covered: int | None, quota: int | None, left: int | None, resets_at: str | Markup, rule: str
) -> str:
    """How many pages a person can still convert today, as the one number that ends first: what a
    new account's share of the day's money still pays for (`covered`: `deps.pages_covered`), or
    the page limit (`left` of `quota`), with its `rule` (`pages_rule`)."""
    if covered is not None and (left is None or covered < left):
        pages = "no more pages" if not covered else "about 1 more page"
        if covered > 1:
            pages = f"about {covered} more pages"
        dense = ", fewer if they are dense with equations" if covered > 1 else ""
        return Markup("You can convert {} today{}. Resets {}.").format(pages, dense, resets_at)
    if quota is None or left is None:
        return "No limit set."
    return Markup("{} {}").format(allowance_phrase(quota - left, quota, "page", resets_at), rule)


def part_read_today(pages: int, covered: int | None, resets_at: str | Markup) -> str:
    """Said before the pages are read when the account's money does not cover all of them; ""
    when it does, or there is no such limit."""
    if covered is None or pages <= covered:
        return ""
    return Markup(
        "About {} of these {} pages can be converted today. The others stay in the file as "
        "pictures until you convert more of them, from {}."
    ).format(covered, pages, resets_at)


def spent_today(session: Session, user_id: str, day: date) -> float:
    """What the person's jobs have spent on `day`. What their calls hold is not in it: most of a
    hold comes back."""
    spent = session.scalar(
        select(QuotaDay.spent_usd).where(QuotaDay.user_id == user_id, QuotaDay.day == day)
    )
    return float(spent or 0.0)


def try_consume_pages(
    session: Session, user_id: str, pages: int, *, quota: int | None, day: date
) -> bool:
    """Add `pages` to the user's count for `day`. False (nothing changed) if over quota.

    `quota=None` means unlimited (local development); pages are still counted so the
    numbers look the same as in production. Runs inside the caller's transaction, so the
    quota is only spent if the job row is committed too.
    """
    if pages < 0:
        raise ValueError("pages must be >= 0")
    insert_ignore(session, QuotaDay, {"user_id": user_id, "day": day, "pages": 0})
    stmt = (
        update(QuotaDay)
        .where(QuotaDay.user_id == user_id, QuotaDay.day == day)
        .values(pages=QuotaDay.pages + pages)
        .execution_options(synchronize_session=False)
    )
    if quota is not None:
        stmt = stmt.where(QuotaDay.pages + pages <= quota)
    return rowcount(session.execute(stmt)) == 1


def give_back_pages(session: Session, user_id: str, pages: int, *, day: date) -> bool:
    """Take `pages` off the user's count for `day`, in the cases the module's docstring lists
    (`routes.jobs.cancel_job`, `worker.Worker._finish_failed`). Never below zero, so a day that
    was already reset gives nothing back."""
    stmt = (
        update(QuotaDay)
        .where(QuotaDay.user_id == user_id, QuotaDay.day == day, QuotaDay.pages >= pages)
        .values(pages=QuotaDay.pages - pages)
        .execution_options(synchronize_session=False)
    )
    return rowcount(session.execute(stmt)) == 1


def pages_used(session: Session, user_id: str, day: date) -> int:
    used = session.scalar(
        select(QuotaDay.pages).where(QuotaDay.user_id == user_id, QuotaDay.day == day)
    )
    return int(used or 0)


def pages_left(session: Session, user_id: str, *, quota: int | None, day: date) -> int | None:
    """Pages the user may still submit today; None when there is no quota."""
    if quota is None:
        return None
    return max(0, quota - pages_used(session, user_id, day))


def next_day_start(now: datetime) -> datetime:
    """The next midnight UTC: when the page quota and the daily spend cap start again
    (pages show it in the reader's own time: the `utc` template filter and app.js)."""
    tomorrow = now.astimezone(UTC).date() + timedelta(days=1)
    return datetime.combine(tomorrow, time(), tzinfo=UTC)


@dataclass(frozen=True)
class Wait:
    """A refusal's "come back later" in both its forms, made from one number so the header
    and the sentence cannot disagree: `header` is the `Retry-After` value (whole seconds),
    `words` completes "Try again ...": "at midnight UTC" for the daily reset, else "in about
    5 minutes"."""

    seconds: int
    daily: bool = False

    @property
    def header(self) -> str:
        return str(self.seconds)

    @property
    def words(self) -> str:
        if self.daily:
            return "at midnight UTC"
        if self.seconds < 60:
            return f"in {self.seconds} second{'' if self.seconds == 1 else 's'}"
        minutes = round(self.seconds / 60)
        if minutes < 60:
            about = "" if self.seconds % 60 == 0 else "about "
            return f"in {about}{'a minute' if minutes == 1 else f'{minutes} minutes'}"
        hours = round(self.seconds / 3600)
        about = "" if self.seconds % 3600 == 0 else "about "
        return f"in {about}{'an hour' if hours == 1 else f'{hours} hours'}"


def retry_after(seconds: float | None = None, *, now: datetime | None = None) -> Wait:
    """The wait a refusal states and sends as `Retry-After`. With `seconds` (what a rate
    limiter or a fixed pause knows): that many, at least one. With none: until the daily
    allowance and the day's spend cap start again (`next_day_start`), the time the page
    quota really resets at. Every refusal that tells a person to come back makes it here."""
    if seconds is not None:
        return Wait(max(1, math.ceil(seconds)))
    moment = now or datetime.now(UTC)
    return Wait(max(1, math.ceil((next_day_start(moment) - moment).total_seconds())), daily=True)


def try_consume_reread(session: Session, user_id: str, *, allowance: int | None, day: date) -> bool:
    """Count one model read from review against the user's allowance for `day`. False
    (nothing changed) when the allowance is used up; with no allowance (an invited account)
    the read is counted and never refused. Same pattern as `try_consume_pages`, on the
    same row."""
    insert_ignore(session, QuotaDay, {"user_id": user_id, "day": day, "pages": 0, "rereads": 0})
    within = [] if allowance is None else [QuotaDay.rereads + 1 <= allowance]
    stmt = (
        update(QuotaDay)
        .where(QuotaDay.user_id == user_id, QuotaDay.day == day, *within)
        .values(rereads=QuotaDay.rereads + 1)
        .execution_options(synchronize_session=False)
    )
    return rowcount(session.execute(stmt)) == 1


def give_back_reread(session: Session, user_id: str, *, day: date) -> None:
    """Take one model read off the user's count for `day`: the read came back with nothing, so
    it did not use the allowance. Never goes below zero."""
    session.execute(
        update(QuotaDay)
        .where(QuotaDay.user_id == user_id, QuotaDay.day == day, QuotaDay.rereads >= 1)
        .values(rereads=QuotaDay.rereads - 1)
        .execution_options(synchronize_session=False)
    )


def rereads_used(session: Session, user_id: str, day: date) -> int:
    used = session.scalar(
        select(QuotaDay.rereads).where(QuotaDay.user_id == user_id, QuotaDay.day == day)
    )
    return int(used or 0)


def try_take_signup(session: Session, *, limit: int, day: date) -> bool:
    """Count one new account against today's `limit`. False (nothing changed) when sign-ups
    are full for the day. Runs inside the caller's transaction: if the account is not
    committed, the count is not either."""
    insert_ignore(session, SignupDay, {"day": day, "accounts": 0})
    stmt = (
        update(SignupDay)
        .where(SignupDay.day == day, SignupDay.accounts + 1 <= limit)
        .values(accounts=SignupDay.accounts + 1)
        .execution_options(synchronize_session=False)
    )
    if rowcount(session.execute(stmt)) == 1:
        return True
    _warn_signups_full_once(session, day)
    return False


def _warn_signups_full_once(session: Session, day: date) -> None:
    """The first refusal of the day logs `signup_cap_reached` (a WARNING with a category code,
    nothing about the person); later ones do not. The flag is one conditional UPDATE, so two
    processes refusing at once log once between them. It lives in the caller's transaction,
    which commits on a refusal (the sign-in returns normally)."""
    won = session.execute(
        update(SignupDay)
        .where(SignupDay.day == day, SignupDay.cap_warned.is_(False))
        .values(cap_warned=True)
        .execution_options(synchronize_session=False)
    )
    if rowcount(won) == 1:
        log_event(logger, "signup_cap_reached", logging.WARNING, code="daily_cap")


def signups_today(session: Session, day: date) -> int:
    return int(session.scalar(select(SignupDay.accounts).where(SignupDay.day == day)) or 0)
