"""Every capped child gets fixed thread and arena limits (core/childenv.py), and a child that
parses uploaded bytes cannot read the keys or reach the network (core/sandbox.py, `confined`)."""

import os
import socket
import sys

import pytest

from readablestem.core import sandbox
from readablestem.core.childenv import child_env
from readablestem.web import uploads
from readablestem.web.isolated_convert import child_environment

REACH = """
import socket, sys
for pid in ("1", sys.argv[1]):
    try:
        open(f"/proc/{pid}/environ", "rb").read()
        print("read", pid)
    except OSError:
        pass
try:
    socket.create_connection(("127.0.0.1", int(sys.argv[2])), timeout=5)
    print("connected")
except OSError:
    pass
"""


def test_child_env_caps_threads_and_arenas_for_every_capped_child(monkeypatch):
    monkeypatch.setenv("OMP_NUM_THREADS", "64")  # the parent's own value must not leak through
    monkeypatch.setenv("ORT_DISABLE_TELEMETRY", "0")  # no telemetry to Microsoft from the models
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-for-children")
    for env in (child_env(), child_environment()):
        assert env["OMP_NUM_THREADS"] == "1" and env["MALLOC_ARENA_MAX"] == "2"
        assert env["ORT_DISABLE_TELEMETRY"] == "1"
        assert "ANTHROPIC_API_KEY" not in env


@pytest.mark.skipif(not sandbox.confinement_available(), reason="needs Landlock and seccomp")
def test_a_parser_child_cannot_read_the_parents_environ_or_open_a_socket():
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
        command = [sys.executable, "-I", "-S", "-c", REACH, str(os.getpid()), str(port)]
        done = sandbox.run_confined(command, child_env(), b"", 60)
    assert done.returncode == 0
    assert done.stdout.decode().split() == []


def test_a_child_that_never_stops_writing_is_ended_before_it_fills_this_process():
    flood = "import sys\nwhile True: sys.stdout.buffer.write(bytes(1 << 20))"
    command = [sys.executable, "-I", "-S", "-c", flood]
    with pytest.raises(sandbox.TooMuchOutput):
        sandbox.run_confined(command, child_env(), b"", 60, max_output=4 << 20)
    with pytest.raises(uploads.UploadRejected, match="office_failed"):
        uploads._office_child(command, b"", 60, max_output=4 << 20)


@pytest.mark.parametrize(
    "read",
    [
        lambda: uploads.check_word_isolated(b"PK"),
        lambda: uploads._run_office_child(b"PK", "/usr/bin/soffice", 60),
    ],
    ids=["check", "convert"],
)
def test_an_office_child_that_dies_without_an_answer_refuses_the_file(monkeypatch, read):
    monkeypatch.setattr(sys, "executable", "/bin/true")
    with pytest.raises(uploads.UploadRejected, match="office_failed"):
        read()
