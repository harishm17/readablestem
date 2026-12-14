"""Abuse limits that need no database: a per-address rate limit and the client address.

What this is for: a script guessing at the sign-in or cron endpoints, or hammering the upload
route (each upload that is not a PDF still costs a probe process), or making accounts
(`signup`, counted only when a sign-in would create one). It is a seatbelt for a free beta,
not a defence against a distributed flood (that is the host's and its edge's job):
accounts made from many addresses are bounded by the daily cap on new accounts
(`MAX_NEW_ACCOUNTS_PER_DAY`, kept in the database) and by the open-tier limits, not here.
Limits are kept in memory per instance, so with two instances the real allowance is twice
the numbers below; a restart forgets them. Both are acceptable here and stated in
docs/security.md.

`client_ip` reads the address from `X-Forwarded-For`, counting `trusted_proxy_hops` entries
from the right (the platform's front end appends the address it saw, so one hop, as on
Railway; another proxy in front, such as Cloudflare's, adds a second). Entries further left
are written by the client and are never believed. With no such header the peer address is used.

When the header holds more entries than `trusted_hops + 1` (one more is what a client's own
header leaves in front of the proxies' entries), either a proxy is missing from the setting
or a client is forging the header; `client_ip` logs `proxy_hops_unexpected` once per process,
with the two counts and no address, so a wrong `TRUSTED_PROXY_HOPS` does not go unnoticed.

Nothing here is logged with an address: a limited request logs the rule name only
(`deps.enforce`, which turns a refusal into the 429 page).
"""

from __future__ import annotations

import ipaddress
import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

from starlette.requests import Request

from readablestem.web.logsafe import log_event

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Rule:
    """At most `limit` attempts per `window_s` seconds for one key."""

    limit: int
    window_s: int


# Rule name -> allowance. Generous for people, tight for scripts: a shared university
# address (a whole department behind one NAT) still has room.
RULES: dict[str, Rule] = {
    # Starting a sign-in, one rule for each way in, so ten emailed-link requests do not block
    # the Google button. Each is counted after the form's CSRF check: an expired form is not
    # an attempt.
    "login_google": Rule(10, 300),
    "login_microsoft": Rule(10, 300),
    "login_email": Rule(10, 300),
    "login_dev": Rule(10, 300),
    "callback": Rule(20, 300),  # coming back from Google or Microsoft
    # New accounts made by open sign-up (SIGNUP_MODE=open), per address: counted when a
    # sign-in is about to create one, not on every sign-in. A shared university or office
    # address still has room for a class trying it together.
    "signup": Rule(5, 3600),
    "email_link": Rule(3, 900),  # sign-in links sent to one address (T3-10), whoever asks
    "upload": Rule(30, 600),  # uploads, per address; accepted or not
    # Uploads, per signed-in person: the open tier's allowance; an invited person's is larger
    # (`access.uploads_per_window`, passed to `check` as `limit`).
    "upload_user": Rule(15, 600),
    "retry": Rule(20, 600),  # "Try again" on a stopped document, per address
    "retry_user": Rule(10, 600),  # ... per signed-in person
    "cron": Rule(10, 300),  # the scheduler's endpoint, per address; failed tokens count too
    # The /m/ analytics relay (only with ANALYTICS_ENABLED), per address: PostHog's script
    # batches its events, so a person browsing makes a few requests a minute; a shared
    # university address still has room. It stops the relay being used as an open proxy.
    "analytics": Rule(300, 600),
    "sample": Rule(10, 600),  # opening the sample document, per address
    # Review edits that cost something (T3-5, T3-11): a region cut from the PDF and a read
    # by the model, per signed-in person. Generous for a person fixing a document, tight
    # for a script; the job's spend caps are the other bound.
    "edit_region": Rule(60, 600),
    "reread": Rule(20, 600),
    # A zip of the person's documents (`/app/download`, a course's, a batch's and
    # `/account/export`): each builds every ready document's files in one request, and
    # `/account/export` three file types of each. A person fetching their term's courses
    # in turn, in each file type, is a dozen builds that take a minute each, so 15 in ten
    # minutes is out of reach for a person and a stop for a script. Per signed-in person.
    "zip_user": Rule(15, 600),
    # A problem report to the operator (`web.reports`), per signed-in person: more than five in
    # ten minutes is a script or a loop, not a person with five problems.
    "report": Rule(5, 600),
    # Class links (`web.links`, `/s/{token}`), per address, with no sign-in to count: every
    # request (a class opening the page together from one campus address has room), and
    # separately the ones that opened nothing, which only a person trying tokens makes.
    "class_link": Rule(600, 600),
    "class_link_miss": Rule(20, 600),
}
MAX_KEYS = 20_000  # entries kept; a spoofed header must not grow memory without bound


@dataclass
class RateLimiter:
    rules: dict[str, Rule] = field(default_factory=lambda: dict(RULES))
    clock: Callable[[], float] = time.monotonic
    max_keys: int = MAX_KEYS
    _hits: dict[tuple[str, str], deque[float]] = field(default_factory=dict, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def check(self, rule_name: str, key: str, limit: int | None = None) -> int | None:
        """Count one attempt. None when allowed, else the seconds until it would be. `limit`:
        this key's allowance in the rule's window, when it is not the rule's own (a tier's)."""
        rule = self.rules[rule_name]
        cap = rule.limit if limit is None else limit
        now = self.clock()
        with self._lock:
            hits = self._hits.get((rule_name, key))
            if hits is None:
                if len(self._hits) >= self.max_keys:
                    self._forget(now)
                hits = self._hits.setdefault((rule_name, key), deque())
            while hits and hits[0] <= now - rule.window_s:
                hits.popleft()
            if len(hits) >= cap:
                return max(1, int(hits[0] + rule.window_s - now) + 1)
            hits.append(now)  # refused attempts are not counted: the wait always ends
            return None

    def give_back(self, rule_name: str, key: str, count: int = 1) -> None:
        """Take back `count` attempts counted for `key`, newest first: a refusal that used no
        allowance (the per-person upload rule counts accepted files only)."""
        with self._lock:
            hits = self._hits.get((rule_name, key))
            if hits is None:
                return
            for _ in range(min(count, len(hits))):
                hits.pop()

    def _forget(self, now: float) -> None:
        """Drop keys with nothing inside their window; if that is not enough, the oldest."""
        for key in [k for k, hits in self._hits.items() if self._idle(k[0], hits, now)]:
            del self._hits[key]
        overflow = len(self._hits) - self.max_keys + 1
        if overflow > 0:
            oldest = sorted(self._hits, key=lambda k: self._hits[k][-1] if self._hits[k] else 0)
            for key in oldest[:overflow]:
                del self._hits[key]

    def _idle(self, rule_name: str, hits: deque[float], now: float) -> bool:
        return not hits or hits[-1] <= now - self.rules[rule_name].window_s


_hops_warned = False


def _warn_hops_once(trusted_hops: int, entries: int) -> None:
    """The one-time warning about more `X-Forwarded-For` entries than the setting explains.
    Counts only: never an address."""
    global _hops_warned
    if _hops_warned:
        return
    _hops_warned = True
    log_event(
        logger,
        "proxy_hops_unexpected",
        logging.WARNING,
        trusted_proxy_hops=trusted_hops,
        forwarded_entries=entries,
    )


def client_ip(request: Request, trusted_hops: int) -> str:
    """The caller's address as the limiter keys it: IPv4 as is, IPv6 by its /64."""
    peer = request.client.host if request.client else "unknown"
    forwarded = request.headers.get("x-forwarded-for", "")
    chosen = peer
    if trusted_hops > 0 and forwarded:
        parts = [p.strip() for p in forwarded.split(",") if p.strip()]
        if len(parts) > trusted_hops + 1:
            _warn_hops_once(trusted_hops, len(parts))
        if len(parts) >= trusted_hops:
            chosen = parts[-trusted_hops]
    try:
        address = ipaddress.ip_address(chosen)
    except ValueError:
        return peer  # not an address: do not let a header choose its own key
    if isinstance(address, ipaddress.IPv6Address):
        return str(ipaddress.ip_network(f"{address}/64", strict=False).network_address)
    return str(address)
