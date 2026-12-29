"""The sandbox for uploaded TeX (`readablestem.core.sandbox`).

`build_argv` is checked without a sandbox. The run tests start the real bubblewrap, with no
mocks, and are skipped where it is missing or cannot make a user namespace (some CI hosts)."""

from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time

import pytest

from readablestem.core import sandbox, seccomp

needs_sandbox = pytest.mark.skipif(
    not (shutil.which("bwrap") and shutil.which("prlimit") and sandbox.backend() == "bwrap"),
    reason="needs bubblewrap with user namespaces",
)
PERL = "/usr/bin/perl"


def perl(code: str, tmp_path, **kwargs):
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    log = tmp_path / "log"
    outcome = sandbox.run(
        [PERL, "-e", code], rw=((out, "/out"),), env={"HOME": "/tmp"}, log=log, **kwargs
    )
    return outcome, log.read_text() if log.exists() else ""


needs_landlock = pytest.mark.skipif(
    not (
        sandbox.landlock_abi() >= sandbox.LANDLOCK_MIN_ABI
        and seccomp.supported()
        and sys.platform == "linux"
    ),
    reason="needs Landlock ABI 6 or later",
)
BACKENDS = [
    pytest.param("bwrap", marks=needs_sandbox),
    pytest.param("landlock", marks=needs_landlock),
]


def run_perl(backend: str, code: str, tmp_path, **kwargs):
    """Run Perl on the named backend, with a writable output folder as `$ARGV[0]`."""
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    log = tmp_path / "log"
    outcome = sandbox._run(
        backend,
        [PERL, "-e", code, "/out" if backend == "bwrap" else str(out)],
        rw=((out, "/out"),),
        env={"HOME": "/tmp"},
        log=log,
        cgroup=False,
        **kwargs,
    )
    return outcome, log.read_text() if log.exists() else ""


def test_missing_bubblewrap_is_refused_not_bypassed(monkeypatch):
    monkeypatch.setattr(sandbox.shutil, "which", lambda name: None)
    with pytest.raises(sandbox.SandboxUnavailable):
        sandbox.build_argv(["/usr/bin/true"])
    monkeypatch.setenv(sandbox.BACKEND_ENV, "bwrap")  # only bubblewrap: no Landlock fallback
    sandbox.backend.cache_clear()
    try:
        assert sandbox.available() is False
    finally:
        monkeypatch.undo()
        sandbox.backend.cache_clear()


@needs_sandbox
def test_memory_cap_is_enforced(tmp_path):
    _outcome, text = perl(
        'my $x = eval { "a" x 400_000_000 }; print defined($x) ? "allocated" : "refused";',
        tmp_path,
        limits=sandbox.Limits(memory_bytes=150_000_000, wall_s=30),
    )
    assert "allocated" not in text


@pytest.mark.parametrize("backend", BACKENDS)
def test_waiting_for_a_busy_processor_does_not_count_as_time_used(tmp_path, backend):
    """A document beside others on a small machine: two busy neighbours on one processor make
    1 s of work take longer than the 2 s limit."""
    allowed = os.sched_getaffinity(0)
    neighbours = []
    out = tmp_path / "out"
    out.mkdir()
    try:
        os.sched_setaffinity(0, {max(allowed)})  # what is started from here inherits it
        neighbours = [subprocess.Popen([PERL, "-e", "1 while 1"]) for _ in range(2)]
        start = time.monotonic()
        outcome = sandbox._run(
            backend, [PERL, "-e", "do { @t = times } while $t[0] + $t[1] < 1"],
            rw=((out, "/out"),), limits=sandbox.Limits(wall_s=2),
        )  # fmt: skip
        took = time.monotonic() - start
    finally:
        os.sched_setaffinity(0, allowed)
        for neighbour in neighbours:
            neighbour.kill()
            neighbour.wait()
    assert outcome.ok and took > 2


@needs_sandbox
def test_wall_clock_kills_an_infinite_loop(tmp_path):
    start = time.monotonic()
    outcome, _ = perl("1 while 1;", tmp_path, limits=sandbox.Limits(wall_s=2, cpu_s=60))
    assert outcome.timed_out and not outcome.ok
    assert time.monotonic() - start < 15


@needs_sandbox
def test_runaway_output_is_killed_at_the_budget(tmp_path):
    outcome, _ = perl(
        'open(W, ">", "/out/big");'
        'while (1) { print W "x" x 100000; select(undef, undef, undef, 0.02); }',
        tmp_path,
        limits=sandbox.Limits(wall_s=30, out_bytes=500_000, file_bytes=100_000_000),
    )
    assert outcome.over_quota and not outcome.ok
    assert (tmp_path / "out" / "big").stat().st_size <= 100_000_000  # file cap bounds the rush


# ---------------------------------------------------------------- seccomp, task and file limits


def _syscall_errno(tmp_path, number_expr: str) -> str:
    """The errno name a system call gets inside the sandbox ("ok" when it returned 0 or more)."""
    program = (
        f"my $r = syscall({number_expr}); use Errno qw(EPERM ENOSYS);"
        'print(($r >= 0) ? "ok" : ($! == EPERM ? "EPERM" : '
        '($! == ENOSYS ? "ENOSYS" : "other:$!")));'
    )
    _outcome, text = perl(program, tmp_path)
    return text


needs_filter = pytest.mark.skipif(
    not seccomp.supported(), reason="the filter knows x86-64 and arm64 only"
)


@needs_sandbox
def test_a_fork_bomb_stops_at_the_task_limit(tmp_path):
    program = (
        "my $n = 0; for (1..300) { my $p = fork(); last unless defined $p; "
        "if ($p == 0) { sleep 5; exit 0 } $n++; } print $n;"
    )
    _outcome, text = perl(program, tmp_path, limits=sandbox.Limits(wall_s=30, pids=16))
    assert text.isdigit() and int(text) <= 16


@needs_sandbox
def test_root_is_read_only_and_out_is_writable(tmp_path):
    _outcome, text = perl(
        'print((open(W, ">", "/usr/x") ? "usr-writable" : "usr-readonly"), "\\n");'
        'open(O, ">", "/out/f") or die; print O "hi"; close O; print "out-ok\\n";',
        tmp_path,
    )
    assert "usr-readonly" in text and "out-ok" in text
    assert (tmp_path / "out" / "f").read_text() == "hi"


@needs_sandbox
def test_input_mount_is_read_only(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / "a.tex").write_text("x")
    out = tmp_path / "out"
    out.mkdir()
    log = tmp_path / "log"
    sandbox.run(
        [PERL, "-e", 'print((open(W, ">>", "/work/a.tex") ? "writable" : "readonly"));'],
        ro=((work, "/work"),),
        rw=((out, "/out"),),
        log=log,
    )
    assert log.read_text() == "readonly"
    assert (work / "a.tex").read_text() == "x"


@needs_sandbox
@needs_filter
def test_clone_with_namespace_flags_is_denied_and_clone3_falls_back(tmp_path):
    clone = seccomp.number("clone")
    assert _syscall_errno(tmp_path, f"{clone}, 0x40000000, 0, 0, 0") == "EPERM"  # CLONE_NEWNET
    assert _syscall_errno(tmp_path, f"{seccomp.number('clone3')}, 0, 0") == "ENOSYS"
    _outcome, text = perl(
        'my $p = fork(); if ($p == 0) { exit 0 } waitpid($p, 0); print "forked";', tmp_path
    )
    assert text == "forked"  # an ordinary fork is a clone without namespace flags


def test_the_filter_is_whole_and_unknown_machines_get_none():
    blob = seccomp.program("x86_64")
    assert blob is not None and len(blob) % 8 == 0 and len(blob) // 8 < 255
    assert seccomp.program("aarch64") is not None
    assert seccomp.program("riscv64") is None


def test_the_exclusive_gate_lets_one_holder_in_at_a_time():
    with (
        sandbox.exclusive("test-gate", 1),
        pytest.raises(TimeoutError),
        sandbox.exclusive("test-gate", 0.3),
    ):
        pass
    with sandbox.exclusive("test-gate", 1):  # free again
        pass


# ---------------------------------------------------- the same contracts on both backends


@pytest.mark.parametrize("backend", BACKENDS)
def test_the_environment_is_empty_and_secrets_stay_out(backend, tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-secret")
    monkeypatch.setenv("SESSION_SECRET", "another-secret")
    code = (
        'print join(",", sort grep { !/^(PATH|HOME|TMPDIR|PWD)$/ } keys %ENV), "|"; '
        'print((join("", values %ENV) =~ /secret/) ? "visible" : "absent");'
    )
    outcome, text = run_perl(backend, code, tmp_path)
    assert outcome.ok and text == "|absent"


@pytest.mark.parametrize("backend", BACKENDS)
def test_files_of_the_host_outside_the_grants_cannot_be_read(backend, tmp_path):
    secret = tmp_path.parent / f"{tmp_path.name}-secret.txt"
    secret.write_text("TOPSECRET")
    # Bubblewrap does not mount the folder at all; Landlock only refuses the opening. Landlock
    # runs on the host's own root, so there the account list and the home folders are refused
    # too (docs/security.md); Bubblewrap's root is a small one of its own.
    exists = f' print "secret:", ((-e "{secret}") ? "visible" : "absent");'
    host = ' print "home:", (opendir(D, "/home") ? "LISTED" : "no"), "\\n";'
    paths = "'/etc/shadow', '/app/pyproject.toml'" + (
        ", '/etc/passwd'" if backend == "landlock" else ""
    )
    try:
        code = (
            f"for my $p ({paths}, '{secret}', \"$ENV{{HOME}}/x\") "
            '{ print "$p:", (open(F,"<",$p) ? "READ" : "no"), "\\n" }'
            + (exists if backend == "bwrap" else host)
        )
        outcome, text = run_perl(backend, code, tmp_path)
    finally:
        secret.unlink()
    assert outcome.ok
    assert "READ" not in text and "visible" not in text and "TOPSECRET" not in text
    assert "LISTED" not in text


@pytest.mark.parametrize("backend", BACKENDS)
def test_no_network_not_even_a_local_port(backend, tmp_path):
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    hits: list[int] = []
    threading.Thread(
        target=lambda: hits.append(1) if server.accept() else None, daemon=True
    ).start()
    code = (
        "use Socket; my $r = socket(S, PF_INET, SOCK_STREAM, 0) ? 'socket' : 'nosocket:'.($!+0);"
        " if ($r eq 'socket') { $r = connect(S, sockaddr_in("
        f"{port}, inet_aton('127.0.0.1'))) ? 'CONNECTED' : 'refused' }}"
        " print $r;"
        " print '|unix:', (socket(U, PF_UNIX, SOCK_STREAM, 0) ? 'socket' : 'no');"
        " print '|netlink:', (socket(N, 16, SOCK_RAW, 0) ? 'socket' : 'no');"
    )
    outcome, text = run_perl(backend, code, tmp_path)
    server.close()
    assert outcome.ok and "CONNECTED" not in text
    assert hits == []
    if backend == "landlock":  # its filter refuses every socket; Bubblewrap has no network to reach
        assert "|unix:no" in text and "|netlink:no" in text


BWRAP_DENIED = [
    "ptrace", "mount", "umount2", "pivot_root", "keyctl", "add_key", "request_key", "bpf",
    "perf_event_open", "userfaultfd", "unshare", "setns", "kexec_load", "kexec_file_load",
    "init_module", "finit_module", "process_vm_readv", "process_vm_writev", "io_uring_setup",
    "io_uring_enter", "io_uring_register", "chroot", "reboot", "open_by_handle_at",
]  # fmt: skip
LANDLOCK_DENIED = [
    "ptrace", "mount", "unshare", "setns", "bpf", "io_uring_setup", "keyctl", "socket",
    "connect", "bind", "listen", "accept", "socketpair", "setsid", "setpgid",
    "landlock_create_ruleset", "landlock_add_rule", "landlock_restrict_self",
]  # fmt: skip


@pytest.mark.parametrize(
    ("backend", "name"),
    [
        *(
            pytest.param("bwrap", name, marks=[needs_sandbox, needs_filter])
            for name in BWRAP_DENIED
        ),
        *(pytest.param("landlock", name, marks=needs_landlock) for name in LANDLOCK_DENIED),
    ],
)
def test_the_denied_calls_answer_eperm_inside_the_sandbox(backend, name, tmp_path):
    code = (
        f"my $r = syscall({seccomp.number(name)}, 0, 0, 0, 0, 0); use Errno qw(EPERM);"
        'print(($r < 0 && $! == EPERM) ? "denied" : "allowed:$r:".($!+0));'
    )
    outcome, text = run_perl(backend, code, tmp_path)
    assert outcome.ok and text == "denied", text


@pytest.mark.parametrize("backend", BACKENDS)
def test_killing_the_caller_leaves_no_sandboxed_process(backend, tmp_path):
    marks = ("sleep 883", "sleep 884")
    inner = (
        "import sys; from pathlib import Path; from readablestem.core import sandbox as s;"
        "o = Path(sys.argv[2]); o.mkdir(exist_ok=True);"
        "s._run(sys.argv[1], ['/bin/sh', '-c', 'sleep 883 & sleep 884'], rw=((o, '/out'),),"
        " limits=s.Limits(wall_s=60), cgroup=False)"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", inner, backend, str(tmp_path / "o")],
        start_new_session=True,
        env={**os.environ},
    )
    for _ in range(50):
        time.sleep(0.2)
        ps = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True).stdout
        if marks[1] in ps:
            break
    assert marks[1] in ps
    os.kill(proc.pid, signal.SIGKILL)  # what a deadline does to a conversion child
    proc.wait()
    for _ in range(30):
        time.sleep(0.2)
        ps = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True).stdout
        if not any(mark in ps for mark in marks):
            break
    assert not any(mark in ps for mark in marks)
