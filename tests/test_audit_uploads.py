"""Launch audit: hostile uploads.

Size and page limits hold before anything is parsed or any model is called; a PDF that
crashes, hangs or balloons the parser costs a child process and nothing else; file names
cannot carry markup, paths or header injection; and one person cannot fill the database
or the queue.
"""

from __future__ import annotations

import io
import json
import subprocess
import sys
import time
import zlib
from pathlib import Path
from select import select as select_ready

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from fixtures import office
from fixtures.web.support import (
    ALICE,
    WebEnv,
    csrf_from,
    login,
    make_pdf,
    make_settings,
    token,
    upload,
)
from readablestem.core import sandbox, structure_move
from readablestem.core.childenv import child_env
from readablestem.pipeline.layout import analyze
from readablestem.web import page_images, pdf_probe, uploads
from readablestem.web.app import create_app
from readablestem.web.db import Blob, Job, QuotaDay, session_scope
from readablestem.web.uploads import UploadRejected, inspect_pdf_isolated, safe_filename
from tagged_support import no_pages_until_loaded


@pytest.fixture
def web(tmp_path):
    env = WebEnv(tmp_path, max_upload_mb=1, max_pages_per_job=5)
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        yield env


def rows(env, model) -> int:
    with session_scope(env.ctx.factory) as session:
        return int(session.scalar(select(func.count()).select_from(model)) or 0)


def pages_used(env) -> int:
    with session_scope(env.ctx.factory) as session:
        return int(session.scalar(select(func.coalesce(func.sum(QuotaDay.pages), 0))) or 0)


# --------------------------------------------------------------------------- limits first


def test_an_oversized_body_is_refused_before_the_pdf_is_opened(web, monkeypatch):
    opened = []
    monkeypatch.setattr(uploads, "_probe", lambda *a, **k: opened.append(1))  # the child
    monkeypatch.setattr(
        "readablestem.web.routes.jobs.inspect_upload", lambda *a, **k: opened.append(1)
    )
    big = b"%PDF-1.4\n" + b"0" * (2 * 1024 * 1024)
    response = upload(web.browser, big)
    assert response.status_code == 413
    assert opened == [] and rows(web, Job) == 0 and pages_used(web) == 0


def test_a_streamed_body_with_no_length_is_cut_off_at_the_limit(tmp_path):
    """A real server, a chunked body with no Content-Length: the limit holds while the body
    streams in, so the server stops reading long before the end of a huge body."""
    import socket
    import threading

    import httpx
    import uvicorn

    env = WebEnv(tmp_path, max_upload_mb=1, max_pages_per_job=5)
    read = [0]

    async def counting_app(scope, receive, send):
        async def counted():
            message = await receive()
            read[0] += len(message.get("body", b""))
            return message

        await env.app(scope, counted, send)

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(counting_app, host="127.0.0.1", port=port, log_config=None, access_log=False)
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 15
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        env.allow(ALICE)
        with httpx.Client(base_url=base, timeout=30) as client:
            client.post(
                "/dev-login",
                data={"csrf_token": csrf_from(client.get("/dev-login").text), "email": ALICE},
            )
            csrf = csrf_from(client.get("/app").text)
            sent = []

            def chunks():
                yield b'--b\r\nContent-Disposition: form-data; name="csrf_token"\r\n\r\n'
                yield csrf.encode() + b"\r\n"
                yield b'--b\r\nContent-Disposition: form-data; name="pdf"; filename="a.pdf"\r\n'
                yield b"Content-Type: application/pdf\r\n\r\n%PDF-1.4\n"
                for _ in range(256):  # 256 MiB offered, 1 MiB allowed
                    sent.append(1)
                    yield b"0" * (1024 * 1024)
                yield b"\r\n--b--\r\n"

            try:
                response = client.post(
                    "/jobs",
                    content=chunks(),
                    headers={"Content-Type": "multipart/form-data; boundary=b"},
                )
                assert response.status_code == 413
            except httpx.TransportError:
                pass  # the server closed the connection once it had its answer
        assert read[0] < 16 * 1024 * 1024, "the server read a body it was never going to accept"
        assert sent, "the body was offered"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
    with session_scope(env.ctx.factory) as session:
        assert session.scalar(select(func.count()).select_from(Job)) == 0


def test_too_many_parts_or_files_is_a_bad_form_not_a_crash(web):
    csrf = token(web.browser)
    from readablestem.web.access import INVITED_FILES_PER_UPLOAD as MAX_FILES_PER_UPLOAD

    # Several files are allowed (T3-4, tests/test_web_multiupload.py); a flood of them is not.
    files = [
        ("pdf", (f"{n}.pdf", make_pdf(1), "application/pdf"))
        for n in range(MAX_FILES_PER_UPLOAD + 5)
    ]
    response = web.browser.post("/jobs", data={"csrf_token": csrf}, files=files)
    assert response.status_code in {400, 413}
    many = {f"f{n}": "x" for n in range(60)} | {"csrf_token": csrf}
    response = web.browser.post(
        "/jobs", data=many, files={"pdf": ("a.pdf", make_pdf(1), "application/pdf")}
    )
    assert response.status_code in {400, 413}
    assert rows(web, Job) == 0


def test_too_many_pages_is_refused_without_spending_the_daily_allowance(web):
    response = upload(web.browser, make_pdf(6))
    assert response.status_code == 422
    assert "one file is up to 5 pages" in response.text
    assert rows(web, Job) == 0 and rows(web, Blob) == 0 and pages_used(web) == 0


def test_the_content_type_and_the_name_do_not_make_a_pdf(web):
    for name, body in [
        ("x.pdf", b"<html><script>alert(1)</script></html>"),
        ("x.pdf", b"PK\x03\x04" + b"0" * 100),  # a zip
        ("x.pdf", b"MZ" + b"0" * 100),
        ("x.pdf", b""),
    ]:
        response = upload(web.browser, body, filename=name)
        assert response.status_code in {400, 415}, body[:8]
    assert rows(web, Job) == 0


# --------------------------------------------------------------------------- the parser


def pdf_object_file(*objects: bytes, trailer_extra: bytes = b"") -> bytes:
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R %s>>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        trailer_extra,
        xref,
    )
    return bytes(out)


def page_tree_cycle() -> bytes:
    return pdf_object_file(
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [2 0 R 3 0 R] /Count 2 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>",
    )


def lying_page_count() -> bytes:
    return pdf_object_file(
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1000000000 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>",
    )


def huge_page() -> bytes:
    return pdf_object_file(
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 1000000 1000000] >>",
    )


def endless_stream_length() -> bytes:
    return pdf_object_file(
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R >>",
        b"<< /Length 999999999999 >>\nstream\nBT ET\nendstream",
    )


def truncated(fraction: float) -> bytes:
    data = make_pdf(3)
    return data[: int(len(data) * fraction)]


HOSTILE = {
    "page tree that points at itself": page_tree_cycle(),
    "page count that lies": lying_page_count(),
    "a page a million points wide": huge_page(),
    "a stream length past the end of the file": endless_stream_length(),
    "garbage after the header": b"%PDF-1.7\n" + bytes(range(256)) * 400,
    "header only": b"%PDF-1.7\n",
    "truncated at 10 percent": truncated(0.1),
    "truncated at 50 percent": truncated(0.5),
    "truncated at 90 percent": truncated(0.9),
    "text file with a PDF header buried in it": b"hello\n" * 50 + b"%PDF-1.4\n" + b"x" * 500,
}


def test_a_hostile_pdf_through_the_form_is_a_page_not_a_500(web):
    for name, body in HOSTILE.items():
        response = upload(web.browser, body)
        assert response.status_code in {303, 400, 415, 422}, (name, response.status_code)
    assert rows(web, Job) == sum(
        1
        for name, body in HOSTILE.items()
        if _accepted(body)  # whatever the probe accepts is a small, ordinary job
    )


def _accepted(body: bytes) -> bool:
    try:
        inspect_pdf_isolated(body, max_pages=5, timeout_s=20)
    except UploadRejected:
        return False
    return True


def flate_zeros(size: int) -> bytes:
    compressor = zlib.compressobj(9)
    chunk = b"\0" * (1 << 24)
    out = bytearray()
    for _ in range(size >> 24):
        out += compressor.compress(chunk)
    return bytes(out + compressor.flush())


def test_a_decompression_bomb_costs_a_child_process_for_a_bounded_time():
    """About 1 MB of PDF that inflates to 1 GiB of page content. The probe refuses it by the
    content budget, before it parses the page, and the answer is a category; the web process
    never holds the inflated bytes."""
    stream = flate_zeros(1 << 30)
    assert len(stream) < 2 * 1024 * 1024
    bomb = pdf_object_file(
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R >>",
        b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(stream) + stream + b"\nendstream",
    )
    started = time.monotonic()
    with pytest.raises(UploadRejected) as rejected:
        inspect_pdf_isolated(bomb, max_pages=5, timeout_s=1.5)
    assert rejected.value.code == "content_too_large"
    assert time.monotonic() - started < 15


def test_the_probe_child_gets_no_secrets_from_the_environment(monkeypatch):
    """The child parses bytes from the internet in C. It is started with a minimal
    environment, so a bug in the parser cannot read the keys of the server's own."""
    for name in ("SESSION_SECRET", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "DATABASE_URL"):
        monkeypatch.setenv(name, "not-a-real-value")
    seen = {}
    real = uploads.subprocess.Popen

    def spy(argv, *args, **kwargs):
        seen.update(kwargs.get("env") or {"INHERITED": "all"})
        if str(sandbox.LAUNCHER) in argv:  # confined: the program's own is in the launcher's spec
            seen.update(json.loads(argv[-1])["env"])
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(uploads.subprocess, "Popen", spy)
    assert inspect_pdf_isolated(make_pdf(1), max_pages=5) == 1
    assert seen and "INHERITED" not in seen, "the child inherited the whole environment"
    assert "not-a-real-value" not in seen.values()


def test_the_upload_children_do_not_load_the_pipeline():
    """Every file of an upload has fresh processes of its own, so what one loads is paid for each
    file: a module of the conversion they do not use took half of the time a small file did."""
    scan = (Path(__file__).parent / "fixtures" / "handwriting" / "scan_ocr.pdf").read_bytes()
    for args, sent in (
        (["readablestem.web.pdf_probe", "5", "image_pages"], scan),
        (["readablestem.web.office_convert", "--check"], office.docx()),
    ):
        done = subprocess.run(
            [sys.executable, "-X", "importtime", "-m", *args],
            input=sent,
            env=child_env(),
            capture_output=True,
            check=True,
        )
        assert json.loads(done.stdout)["ok"] is True
        loaded = done.stderr.decode()
        assert "readablestem.core" in loaded and "readablestem.core.types" not in loaded, args


def test_a_file_that_grows_past_its_size_when_moved_is_refused_as_too_large(monkeypatch):
    """The moved bytes are what is stored: over the size cap (the upload's size and limit) the
    upload is refused with the usual too-large answer, before they are held."""
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 100), "x")
    root = doc.get_new_xref()
    doc.update_object(root, "<< /Type /StructTreeRoot /K [] >>")
    doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
    packed = doc.tobytes(garbage=4, deflate=True, use_objstms=1)
    pages, _, moved = uploads.inspect_upload(packed, max_pages=5, max_bytes=1 << 20)
    assert pages == 1 and moved
    with pytest.raises(UploadRejected) as rejected:
        uploads.inspect_upload(packed, max_pages=5, max_bytes=len(packed))
    assert rejected.value.code == "too_large"
    # A child whose write runs out of memory says the same, not "unreadable", and the
    # file is not written again without object streams (which holds the same objects).
    monkeypatch.setattr(pdf_probe, "limit_memory", lambda *_: None)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(packed)))
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(io.BytesIO()))

    def exhausted(*_args, **_kwargs):
        raise MemoryError

    monkeypatch.setattr(pymupdf.Document, "tobytes", exhausted)
    assert pdf_probe.main(["check", "5", str(len(packed)), "-"]) == 0
    sys.stdout.flush()
    assert json.loads(sys.stdout.buffer.getvalue().splitlines()[0])["code"] == "too_large"
    # The conversion's own move of such a file is an allocation failure too (the conversion child
    # ends "conversion_oom"), not an unreadable file.
    with pytest.raises(MemoryError):
        analyze(packed)
    monkeypatch.undo()
    # A file the probe's own open has no room for is too large, not unreadable.
    moved = structure_move.for_pages(packed)
    monkeypatch.setattr(pymupdf, "open", exhausted)
    with pytest.raises(pdf_probe.ProbeRejected) as rejected:
        pdf_probe.page_sizes(moved)
    assert rejected.value.code == "too_large"
    monkeypatch.undo()
    # Pages that cannot be listed are not "the same pages": a written file is not called clean
    # because neither it nor the original gave a list.

    def unlistable(*_args, **_kwargs):
        raise RuntimeError("no page")

    monkeypatch.setattr(pymupdf.Document, "page_xref", unlistable)
    with pytest.raises(structure_move.NotMoved):
        structure_move.move(packed)
    monkeypatch.undo()


def fake_child(monkeypatch, path, says: str) -> None:
    """Every child is a script that reads the upload (its size is an argument) and runs `says`."""
    path.write_text(f'#!/bin/sh\nhead -c "$5" > /dev/null\n{says}\n')
    path.chmod(0o755)
    monkeypatch.setattr(uploads.sys, "executable", str(path))


GIVES = """printf '{"ok": true, "pages": 1, "bytes": 8}\\n%%PDF-1.4'"""  # a file of 8 bytes
CHECKED = """cat > /dev/null; echo '{"ok": true, "pages": 1}'"""  # once the parent has it


def test_only_a_child_that_said_it_all_gives_the_bytes_that_are_stored(monkeypatch, tmp_path):
    """The child of an upload gives the bytes to store before it checks the pages. They are taken
    only where it then ends well, and only as many as it said."""
    packed, child = make_pdf(1), tmp_path / "child.sh"
    fake_child(monkeypatch, child, f"{GIVES}; {CHECKED}")
    assert uploads.inspect_upload(packed, max_pages=5)[2] == b"%PDF-1.4"
    for says, code in (
        (f"{GIVES}; exit 3", "unreadable"),
        (f"{GIVES}; exit 0", "unreadable"),
        (f"{GIVES}; {CHECKED}; exit 3", "unreadable"),
        # one the kernel killed (its memory ran out: SIGKILL that this process did not send)
        (f"{GIVES}; kill -9 $$", "too_large"),
        (f"{GIVES}; echo more; {CHECKED}", "unreadable"),  # too many bytes
        (GIVES.replace("8", "9") + "; exit 0", "unreadable"),  # too few
        (GIVES.replace("8", str(1 << 40)), "too_large"),
    ):
        fake_child(monkeypatch, child, says)
        with pytest.raises(UploadRejected) as rejected:
            uploads.inspect_upload(packed, max_pages=5, max_bytes=1 << 20)
        assert rejected.value.code == code, says


def test_no_child_is_left_when_its_thread_cannot_start(monkeypatch, tmp_path):
    """A server out of threads fails the check, and still ends the child it had started."""
    fake_child(monkeypatch, tmp_path / "child.sh", f"{GIVES}; exec sleep 60")
    started, popen = [], subprocess.Popen

    def child(*args, **kwargs):
        started.append(popen(*args, **kwargs))
        return started[-1]

    def no_thread(_thread):
        raise RuntimeError("can't start new thread")

    with monkeypatch.context() as patch:
        patch.setattr(uploads.subprocess, "Popen", child)
        patch.setattr(uploads.threading.Thread, "start", no_thread)
        with pytest.raises(RuntimeError):
            uploads.inspect_upload(make_pdf(1), max_pages=5)
    try:
        assert [process.poll() is not None for process in started] == [True]
    finally:
        for process in started:
            process.kill()


def test_the_bytes_to_store_are_out_of_reach_before_a_page_is_loaded():
    """Code running through a hostile page could rewrite what its process has not handed over: the
    child says nothing of the pages until the parent has every byte and ends its stdin."""
    packed = make_pdf(1)
    args = ["readablestem.web.pdf_probe", "check", "5", str(len(packed)), "-"]
    with subprocess.Popen(
        [sys.executable, "-m", *args],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        env=child_env(),
        bufsize=0,
    ) as child:
        assert child.stdin and child.stdout
        child.stdin.write(packed)
        size = json.loads(child.stdout.readline())["bytes"]
        moved = b""
        while len(moved) < size:
            moved += child.stdout.read(size - len(moved))
        assert select_ready([child.stdout], [], [], 0.5)[0] == []
        child.stdin.close()
        assert json.loads(child.stdout.read()) == {"ok": True, "pages": 1}


def test_a_file_too_slow_to_check_is_never_called_unreadable(monkeypatch, tmp_path):
    """A child stopped at its time limit says nothing of the file: a long typed PDF within the
    limits was refused as unreadable. Each step that reads the upload says "too_slow"."""
    packed = make_pdf(1)
    slow = tmp_path / "child.sh"
    for says, call in (
        ("exec sleep 60", lambda: uploads.inspect_upload(packed, max_pages=5, timeout_s=0.3)),
        (
            f"{GIVES}; exec sleep 60",
            lambda: uploads.inspect_upload(packed, max_pages=5, timeout_s=1),
        ),
        ("exec sleep 60", lambda: uploads.extract_part_isolated(packed, [0], timeout_s=0.3)),
    ):
        fake_child(monkeypatch, slow, says)
        with pytest.raises(UploadRejected) as rejected:
            call()
        assert rejected.value.code == "too_slow", says


@pytest.mark.skipif(not sandbox.confinement_available(), reason="no child can be confined here")
def test_a_file_is_read_by_the_child_that_waited_or_a_new_one_if_that_died(monkeypatch, tmp_path):
    """The web server keeps one child started. It answers the next question and no other is
    started for it; one that was killed while it waited costs nobody an answer; and none is left
    when the server has stopped."""
    waiters, others, popen = [], [], subprocess.Popen

    def child(argv, *args, **kwargs):
        started = popen(argv, *args, **kwargs)
        (waiters if json.loads(argv[-1])["cmd"][-1] == "wait" else others).append(started)
        return started

    def one_waits(count):
        until = time.monotonic() + 30
        while len(waiters) < count and time.monotonic() < until:
            time.sleep(0.01)
        assert len(waiters) == count

    monkeypatch.setattr(uploads.subprocess, "Popen", child)
    with TestClient(create_app(make_settings(tmp_path), child_waits=True)):
        one_waits(1)
        assert inspect_pdf_isolated(make_pdf(2), max_pages=5) == 2
        assert (len(others), waiters[0].poll()) == (0, 0)
        one_waits(2)
        waiters[1].kill()
        assert inspect_pdf_isolated(make_pdf(3), max_pages=5) == 3
        assert len(others) == 1
        one_waits(3)
    assert None not in [one.poll() for one in waiters + others]


def test_a_child_does_not_move_bytes_the_server_vouches_for_and_moves_every_other():
    """A file with no page once MuPDF has loaded it is one `move` refuses. A child given it as
    bytes the server vouches for (`structure_move.vouch`: their digest is the recorded one)
    reads them as they are; given the same bytes any other way it moves them, and refuses."""
    empty = no_pages_until_loaded(copies=False)
    assert page_images.page_sizes(structure_move.vouch(empty, structure_move.digest(empty))) == {}
    with pytest.raises(page_images.RenderFailed):
        page_images.page_sizes(empty)
    with pytest.raises(page_images.RenderFailed):  # the digest of other bytes vouches for nothing
        page_images.page_sizes(structure_move.vouch(empty, structure_move.digest(b"other")))


# --------------------------------------------------------------------------- names


HOSTILE_NAMES = [
    "../../etc/passwd.pdf",
    "bad\r\nSet-Cookie: pwned=1.pdf",
    "<script>alert(1)</script>.pdf",
    "",
]


@pytest.mark.parametrize("raw", HOSTILE_NAMES)
def test_safe_filename_is_a_short_plain_base_name(raw):
    name = safe_filename(raw)
    assert 0 < len(name) <= 200
    assert "/" not in name and "\\" not in name and ".." not in name.split(".")[0:1]
    assert all(ord(ch) >= 32 and ch not in "\x7f‮‭⁦⁧" for ch in name)


# --------------------------------------------------------------------------- quotas


def test_one_person_cannot_store_without_limit(tmp_path, monkeypatch):
    from readablestem.web import intake

    monkeypatch.setattr(intake, "MAX_LIVE_JOBS_PER_USER", 3)  # the same check, fewer uploads
    MAX_LIVE_JOBS_PER_USER = intake.MAX_LIVE_JOBS_PER_USER
    env = WebEnv(tmp_path, per_user_daily_page_quota=1000)
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        stored = 0
        for _ in range(MAX_LIVE_JOBS_PER_USER + 3):
            response = upload(client, make_pdf(1), keep=True)
            if response.status_code == 303:
                stored += 1
                while env.run_worker():
                    pass
            else:
                assert response.status_code == 429
                assert "delete" in response.text.lower()
        assert stored == MAX_LIVE_JOBS_PER_USER
        assert csrf_from(client.get("/app").text)
