"""observability.logging: content keys dropped, strings truncated, JSON shape,
exceptions without messages, and the request-logging middleware."""

from __future__ import annotations

import contextlib
import json
import logging
import socket
import threading
import time
from base64 import b64encode

import pytest
import structlog
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from fixtures.web.support import WebEnv
from readablestem.observability.logging import (
    DENYLIST,
    MAX_STRING,
    TRUNCATION_MARK,
    RequestLoggingMiddleware,
    configure_logging,
    exception_codes,
    is_denied_key,
    privacy_filter,
    uvicorn_log_options,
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
    app.add_middleware(RequestLoggingMiddleware)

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


def test_values_are_plain_data_truncated_and_scrubbed_when_nested():
    class Element(BaseModel):
        text: str

    out = privacy_filter(
        None,
        "info",
        {
            "event": "y" * 500,
            "job_id": "j1",
            "long": "z" * 300,
            "element": Element(text=SENTINEL),  # its repr would contain the text
            "nested": {"latex": SENTINEL, "pages": 3, "deeper": [{"email": SENTINEL}]},
            "_record": "internal",
        },
    )
    assert out["job_id"] == "j1"
    assert out["long"] == "z" * MAX_STRING + TRUNCATION_MARK
    assert len(out["event"]) == MAX_STRING + len(TRUNCATION_MARK)
    assert out["element"] == "<Element>"
    assert out["nested"] == {"pages": 3, "deeper": [{}]}
    assert out["_record"] == "internal"
    assert SENTINEL not in json.dumps(out)


@pytest.mark.parametrize("protocol", ["websocket", "h2c"])
def test_an_attempt_to_switch_protocols_is_one_request_without_its_address_in_the_log(
    capsys, tmp_path, protocol
):
    """On a real server: uvicorn's own lines stay free of the path and query, and the connection
    ends with the answer. The parser does not read the body of such a request, so bytes behind its
    headers would otherwise be answered as another one."""
    config = uvicorn.Config(WebEnv(tmp_path).app, port=0, **uvicorn_log_options())
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 15
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        address = server.servers[0].sockets[0].getsockname()
        behind = b"GET /robots.txt HTTP/1.1\r\nHost: x\r\n\r\n"
        with socket.create_connection(address, timeout=10) as connection:
            connection.sendall(
                f"GET /{SENTINEL}?email={SENTINEL} HTTP/1.1\r\nHost: x\r\nConnection: Upgrade\r\n"
                f"Upgrade: {protocol}\r\nSec-WebSocket-Version: 13\r\n"
                f"Sec-WebSocket-Key: {b64encode(bytes(16)).decode()}\r\n\r\n".encode()
            )
            answer = connection.recv(65536)
            with contextlib.suppress(ConnectionError):  # closed already, as it should be
                connection.sendall(behind)
                while more := connection.recv(65536):
                    answer += more
    finally:
        server.should_exit = True
        thread.join(15)
    out, err = capsys.readouterr()
    assert SENTINEL not in out + err
    assert [r["route"] for r in parse(out) if r["message"] == "request"] == ["unmatched"]
    assert answer.startswith(b"HTTP/1.1 404") and answer.count(b"HTTP/1.1 ") == 1


@pytest.mark.parametrize("ours_first", [True, False], ids=["ours-first", "uvicorn-first"])
def test_uvicorn_default_log_config_cannot_bypass_the_chain(capsys, ours_first):
    """`uvicorn.run` without `log_config=None` runs dictConfig with its own plain-text
    handlers (full path and query string, tracebacks with messages). Whichever runs
    last, uvicorn's records must still come out through the privacy chain."""

    async def app(scope, receive, send) -> None:  # never called
        return None

    if ours_first:
        configure_logging()
        uvicorn.Config(app)  # default log_config, as `readablestem serve` uses today
    else:
        uvicorn.Config(app)
        configure_logging()
    _uvicorn_lines()

    out, err = capsys.readouterr()
    assert SENTINEL not in out + err
    assert "callback" not in out + err  # the access log is dropped entirely
    records = parse(out)
    assert [r["message"] for r in records] == [
        "Exception in ASGI application",
        "Application startup complete.",
    ]
    assert records[0]["error_type"] == "builtins.RuntimeError"
    assert all(r["logger"] == "uvicorn.error" for r in records)
