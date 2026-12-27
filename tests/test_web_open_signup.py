"""Open sign-up (`SIGNUP_MODE=open`): who may sign in, the access tiers, the limits of the
open tier, the daily cap on new accounts, and deleting your own account.

The spend pool and its concurrency are in tests/test_web_open_spend.py; the words of the
pages in both modes are in tests/test_web_signup_copy.py; Google and Microsoft sign-in with
open sign-up are in tests/test_web_open_signup_providers.py. Everything is offline: SQLite,
dev login, the fake converter and the offline model client.
"""

from __future__ import annotations

import threading

import pytest
from sqlalchemy import func, select

from fixtures.web.review_doc import review_output, review_pdf
from fixtures.web.support import (
    ADMIN,
    ALICE,
    BOB,
    WebEnv,
    csrf_from,
    job_id_from,
    login,
    make_pdf,
    statement_values,
    token,
    upload,
)
from readablestem.models.fake import FakeVisionClient
from readablestem.web import access
from readablestem.web.auth import set_blocked, sign_in_by_email
from readablestem.web.database import utc_today
from readablestem.web.db import (
    AuthIdentity,
    Blob,
    Course,
    Event,
    Job,
    LinkedEmail,
    QuotaDay,
    User,
    session_scope,
)
from readablestem.web.quota import (
    signups_today,
)

CAROL = "carol@example.org"
DAVE = "dave@example.org"


def make_env(tmp_path, **overrides) -> WebEnv:
    overrides.setdefault("signup_mode", "open")
    return WebEnv(tmp_path, **overrides)


@pytest.fixture
def open_web(tmp_path):
    env = make_env(tmp_path, open_tier_daily_page_quota=3)
    with env.running() as client:
        env.browser = client
        yield env


@pytest.fixture
def closed_web(tmp_path):
    env = make_env(tmp_path, signup_mode="allowlist")
    with env.running() as client:
        env.browser = client
        yield env


def user_row(env, email: str) -> User | None:
    with session_scope(env.ctx.factory) as session:
        return session.scalar(select(User).where(User.email == email))


def user_count(env) -> int:
    with session_scope(env.ctx.factory) as session:
        return int(session.scalar(select(func.count()).select_from(User)) or 0)


def signups_now(env) -> int:
    with session_scope(env.ctx.factory) as session:
        return signups_today(session, utc_today())


def client_for(env, email: str):
    """A fresh browser, signed in as `email` (dev login)."""
    client = env.client()
    login(client, email)
    return client


# --------------------------------------------------------------------------- who gets in


def test_in_allowlist_mode_a_stranger_is_refused_and_nothing_is_stored(closed_web):
    response = login(closed_web.browser, CAROL)
    assert response.status_code == 403
    assert "You are not on the beta list yet" in response.text
    assert user_row(closed_web, CAROL) is None
    assert signups_now(closed_web) == 0


def test_in_open_mode_the_first_sign_in_makes_an_open_tier_account(open_web):
    response = login(open_web.browser, CAROL)
    assert response.status_code == 303 and response.headers["location"] == "/app"
    row = user_row(open_web, CAROL)
    assert row is not None
    assert row.is_allowed and not row.is_admin
    assert row.access_tier == access.OPEN and row.last_login_at is not None
    assert open_web.browser.get("/app").status_code == 200
    assert signups_now(open_web) == 1


def test_a_person_an_admin_blocked_stays_refused_in_open_mode_and_gets_no_new_row(open_web):
    login(open_web.browser, CAROL)
    with session_scope(open_web.ctx.factory) as session:
        assert set_blocked(session, CAROL, blocked=True) is not None
    before = user_count(open_web)
    response = login(open_web.client(), CAROL)
    assert response.status_code == 403
    assert "This account cannot be used" in response.text
    assert "You are not on the beta list" not in response.text
    assert user_count(open_web) == before
    # The session they already had is over too.
    assert open_web.browser.get("/app").status_code == 303


def test_two_first_sign_ins_of_one_address_at_once_make_one_account(open_web):
    results = []

    def go() -> None:
        results.append(
            sign_in_by_email(open_web.ctx.factory, open_web.settings, "race@example.org", None)
        )

    threads = [threading.Thread(target=go) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(results) == 8 and all(r.user_id for r in results)
    assert len({r.user_id for r in results}) == 1
    assert sum(r.created for r in results) == 1
    assert signups_now(open_web) == 1


# ----------------------------------------------------------------- the daily cap on accounts


def test_many_sign_ups_at_once_never_pass_the_daily_cap(tmp_path):
    env = make_env(tmp_path, max_new_accounts_per_day=5)
    with env.running():
        results = []

        def go(n: int) -> None:
            results.append(
                sign_in_by_email(env.ctx.factory, env.settings, f"user{n}@example.org", None)
            )

        threads = [threading.Thread(target=go, args=(n,)) for n in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert sum(1 for r in results if r.created) == 5
        assert sum(1 for r in results if r.refused == "signups_full") == 15
        assert signups_now(env) == 5


def test_a_per_address_rule_limits_new_accounts_made_from_one_address(tmp_path):
    env = make_env(tmp_path, rate_limits_enabled=True)
    with env.running():
        made = [login(env.client(), f"person{n}@example.org").status_code for n in range(7)]
        assert made == [303] * 5 + [429, 429]
        assert user_row(env, "person5@example.org") is None
        # The rule counts accounts about to be made, not sign-ins: an existing account is
        # not held up by it, and the refused attempts took no place from the day's count.
        assert login(env.client(), "person0@example.org").status_code == 303
        assert signups_now(env) == 5


# --------------------------------------------------------------------------- re-reads


@pytest.fixture
def reviewing(tmp_path):
    """An open-mode app where ALICE (an open-tier account) has a converted document."""
    env = make_env(tmp_path, open_tier_daily_rereads=2, open_tier_daily_page_quota=20)
    env.converter.output = review_output()
    with env.running() as client:
        env.browser = client
        login(client, ALICE)
        env.job_id = job_id_from(upload(client, review_pdf()))
        env.run_worker()
        yield env


BOX = {"left": "10", "top": "55", "right": "50", "bottom": "70"}
OTHER_BOX = {"left": "10", "top": "20", "right": "50", "bottom": "35"}
THIRD_BOX = {"left": "10", "top": "35", "right": "50", "bottom": "50"}
ANSWER = {"is_equation": True, "latex": "x^2 + 1", "confidence": 0.99}


def with_model(env, sent: list | None = None) -> None:
    def factory(settings, budget):
        client = FakeVisionClient(budget=budget, defaults={"equation": ANSWER})
        if sent is not None:
            sent.append(client)
        return client

    env.ctx.client_factory = factory


def mark_region(env, kind: str = "equation", box: dict = BOX):
    path = f"/jobs/{env.job_id}/review"
    version = str(env.job(env.job_id).result_version or 0)
    data = {"csrf_token": token(env.browser, path), "version": version, "kind": kind} | box
    if kind == "picture":
        data["alt"] = "A cart on a ramp."
    return env.browser.post(f"/jobs/{env.job_id}/pages/1/add", data=data)


def test_a_read_refused_by_the_allowance_sends_nothing_to_the_model(reviewing):
    sent: list = []
    with_model(reviewing, sent)
    mark_region(reviewing)
    mark_region(reviewing, box=OTHER_BOX)
    assert sum(len(c.requests) for c in sent) == 2
    assert mark_region(reviewing, box=THIRD_BOX).status_code == 422
    assert sum(len(c.requests) for c in sent) == 2
    assert mark_region(reviewing).status_code == 303  # answered from the record: it asks nothing
    assert sum(len(c.requests) for c in sent) == 2


def reread(env, element_id: str):
    path = f"/jobs/{env.job_id}/review"
    data = {"csrf_token": token(env.browser, path), "action": "reread", "view": "list"}
    data["version"] = str(env.job(env.job_id).result_version or 0)
    return env.browser.post(f"/jobs/{env.job_id}/review/{element_id}", data=data)


# --------------------------------------------------------------------------- admin


@pytest.fixture
def admin_web(tmp_path):
    env = make_env(tmp_path, max_new_accounts_per_day=50)
    with env.running() as client:
        env.browser = client
        login(client, ADMIN)
        yield env


def post_admin(env, path: str, **fields):
    data = {"csrf_token": token(env.browser, "/admin")} | fields
    return env.browser.post(path, data=data)


def test_an_admin_can_block_and_unblock_an_open_tier_account(admin_web):
    carol = client_for(admin_web, CAROL)
    # The Block button and the typed address only open the question; nothing is blocked yet.
    question = post_admin(admin_web, "/admin/users/block", email=CAROL)
    assert question.status_code == 200 and f"Block {CAROL}?" in question.text
    assert 'action="/admin/users/block"' in question.text and 'href="/admin"' in question.text
    assert carol.get("/app").status_code == 200
    response = post_admin(admin_web, "/admin/users/block", email=CAROL, confirm="yes")
    assert response.status_code == 303
    assert carol.get("/app").status_code == 303  # signed out at once
    assert login(admin_web.client(), CAROL).status_code == 403
    page = admin_web.browser.get("/admin").text
    assert 'action="/admin/users/unblock"' in page and CAROL in page
    assert "The account was blocked." in page

    post_admin(admin_web, "/admin/users/unblock", email=CAROL)
    assert login(admin_web.client(), CAROL).status_code == 303
    row = user_row(admin_web, CAROL)
    assert row is not None and row.access_tier == access.OPEN


def test_an_admin_cannot_block_themselves_or_a_stranger_and_others_cannot_block(admin_web):
    post_admin(admin_web, "/admin/users/block", email=ADMIN)
    row = user_row(admin_web, ADMIN)
    assert row is not None and row.is_allowed
    assert "You cannot block yourself" in admin_web.browser.get("/admin").text
    post_admin(admin_web, "/admin/users/block", email="ghost@example.org")
    assert "nobody has an account under that address" in admin_web.browser.get("/admin").text
    post_admin(admin_web, "/admin/users/block", email="not an address")

    carol = client_for(admin_web, CAROL)
    forbidden = carol.post("/admin/users/block", data={"csrf_token": token(carol), "email": BOB})
    assert forbidden.status_code == 403
    assert carol.post("/admin/users/block", data={"email": BOB}).status_code == 403


# --------------------------------------------------------------------------- deleting an account


def populate(env, email: str) -> str:
    """An account with a document, a course, an identity, a linked address and an event."""
    client = client_for(env, email)
    job_id = job_id_from(upload(client, make_pdf(2)))
    env.run_worker()
    me = user_row(env, email)
    assert me is not None
    with session_scope(env.ctx.factory) as session:
        session.add(Course(user_id=me.id, name="Mechanics"))
        session.add(
            AuthIdentity(user_id=me.id, provider="google", issuer="i", subject=f"s-{me.id}")
        )
        session.add(LinkedEmail(user_id=me.id, email=f"alt-{me.id}@example.org"))
        session.add(Event(user_id=me.id, name="download", job_ref=job_id))
    return me.id


def rows_of(env, user_id: str) -> dict[str, int]:
    with session_scope(env.ctx.factory) as session:

        def n(model, column) -> int:
            query = select(func.count()).select_from(model).where(column == user_id)
            return int(session.scalar(query) or 0)

        return {
            "users": n(User, User.id),
            "jobs": n(Job, Job.user_id),
            "courses": n(Course, Course.user_id),
            "identities": n(AuthIdentity, AuthIdentity.user_id),
            "linked": n(LinkedEmail, LinkedEmail.user_id),
            "events": n(Event, Event.user_id),
            "quota": n(QuotaDay, QuotaDay.user_id),
        }


def job_ids(env, user_id: str) -> list[str]:
    with session_scope(env.ctx.factory) as session:
        return list(session.scalars(select(Job.id).where(Job.user_id == user_id)))


def delete_account(client):
    csrf = csrf_from(client.get("/account/delete").text)
    return client.post("/account/delete", data={"csrf_token": csrf, "confirm": "yes"})


def test_deleting_an_account_asks_first_and_changes_nothing_until_confirmed(open_web):
    uid = populate(open_web, CAROL)
    client = client_for(open_web, CAROL)
    confirm = client.get("/account/delete")
    assert confirm.status_code == 200 and "Delete your account?" in confirm.text
    assert "Signing in again creates a new, empty account" in confirm.text
    assert "invitation list" not in confirm.text
    csrf = csrf_from(confirm.text)
    # A POST without the confirmation is only the confirmation page again.
    again = client.post("/account/delete", data={"csrf_token": csrf})
    assert (
        again.status_code == 200
        and "Delete my account" in again.text
        and "No, keep it" in again.text
    )
    assert rows_of(open_web, uid)["users"] == 1 and rows_of(open_web, uid)["jobs"] == 1
    # The form needs the CSRF token.
    assert client.post("/account/delete", data={"confirm": "yes"}).status_code == 403
    assert rows_of(open_web, uid)["users"] == 1


def test_deleting_an_account_removes_the_person_and_everything_of_theirs(open_web):
    mine = populate(open_web, CAROL)
    theirs = populate(open_web, DAVE)
    before = rows_of(open_web, mine)
    assert before["jobs"] == 1 and before["courses"] == 1 and before["identities"] == 1
    assert before["linked"] == 1 and before["events"] >= 1 and before["quota"] == 1
    my_job = job_ids(open_web, mine)[0]

    me = client_for(open_web, CAROL)
    response = delete_account(me)
    assert response.status_code == 303 and response.headers["location"] == "/"
    assert rows_of(open_web, mine) == dict.fromkeys(before, 0)
    assert CAROL not in statement_values(open_web.ctx)
    with session_scope(open_web.ctx.factory) as session:
        assert session.get(Job, my_job) is None
        blobs = session.scalar(select(func.count()).select_from(Blob).where(Blob.job_id == my_job))
        assert blobs == 0
    # Signed out, with a word about what happened; the other person is untouched.
    assert me.get("/app").status_code == 303
    assert "Your account and everything in it have been deleted." in me.get("/").text
    kept = rows_of(open_web, theirs)
    assert kept["users"] == 1 and kept["jobs"] == 1 and kept["courses"] == 1
    assert kept["identities"] == 1 and kept["linked"] == 1
