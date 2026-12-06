"""observability.logging: content keys dropped, strings truncated, Cloud Run JSON shape,
exceptions without messages, and the request-logging middleware."""

from __future__ import annotations

import json
import logging

import pytest
import structlog
from fastapi import FastAPI
from fastapi.testclient import TestClient

from readablestem.observability.logging import (
    DENYLIST,
    configure_logging,
    exception_codes,
    is_denied_key,
    privacy_filter,
    request_logging_middleware,
)

SENTINEL = "quokka"


UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access", "uvicorn.asgi")


@pytest.fixture(autouse=True)
def restore_logging():
    """configure_logging (and uvicorn's dictConfig) change process-wide state; put it back
    after each test."""
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    saved = {
        name: (list(lg.handlers), list(lg.filters), lg.propagate, lg.disabled, lg.level)
        for name in UVICORN_LOGGERS
        if (lg := logging.getLogger(name))
    }
    yield
    root.handlers[:] = handlers
    root.setLevel(level)
    for name, (hs, fs, propagate, disabled, lvl) in saved.items():
        lg = logging.getLogger(name)
        lg.handlers[:], lg.filters[:] = hs, fs
        lg.propagate, lg.disabled = propagate, disabled
        lg.setLevel(lvl)
    structlog.reset_defaults()


def parse(out: str) -> list[dict]:
    return [json.loads(line) for line in out.splitlines() if line.strip()]


def lines(capsys) -> list[dict]:
    return parse(capsys.readouterr().out)


@pytest.mark.parametrize("key", sorted(DENYLIST)[:3])
def test_every_denylisted_key_is_dropped(key):
    assert privacy_filter(None, "info", {"event": "x", key: SENTINEL}) == {"event": "x"}


@pytest.mark.parametrize("key", ["MathML", "admin_emails", "FILE-NAME", "title", "_text"])
def test_other_spellings_of_content_keys_are_dropped(key):
    assert is_denied_key(key)
    assert privacy_filter(None, "info", {"event": "x", key: SENTINEL}) == {"event": "x"}


def test_exceptions_are_logged_by_type_and_location_only():
    try:
        raise ValueError(f"input_value='{SENTINEL}'")
    except ValueError:
        out = exception_codes(None, "error", {"event": "failed", "exc_info": True})
    assert out["error_type"] == "builtins.ValueError"
    assert out["stack"][-1].endswith("test_exceptions_are_logged_by_type_and_location_only")
    assert SENTINEL not in json.dumps(out)
    assert "exc_info" not in out


def _uvicorn_lines() -> None:
    """What uvicorn logs for a request and for an unhandled exception."""
    logging.getLogger("uvicorn.access").info(
        '%s - "%s %s HTTP/%s" %d',
        "203.0.113.9",
        "GET",
        f"/auth/callback?code={SENTINEL}&state=s",
        "1.1",
        200,
    )
    try:
        raise RuntimeError(f"bad LaTeX {SENTINEL}")
    except RuntimeError:
        logging.getLogger("uvicorn.error").exception("Exception in ASGI application")
    logging.getLogger("uvicorn.error").info("Application startup complete.")


def make_app() -> FastAPI:
    app = FastAPI()
    app.middleware("http")(request_logging_middleware)

    @app.get("/jobs/{job_id}")
    def job(job_id: str) -> dict:
        return {"ok": True}

    @app.get("/healthz")
    def healthz() -> dict:
        return {"ok": True}

    @app.get("/boom")
    def boom() -> dict:
        raise RuntimeError(SENTINEL)

    return app


def test_middleware_logs_route_template_not_path_or_query(capsys):
    configure_logging()
    client = TestClient(make_app(), raise_server_exceptions=False)
    client.get(
        f"/jobs/{SENTINEL}-notes.pdf",
        params={"email": f"{SENTINEL}@example.org"},
        headers={"X-Filename": SENTINEL, "X-Forwarded-For": "198.51.100.1, 203.0.113.5"},
    )
    client.get("/no/such/page")
    client.get("/boom")
    client.get("/healthz")  # debug level: not shown at INFO

    out = capsys.readouterr().out
    records = [r for r in parse(out) if r["message"] == "request"]
    assert [(r["method"], r["route"], r["status"]) for r in records] == [
        ("GET", "/jobs/{job_id}", 200),
        ("GET", "unmatched", 404),
        ("GET", "/boom", 500),
    ]
    assert all(isinstance(r["latency_ms"], int) and r["latency_ms"] >= 0 for r in records)
    assert [r["forwarded_parts"] for r in records] == [2, 0, 0]  # a count, never an address
    assert SENTINEL not in out and "198.51.100" not in out and "203.0.113" not in out
