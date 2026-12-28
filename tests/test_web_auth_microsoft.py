"""Microsoft (Entra ID) sign-in and sign-in identities, against a fake identity platform
(tests/fixtures/web/oidc.py: keys made here, tokens signed here, nothing leaves the
machine).

What it pins down: only tokens Microsoft signed for our client id, issued by an allowed
tenant to this browser's sign-in (nonce) and still valid get anyone in; the address in a
token is trusted only from an allowed tenant and only to link a new identity to an
allowlisted user; after that the identity alone decides; Google sign-in is unchanged but
its identity is recorded; and sessions end exactly as before.
"""

from __future__ import annotations

import logging
import time

import pytest
from sqlalchemy import select

from fixtures.web.oidc import (
    CLIENT_ID,
    CLIENT_SECRET,
    OTHER_TENANT,
    TENANT,
    FakeMicrosoft,
    issuer,
)
from fixtures.web.support import ALICE, BOB, WebEnv, csrf_from
from readablestem.observability.logging import FIELDS_ATTR
from readablestem.web.db import AuthIdentity, User, session_scope
from readablestem.web.microsoft import (
    TokenRefused,
    verify_id_token,
)

MS_SETTINGS = {
    "ms_client_id": CLIENT_ID,
    "ms_client_secret": CLIENT_SECRET,
    "ms_allowed_tenants": [TENANT],
    "base_url": "https://beta.example.org",
}
GOOGLE_SETTINGS = {"google_client_id": "google-client", "google_client_secret": "google-secret"}


@pytest.fixture
def ms(tmp_path, monkeypatch):
    """Microsoft and Google sign-in both set up; Google answered by a stub, as in
    test_web_auth.py."""
    env = WebEnv(tmp_path, dev_login_enabled=False, **MS_SETTINGS, **GOOGLE_SETTINGS)
    env.fake = FakeMicrosoft(ALICE)
    env.fake.install(env.ctx)
    env.google_info = {"email": ALICE, "email_verified": True, "sub": "google-sub-alice"}
    google = env.ctx.sign_in_client("google")

    async def create_authorization_url(redirect_uri=None, **kwargs):
        return {"url": "https://accounts.google.com/o/oauth2/v2/auth?s=g", "state": "g"}

    async def authorize_access_token(request, **kwargs):
        return {"userinfo": env.google_info}

    monkeypatch.setattr(google, "create_authorization_url", create_authorization_url)
    monkeypatch.setattr(google, "authorize_access_token", authorize_access_token)
    with env.running() as client:
        env.browser = client
        yield env


def start(env, browser=None):
    """Press "Sign in with your university account": the redirect to Microsoft."""
    browser = browser or env.browser
    token = csrf_from(browser.get("/login").text)
    response = browser.post("/login/microsoft", data={"csrf_token": token})
    assert response.status_code == 302, response.text
    return response.headers["location"]


def ms_sign_in(env, browser=None):
    """The whole round trip; returns the callback's response."""
    browser = browser or env.browser
    return browser.get(env.fake.authorize(start(env, browser)))


def identities(env) -> list[tuple[str, str, str, str | None, str]]:
    with session_scope(env.ctx.factory) as session:
        rows = session.scalars(select(AuthIdentity).order_by(AuthIdentity.provider))
        return [(r.provider, r.issuer, r.subject, r.tenant, r.user_id) for r in rows]


def user_id(env, email: str) -> str | None:
    with session_scope(env.ctx.factory) as session:
        return session.scalar(select(User.id).where(User.email == email))


def emails(env) -> list[str]:
    with session_scope(env.ctx.factory) as session:
        return sorted(session.scalars(select(User.email)))


def signed_in(browser) -> bool:
    return browser.get("/app").status_code == 200


# --------------------------------------------------------------------------- the page


def test_the_button_goes_to_microsoft_with_pkce_state_and_nonce(ms):
    location = start(ms)
    callback = ms.fake.authorize(location)  # asserts S256 PKCE, state, nonce, scopes
    assert "redirect_uri=https%3A%2F%2Fbeta.example.org%2Fauth%2Fmicrosoft%2Fcallback" in location
    assert callback.startswith("/auth/microsoft/callback?code=")


# --------------------------------------------------------------------------- good sign-in


def test_an_allowlisted_university_account_signs_in_and_is_linked(ms):
    ms.allow(ALICE)
    response = ms_sign_in(ms)
    assert response.status_code == 303 and response.headers["location"] == "/app"
    assert signed_in(ms.browser)
    alice = user_id(ms, ALICE)
    assert identities(ms) == [("microsoft", issuer(TENANT), "sub-alice-pairwise", TENANT, alice)]
    with session_scope(ms.ctx.factory) as session:
        user = session.get(User, alice)
        assert user is not None and user.name == "Alice Example" and user.last_login_at


# --------------------------------------------------------------------------- refused


def test_a_wrong_tenant_never_creates_anyone(ms):
    ms.fake.claims |= {"tid": OTHER_TENANT, "email": BOB}
    assert ms_sign_in(ms).status_code == 403
    assert BOB not in emails(ms) and identities(ms) == []


def test_an_address_not_on_the_allowlist_gets_the_polite_page_and_nothing_is_kept(ms):
    ms.fake.claims |= {"email": BOB, "preferred_username": BOB}
    response = ms_sign_in(ms)
    assert response.status_code == 403
    assert "not on the beta list" in response.text and BOB in response.text
    assert BOB not in emails(ms) and identities(ms) == []


def test_an_email_whose_domain_owner_is_unverified_is_not_trusted(ms):
    """xms_edov false: the directory has not verified the email domain's owner. The
    sign-in name is used instead (here someone else's), so Alice is not linked."""
    ms.allow(ALICE)
    ms.fake.claims |= {"xms_edov": False, "preferred_username": "mallory@uni.example.edu"}
    response = ms_sign_in(ms)
    assert response.status_code == 403 and "mallory@uni.example.edu" in response.text
    assert identities(ms) == []


def refusals(caplog) -> list[str]:
    """The reason codes of the sign-in refusals and failures logged so far."""
    return [
        getattr(r, FIELDS_ATTR)["reason"]
        for r in caplog.records
        if r.getMessage() in {"login_refused", "login_failed"}
    ]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"aud": "another-app"}, "wrong_audience"),  # a token for another app
        ({"iss": issuer(OTHER_TENANT)}, "bad_issuer"),  # issuer and tenant disagree
        ({"exp": int(time.time()) - 600}, "expired"),
        # A day ahead, not minutes: these values are fixed at collection, and a long suite run
        # would otherwise carry them past the clock-skew allowance before the test runs.
        ({"nbf": int(time.time()) + 86400}, "not_yet_valid"),
        ({"nonce": "nonce-of-an-earlier-sign-in"}, "bad_nonce"),  # a replayed token
        ({"sub": None}, "no_subject"),
    ],
)
def test_tokens_that_fail_a_check_are_refused(ms, caplog, change, reason):
    caplog.set_level(logging.INFO)
    ms.allow(ALICE)
    ms.fake.overrides = change
    response = ms_sign_in(ms)
    assert response.status_code == 400
    assert "Sign-in did not finish" in response.text
    assert refusals(caplog) == [reason]
    assert identities(ms) == [] and not signed_in(ms.browser)


def test_a_callback_works_once(ms, caplog):
    caplog.set_level(logging.INFO)
    ms.allow(ALICE)
    callback = ms.fake.authorize(start(ms))
    assert ms.browser.get(callback).status_code == 303
    other = ms.client()
    for _ in range(2):  # the state lived in the first browser's session, and is spent
        assert ms.browser.get(callback).status_code == 400
        assert other.get(callback).status_code == 400
    assert refusals(caplog) == ["state_mismatch"] * 4
    other.close()


# --------------------------------------------------------------------------- privacy


def test_nothing_from_the_tokens_reaches_the_logs(ms, caplog):
    caplog.set_level(logging.DEBUG)
    ms.allow(ALICE)
    ms_sign_in(ms)
    ms.fake.claims |= {"tid": OTHER_TENANT, "email": BOB}
    ms_sign_in(ms, ms.client())
    ms.fake.claims |= {"tid": TENANT}
    ms_sign_in(ms, ms.client())  # Bob: not on the allowlist
    ms.fake.overrides = {"aud": "another-app"}
    ms_sign_in(ms, ms.client())
    logged = "\n".join(f"{r.getMessage()} {r.args} {r.__dict__}" for r in caplog.records)
    assert "login_refused" in logged and "tenant_not_allowed" in logged
    for private in (ALICE, BOB, TENANT, OTHER_TENANT, "sub-alice-pairwise", "Alice Example"):
        assert private not in logged, private
    assert CLIENT_SECRET not in logged


# --------------------------------------------------------------------------- the checks


def test_verify_id_token_is_pure_and_strict():
    fake = FakeMicrosoft(ALICE)
    jwks = {"keys": [fake.key.as_dict(private=False)]}
    raw = fake.id_token("n-1")
    now = time.time()
    checks = {"client_id": CLIENT_ID, "nonce": "n-1", "allowed_tenants": [TENANT], "now": now}
    account = verify_id_token(raw, jwks=jwks, **checks)
    assert (account.issuer, account.subject, account.tenant) == (
        issuer(TENANT),
        "sub-alice-pairwise",
        TENANT,
    )
    assert account.email_claims == (ALICE, ALICE) and account.name == "Alice Example"
    for refused_with, reason in (
        ({"now": now + 3600 + 121}, "expired"),
        ({"nonce": "n-2"}, "bad_nonce"),
        ({"client_id": "someone-else"}, "wrong_audience"),
        ({"allowed_tenants": [OTHER_TENANT]}, "tenant_not_allowed"),
        ({"allowed_tenants": []}, "tenant_not_allowed"),
    ):
        with pytest.raises(TokenRefused) as refused:
            verify_id_token(raw, jwks=jwks, **(checks | refused_with))
        assert refused.value.reason == reason
    with pytest.raises(TokenRefused) as refused:
        verify_id_token(raw, jwks=jwks, **(checks | {"allowed_tenants": []}))
    assert refused.value.tenant == TENANT  # shown on the "not set up" page
    for junk in ("", "a.b.c", "not-a-token", raw + "x"):
        with pytest.raises(TokenRefused):
            verify_id_token(junk, jwks=jwks, **checks)


def test_only_rs256_is_accepted():
    from joserfc import jwt
    from joserfc.jwk import OctKey

    fake = FakeMicrosoft(ALICE)
    secret = OctKey.generate_key(256, parameters={"kid": "key-1"})
    claims = {"aud": CLIENT_ID, "tid": TENANT, "iss": issuer(TENANT), "nonce": "n", "sub": "s"}
    forged = jwt.encode({"alg": "HS256", "kid": "key-1"}, claims, secret)
    with pytest.raises(TokenRefused) as refused:
        verify_id_token(
            forged,
            jwks={"keys": [fake.key.as_dict(private=False)]},
            client_id=CLIENT_ID,
            nonce="n",
            allowed_tenants=[TENANT],
            now=time.time(),
        )
    assert refused.value.reason == "bad_algorithm"


# --------------------------------------------------------------------------- shares (G1)


def _shared_job(env) -> str:
    """A finished document of Bob's, shared with Alice's address."""
    from datetime import timedelta

    from readablestem.web.db import Job, JobShare, JobStatus, utcnow

    env.allow(BOB)
    with session_scope(env.ctx.factory) as session:
        job = Job(
            user_id=user_id(env, BOB),
            filename="f.pdf",
            page_count=1,
            status=JobStatus.DONE,
            retain_until=utcnow() + timedelta(hours=1),
        )
        session.add(job)
        session.flush()
        session.add(JobShare(job_id=job.id, email=ALICE, role="view"))
        return job.id


def test_the_same_subject_in_another_tenant_is_another_identity(ms):
    ms.ctx.settings.ms_allowed_tenants = [TENANT, OTHER_TENANT]
    ms.allow(ALICE)
    assert ms_sign_in(ms).status_code == 303
    ms.fake.claims["tid"] = OTHER_TENANT
    assert ms_sign_in(ms, ms.client()).status_code == 303
    assert sorted(row[3] for row in identities(ms)) == sorted([TENANT, OTHER_TENANT])


def test_someone_removed_from_the_allowlist_cannot_sign_in_with_a_linked_identity(ms):
    from readablestem.web.auth import set_allowed

    ms.allow(ALICE)
    assert ms_sign_in(ms).status_code == 303
    with session_scope(ms.ctx.factory) as session:
        set_allowed(session, ALICE, allowed=False)
    response = ms_sign_in(ms, ms.client())
    assert response.status_code == 403 and "not on the beta list" in response.text


def test_a_key_must_agree_with_its_own_issuer():
    """Microsoft's keys say which issuer they sign for; a key for one tenant only
    cannot vouch for another tenant's token."""
    fake = FakeMicrosoft(ALICE)
    jwk = fake.key.as_dict(private=False) | {"issuer": issuer(OTHER_TENANT)}
    checks = {"client_id": CLIENT_ID, "nonce": "n", "allowed_tenants": [TENANT]}
    with pytest.raises(TokenRefused) as refused:
        verify_id_token(fake.id_token("n"), jwks={"keys": [jwk]}, now=time.time(), **checks)
    assert refused.value.reason == "bad_issuer"


def test_a_share_applies_only_to_an_address_the_directory_verified(ms):
    """`xms_edov` true: the token's email is verified, so the share naming it applies. With
    no `xms_edov` the person still signs in, but the share does not apply."""
    ms.allow(ALICE)
    job_id = _shared_job(ms)
    ms.fake.claims |= {"xms_edov": True}
    assert ms_sign_in(ms).status_code == 303
    # 409 = found but not rendered; 404 would be "no access"
    assert ms.browser.get(f"/jobs/{job_id}/download").status_code == 409
    assert "Shared with you" in ms.browser.get("/app").text
    other = ms.client()
    ms.fake.claims |= {"xms_edov": None}
    assert ms_sign_in(ms, other).status_code == 303
    assert other.get("/app").status_code == 200
    told = other.get(f"/jobs/{job_id}/download")
    assert told.status_code == 403 and "Sign in again to open this document" in told.text
    assert "Shared with you" not in other.get("/app").text
    other.close()


@pytest.mark.parametrize(
    "provider, path", [("google", "/login"), ("microsoft", "/login/microsoft")]
)
def test_a_provider_that_does_not_answer_is_a_page_to_try_again(ms, monkeypatch, provider, path):
    async def no_answer(redirect_uri=None, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(ms.ctx.sign_in_client(provider), "create_authorization_url", no_answer)
    csrf = csrf_from(ms.browser.get("/login").text)
    response = ms.browser.post(path, data={"csrf_token": csrf}, follow_redirects=False)
    assert response.status_code == 503 and "try again in a few minutes" in response.text
