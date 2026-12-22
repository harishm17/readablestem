"""Sign-in, allowlist, sessions and CSRF (offline: dev login and a stubbed Google client)."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from fixtures.web.support import (
    ADMIN,
    ALICE,
    WebEnv,
    csrf_from,
    login,
    make_settings,
)
from readablestem.web import identities, linked_emails
from readablestem.web.app import RotatingSessionMiddleware, create_app
from readablestem.web.db import User, session_scope
from readablestem.web.security import SecurityHeadersMiddleware

JOB = "0" * 32
PROTECTED_GETS = [
    "/app",
    f"/jobs/{JOB}",
    f"/jobs/{JOB}/download",
]


@pytest.fixture
def web(tmp_path):
    env = WebEnv(tmp_path)
    with env.running() as client:
        env.browser = client
        yield env


def all_routes(routes):
    """Flatten included routers (FastAPI keeps them as wrapper routes)."""
    for route in routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            yield from all_routes(inner.routes)
        elif hasattr(route, "methods"):
            yield route


def users(env) -> list[str]:
    with session_scope(env.ctx.factory) as session:
        return list(session.scalars(select(User.email)))


@pytest.mark.parametrize("path", PROTECTED_GETS)
def test_protected_pages_send_anonymous_visitors_to_sign_in(web, path):
    response = web.browser.get(path)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_people_not_on_the_allowlist_get_a_polite_403_and_are_not_stored(web):
    response = login(web.browser, ALICE)
    assert response.status_code == 403
    assert "not on the beta list" in response.text
    assert "help@example.org" in response.text  # settings.contact_email
    assert ALICE not in users(web)
    assert web.browser.get("/app").status_code == 303


def test_allowlisted_user_signs_in_and_session_is_rotated(web):
    web.allow(ALICE)
    before = csrf_from(web.browser.get("/dev-login").text)
    response = login(web.browser, ALICE)
    assert response.status_code == 303 and response.headers["location"] == "/app"
    page = web.browser.get("/app")
    assert page.status_code == 200
    assert csrf_from(page.text) != before  # new CSRF token after sign-in
    with session_scope(web.ctx.factory) as session:
        user = session.scalar(select(User).where(User.email == ALICE))
        assert user is not None and user.last_login_at is not None


def prod_settings(tmp_path, **overrides):
    values = {
        "env": "prod",
        "dev_login_enabled": False,
        "database_url": "postgresql+psycopg://u:p@127.0.0.1:1/never",
        "base_url": "https://beta.example.org",
        "session_secret": "s" * 40,
        "google_client_id": "client-id",
        "google_client_secret": "client-secret",
        "anthropic_api_key": "sk-test",
    }
    return make_settings(tmp_path, **(values | overrides))


def test_production_cookie_is_secure_and_hsts_is_on(tmp_path):
    app = create_app(prod_settings(tmp_path))  # no lifespan: nothing connects to the database
    options = {m.cls: m.kwargs for m in app.user_middleware}
    assert options[RotatingSessionMiddleware]["https_only"] is True
    assert options[RotatingSessionMiddleware]["max_age"] == 7 * 24 * 3600
    assert options[SecurityHeadersMiddleware]["hsts"] is True


@pytest.mark.parametrize(
    ("overrides", "named"),
    [
        ({"google_client_secret": "   "}, "GOOGLE_CLIENT_SECRET"),
        ({"session_secret": "short"}, "SESSION_SECRET must be at least 32"),
    ],
)
def test_production_refuses_empty_or_weak_secrets(tmp_path, overrides, named):
    """Blank secrets (`SecretStr("")`, whitespace) are refused by the spine's
    `check_production`; a weak session secret passes it and is refused by the web app."""
    from readablestem.config import ConfigError

    settings = prod_settings(tmp_path, **overrides)
    with pytest.raises(ConfigError, match=named) as refused:
        create_app(settings)
    assert "s" * 40 not in str(refused.value) and "sk-test" not in str(refused.value)


def test_dev_login_is_404_unless_enabled(tmp_path):
    env = WebEnv(tmp_path, env="dev", dev_login_enabled=False)
    with env.running() as client:
        assert client.get("/dev-login").status_code == 404
        # The enabled-check runs before anything else, so even a valid form gets 404.
        assert client.post("/dev-login", data={"email": ADMIN}).status_code == 404
        assert "/dev-login" not in client.get("/login").text


def test_logout_is_post_only_with_csrf(web):
    web.allow(ALICE)
    login(web.browser, ALICE)
    assert web.browser.get("/logout").status_code == 405
    assert web.browser.post("/logout", data={}).status_code == 403
    token = csrf_from(web.browser.get("/app").text)
    response = web.browser.post("/logout", data={"csrf_token": token})
    assert response.status_code == 303 and response.headers["location"] == "/"
    assert web.browser.get("/app").status_code == 303


def test_removing_someone_from_the_allowlist_ends_their_access_immediately(web):
    web.allow(ALICE)
    login(web.browser, ALICE)
    assert web.browser.get("/app").status_code == 200
    from readablestem.web.auth import set_allowed

    with session_scope(web.ctx.factory) as session:
        set_allowed(session, ALICE, allowed=False)
    assert web.browser.get("/app").status_code == 303


def copy_of(web, browser):
    """Another browser holding a copy of `browser`'s session cookie."""
    other = web.client()
    for name, value in browser.cookies.items():
        other.cookies.set(name, value)
    return other


def sign_out(browser) -> None:
    token = csrf_from(browser.get("/app").text)
    assert browser.post("/logout", data={"csrf_token": token}).status_code == 303


def test_signing_out_ends_copied_sessions_too(web):
    """The cookie is signed, not stored server-side: clearing it in one browser used to
    leave every copy of it (another device, a stolen cookie) valid for 7 days."""
    web.allow(ALICE)
    login(web.browser, ALICE)
    copied = copy_of(web, web.browser)
    assert copied.get("/app").status_code == 200
    sign_out(web.browser)
    assert copied.get("/app").status_code == 303  # sent to sign in
    login(web.browser, ALICE)  # signing in again works, and only the new session counts
    assert web.browser.get("/app").status_code == 200
    assert copied.get("/app").status_code == 303
    copied.close()


def test_admin_page_is_admins_only(web):
    web.allow(ALICE)
    login(web.browser, ALICE)
    response = web.browser.get("/admin")
    assert response.status_code == 403
    assert "Admins only" in response.text


# --------------------------------------------------------------------------- CSRF


def test_every_state_changing_route_rejects_a_missing_csrf_token(web):
    """Enumerates the app's POST routes so a new one cannot skip the check unnoticed."""
    web.allow(ALICE)
    login(web.browser, ALICE)
    posts = sorted(
        route.path for route in all_routes(web.app.routes) if "POST" in (route.methods or ())
    )
    assert posts == [
        "/account/delete",  # a person deletes their own account (open sign-up)
        "/account/keep-default",  # a person's own "keep 7 days by default" setting
        "/account/name",  # the name a person's shared documents show beside their address
        "/admin/allowlist",
        "/admin/allowlist/remove",
        "/admin/linked-emails",  # another Google account for an instructor (T3-10)
        "/admin/linked-emails/remove",
        "/admin/reports/{report_id}/close",  # the operator closes a problem report
        "/admin/users/block",  # open sign-up: stop an account, or let it back
        "/admin/users/unblock",
        # Courses and their notation.
        "/courses",
        "/courses/{course_id}/delete",
        "/courses/{course_id}/documents",  # add converted documents to a course
        "/courses/{course_id}/entries",
        "/courses/{course_id}/entries/{entry_id}",
        "/courses/{course_id}/entries/{entry_id}/delete",
        "/courses/{course_id}/people",  # a person's access to every document of a course (WS27.1)
        "/courses/{course_id}/people/{grant_id}/remove",
        "/courses/{course_id}/remember",
        "/courses/{course_id}/rename",
        "/courses/{course_id}/starter",  # add the ticked starter symbols
        "/courses/{course_id}/suggestions",
        "/dev-login",
        "/jobs",
        "/jobs/{job_id}/accept/{slug}",  # many accepts at once, after a preview
        "/jobs/{job_id}/cancel",  # stop a waiting or converting document
        "/jobs/{job_id}/contact",  # the student file's contact line (T1-17)
        "/jobs/{job_id}/cut-off",  # "continue" on a file that looks cut off (WS14.5)
        "/jobs/{job_id}/delete",
        "/jobs/{job_id}/draft",  # "Download the draft anyway": makes the confirm (SW21)
        "/jobs/{job_id}/edit/{element_id}",  # the words of a paragraph; a heading made (T3-5)
        "/jobs/{job_id}/feedback",
        "/jobs/{job_id}/keep",  # keep 7 more days (T1-8)
        "/jobs/{job_id}/language",
        "/jobs/{job_id}/pages/{number}/add",  # a picture or an equation the tool missed (T3-5)
        "/jobs/{job_id}/pages/{number}/omit",  # a page left out (T3-16)
        "/jobs/{job_id}/pages/{number}/restore",
        "/jobs/{job_id}/read-pages",  # read the pages kept as pictures (ux-instructor row 8)
        "/jobs/{job_id}/report",  # a problem report to the operator
        "/jobs/{job_id}/retry",  # try a stopped document again (T3-1)
        "/jobs/{job_id}/review/{element_id}",
        "/jobs/{job_id}/review/{element_id}/check",  # changes nothing, but sends LaTeX
        "/jobs/{job_id}/share",  # give a named person access, or change their right (G1)
        "/jobs/{job_id}/share/{share_id}/revoke",  # take it away (G1)
        "/jobs/{job_id}/symbols",
        "/jobs/{job_id}/tables/accept-clean",  # the clean tables, in one write (T3-11)
        "/jobs/{job_id}/tables/{element_id}/read-cell",  # a maths cell read by the model (T3-11)
        "/jobs/{job_id}/title",  # the title students hear (T1-7)
        "/jobs/{job_id}/undo",
        "/login",
        "/login/email",  # the emailed link (T3-10): CSRF before the flag
        "/login/email/confirm",
        "/login/microsoft",
        "/logout",
        "/sample",  # opens the recorded sample document (T3-9)
        "/uploads/{upload_id}",  # choose the pages of a large file (T3-3)
        "/uploads/{upload_id}/delete",
    ]
    for path in posts:
        url = path.replace("{job_id}", JOB).replace("{element_id}", "p1-e1")
        url = url.replace("{course_id}", JOB).replace("{entry_id}", JOB).replace("{number}", "1")
        url = (
            url.replace("{upload_id}", JOB)
            .replace("{slug}", "equations")
            .replace("{share_id}", JOB)
            .replace("{grant_id}", JOB)
            .replace("{report_id}", JOB)
        )
        if path == "/jobs":
            response = web.browser.post(
                url, data={"csrf_token": "forged"}, files={"pdf": ("a.pdf", b"%PDF-1.4", "x")}
            )
        else:
            response = web.browser.post(url, data={"csrf_token": "forged"})
        assert response.status_code == 403, path


# --------------------------------------------------------------------------- Google


@pytest.fixture
def google(tmp_path, monkeypatch):
    env = WebEnv(
        tmp_path,
        dev_login_enabled=False,
        google_client_id="client-id",
        google_client_secret="client-secret",
        base_url="https://beta.example.org",
    )
    google = env.ctx.oauth.google
    sent: dict = {}

    async def create_authorization_url(redirect_uri=None, **kwargs):
        sent["redirect_uri"] = redirect_uri
        return {
            "url": "https://accounts.google.com/o/oauth2/v2/auth?state=abc",
            "state": "abc",
            "nonce": "n",
        }

    monkeypatch.setattr(google, "create_authorization_url", create_authorization_url)
    env.userinfo = {"email": ALICE, "email_verified": True, "name": "Alice"}
    env.sent = sent

    async def authorize_access_token(request, **kwargs):
        if env.userinfo is None:
            from authlib.integrations.starlette_client import OAuthError

            raise OAuthError(error="access_denied")
        return {"userinfo": env.userinfo}

    monkeypatch.setattr(google, "authorize_access_token", authorize_access_token)
    with env.running() as client:
        env.browser = client
        yield env


def test_sign_in_button_redirects_to_google_with_our_callback(google):
    token = csrf_from(google.browser.get("/login").text)
    response = google.browser.post("/login", data={"csrf_token": token})
    assert response.status_code == 302
    assert response.headers["location"].startswith("https://accounts.google.com/")
    assert google.sent["redirect_uri"] == "https://beta.example.org/auth/callback"


def test_google_sign_in_for_allowlisted_verified_email(google):
    google.allow(ALICE)
    response = google.browser.get("/auth/callback?code=c&state=abc")
    assert response.status_code == 303 and response.headers["location"] == "/app"
    assert google.browser.get("/app").status_code == 200
    with session_scope(google.ctx.factory) as session:
        user = session.scalar(select(User).where(User.email == ALICE))
        assert user is not None and user.name == "Alice"


def test_an_address_signs_in_only_with_the_google_account_it_first_used(google):
    google.allow(ALICE)
    callback = "/auth/callback?code=c&state=abc"
    google.userinfo = {"email": ALICE, "email_verified": True, "sub": "g-first"}
    assert google.browser.get(callback).status_code == 303
    google.browser.cookies.clear()
    google.userinfo = {**google.userinfo, "sub": "g-recreated"}  # same address, new account
    assert google.browser.get(callback).status_code == 403
    assert google.browser.get("/app").status_code == 303
    # Each address keeps its own account: a linked address's first sign-in still links.
    with session_scope(google.ctx.factory) as session:
        linked_emails.link(session, ALICE, "alice.personal@gmail.com")
    google.userinfo = {"email": "alice.personal@gmail.com", "email_verified": True, "sub": "g-p"}
    assert google.browser.get(callback).status_code == 303
    google.browser.cookies.clear()
    google.userinfo = {"email": ALICE, "email_verified": True, "sub": "g-first"}
    assert google.browser.get(callback).status_code == 303
    # The operator forgets the recorded accounts: the sessions end, the next one is taken.
    with session_scope(google.ctx.factory) as session:
        assert identities.forget_google(session, ALICE) == 2
    assert google.browser.get("/app").status_code == 303
    google.userinfo = {"email": ALICE, "email_verified": True, "sub": "g-recreated"}
    assert google.browser.get(callback).status_code == 303


def test_a_google_account_recorded_without_its_address_holds_all_the_addresses(google):
    """A row from before the address was kept may be any of the person's addresses, so no other
    account signs in on one until that account does, or the admin takes the link away."""
    from readablestem.web.db import AuthIdentity
    from readablestem.web.identities import GOOGLE_ISSUER

    personal = "alice.personal@gmail.com"
    google.allow(ALICE)

    def recorded() -> dict[str, str | None]:
        with session_scope(google.ctx.factory) as session:
            return {i.subject: i.email for i in session.scalars(select(AuthIdentity))}

    def sign_in(email: str, sub: str) -> int:
        google.browser.cookies.clear()
        google.userinfo = {"email": email, "email_verified": True, "sub": sub}
        return google.browser.get("/auth/callback?code=c&state=abc").status_code

    with session_scope(google.ctx.factory) as session:
        linked_emails.link(session, ALICE, personal)
        user = session.scalar(select(User).where(User.email == ALICE))
        assert user is not None
        old = AuthIdentity(user_id=user.id, provider="google", issuer=GOOGLE_ISSUER, subject="old")
        ms = AuthIdentity(user_id=user.id, provider="microsoft", issuer="i", subject="ms")
        session.add_all([old, ms])
    assert sign_in(ALICE, "new") == 403 and sign_in(personal, "new") == 403
    assert recorded() == {"old": None, "ms": None}
    # The account itself signs in and its row takes the address: the other address is free.
    assert sign_in(personal, "old") == 303
    assert sign_in(personal, "new") == 403 and sign_in(ALICE, "own") == 303
    assert recorded() == {"old": personal, "own": ALICE, "ms": None}
    # An admin who takes the link away clears a row with no address, and no Microsoft one.
    with session_scope(google.ctx.factory) as session:
        old = session.scalar(select(AuthIdentity).where(AuthIdentity.subject == "own"))
        assert old is not None
        old.email = None
    assert sign_in(ALICE, "new") == 403
    with session_scope(google.ctx.factory) as session:
        assert linked_emails.unlink(session, personal)
    assert recorded() == {"ms": None}
    assert sign_in(ALICE, "new") == 303


def test_google_sign_in_requires_a_verified_email(google):
    google.allow(ALICE)
    google.userinfo = {"email": ALICE, "email_verified": False}
    response = google.browser.get("/auth/callback?code=c&state=abc")
    assert response.status_code == 403
    assert "not verified" in response.text
    assert google.browser.get("/app").status_code == 303


def _callback_failures():
    """What authlib or the network can raise on the way back from Google that is not an
    `OAuthError`: no code at all, a token that does not verify, an unreachable provider."""
    import httpx
    from authlib.jose.errors import BadSignatureError
    from authlib.oauth2.rfc6749.errors import MissingCodeException

    return [MissingCodeException(), BadSignatureError("x"), httpx.ConnectError("down")]


@pytest.mark.parametrize("failure", _callback_failures(), ids=lambda e: type(e).__name__)
def test_a_callback_that_breaks_in_any_way_shows_the_retry_page_not_a_500(
    google, monkeypatch, failure
):
    async def broken(request, **kwargs):
        raise failure

    monkeypatch.setattr(google.ctx.oauth.google, "authorize_access_token", broken)
    response = google.browser.get("/auth/callback")
    assert response.status_code == 400 and "Sign-in did not finish" in response.text
