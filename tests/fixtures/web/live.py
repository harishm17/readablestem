"""The two set-ups every browser test file needs: the app served on a free port, and a
document uploaded through the form and converted.

Imported as `fixtures.web.live`. Nothing here is a pytest fixture: a test file wraps these in
its own `site` and `job` fixtures and passes what differs (settings, the converter's output,
who is allowed in, whether the worker runs).
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager

from fixtures.web.support import ALICE, WebEnv


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextmanager
def live_site(
    env: WebEnv,
    *,
    output=None,
    allow: Iterable[str] = (ALICE,),
    port: int | None = None,
) -> Iterator[WebEnv]:
    """Serve `env.app` with uvicorn in a thread of this process (so a test can still patch
    what a request calls and use `env.run_worker()`), set `env.base` and `env.port`, and let
    `allow` sign in. `output` is what the fake converter makes of every upload. `port`: a port
    the settings already name (`base_url`); by default a free one."""
    import uvicorn

    if output is not None:
        env.converter.output = output
    port = port or free_port()
    server = uvicorn.Server(
        uvicorn.Config(env.app, host="127.0.0.1", port=port, log_level="warning", lifespan="on")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 15
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        assert server.started, "uvicorn did not start"
        env.port = port  # type: ignore[attr-defined]
        env.base = f"http://127.0.0.1:{port}"  # type: ignore[attr-defined]
        for email in allow:
            env.allow(email)
        yield env
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def sign_in(page, base: str, email: str) -> None:
    """Sign in on the development sign-in page."""
    page.goto(f"{base}/dev-login")
    page.get_by_label("Email address").fill(email)
    page.get_by_role("button", name="Sign in").click()


def uploaded_job(
    site: WebEnv,
    browser,
    pdf: bytes,
    *,
    name: str = "notes.pdf",
    email: str = ALICE,
    javascript: bool = True,
    convert: bool = True,
) -> str:
    """Sign in in a browser of its own, upload `pdf` through the form and return the job id.
    With `convert`, the worker then runs, so the job is finished; without it the job is queued."""
    context = browser.new_context(java_script_enabled=javascript)
    page = context.new_page()
    sign_in(page, site.base, email)
    page.goto(f"{site.base}/app")
    page.locator("#pdf").set_input_files(
        files=[{"name": name, "mimeType": "application/pdf", "buffer": pdf}]
    )
    page.get_by_role("button", name="Upload and convert").click()
    page.wait_for_url(f"{site.base}/jobs/*")
    job_id = page.url.rsplit("/", 1)[-1]
    context.close()
    if convert:
        assert site.run_worker() == job_id
    return job_id
