"""The Landlock backend of the sandbox (`core/sandbox.py`, `core/landlock_exec.py`), the one used
where bubblewrap cannot start. Every test runs the real backend (named explicitly, so the tests
do not depend on which one the machine would pick) and is skipped where the kernel's Landlock is
older than the backend needs or is filtered."""

from __future__ import annotations

import os
import platform
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from readablestem.core import sandbox, seccomp
from readablestem.source import latexml
from source_support import fixture, needs_latexml

pytestmark = pytest.mark.skipif(
    not (
        sandbox.landlock_abi() >= sandbox.LANDLOCK_MIN_ABI
        and seccomp.supported()
        and sys.platform == "linux"
    ),
    reason="needs Landlock ABI 6 or later",
)
PERL = "/usr/bin/perl"


def run_perl(code: str, tmp_path: Path, *, ro=(), args=(), **kwargs):
    """Run Perl on the Landlock backend with a writable output folder as `$ARGV[0]` (and more
    arguments after it)."""
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    log = tmp_path / "log"
    outcome = sandbox._run(
        "landlock",
        [PERL, "-e", code, str(out), *args],
        ro=ro,
        rw=((out, "/out"),),
        env={"HOME": "/tmp"},
        log=log,
        cgroup=False,
        **kwargs,
    )
    return outcome, log.read_text() if log.exists() else ""


def test_it_starts_and_is_chosen_when_bubblewrap_cannot(monkeypatch):
    monkeypatch.setenv(sandbox.BACKEND_ENV, "landlock")
    sandbox.backend.cache_clear()
    try:
        assert sandbox.backend() == "landlock" and sandbox.available()
    finally:
        monkeypatch.undo()
        sandbox.backend.cache_clear()
    monkeypatch.setattr(sandbox, "bwrap_path", lambda: None)  # bubblewrap cannot start
    sandbox.backend.cache_clear()
    try:
        assert sandbox.backend() == "landlock"
        assert sandbox.where(Path("/a/b"), "/inside") == "/a/b"  # no mounts: the host path
    finally:
        monkeypatch.undo()
        sandbox.backend.cache_clear()


def test_no_backend_means_no_run(monkeypatch):
    monkeypatch.setattr(sandbox, "backend", lambda: None)
    with pytest.raises(sandbox.SandboxUnavailable):
        sandbox.run(["/usr/bin/true"])


def test_only_the_job_folders_are_writable(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    (src / "a.txt").write_text("hello")
    code = (
        'my $out = $ARGV[0]; my $in = "' + str(src) + '"; '
        'print "out:", (open(W,">","$out/w") ? "yes" : "no"), "\\n";'
        'print "in_read:", (open(R,"<","$in/a.txt") ? "yes" : "no"), "\\n";'
        'print "in_write:", (open(X,">","$in/new") ? "yes" : "no"), "\\n";'
        'print "in_change:", (open(Y,">>","$in/a.txt") ? "yes" : "no"), "\\n";'
        'print "in_unlink:", (unlink("$in/a.txt") ? "yes" : "no"), "\\n";'
        'print "usr:", (open(Z,">","/usr/probe") ? "yes" : "no"), "\\n";'
        'print "tmp:", (open(T,">","/tmp/rs-probe-x") ? "yes" : "no"), "\\n";'
        "my $up = $out; $up =~ s{/[^/]*$}{}; "
        'print "beside:", (open(B,">","$up/beside") ? "yes" : "no"), "\\n";'
        'print "rename_out:", (rename("$out/w", "$up/moved") ? "yes" : "no"), "\\n";'
        'print "link_in:", (link("$in/a.txt", "$out/l") ? "yes" : "no"), "\\n";'
    )
    outcome, text = run_perl(code, tmp_path, ro=((src, "/work"),))
    got = dict(line.split(":", 1) for line in text.splitlines())
    assert outcome.ok
    assert got["out"] == "yes" and got["in_read"] == "yes"
    for denied in ("in_write", "in_change", "in_unlink", "usr", "tmp", "beside", "rename_out"):
        assert got[denied] == "no", denied
    assert got["link_in"] == "no"  # not a way to copy an input file out
    assert (src / "a.txt").read_text() == "hello" and not (tmp_path / "beside").exists()


def test_a_program_cannot_leave_its_group_to_outlive_the_kill(tmp_path):
    code = (
        "use POSIX; my $p = fork(); if ($p == 0) { my $s = POSIX::setsid(); "
        'print "setsid:", (defined $s && $s > 0 ? "yes" : "no"), "\\n"; exec("/bin/sleep", "881") }'
        " sleep 1; ; wait;"
    )
    out = tmp_path / "out"
    out.mkdir()
    outcome, text = run_perl(code, tmp_path, limits=sandbox.Limits(wall_s=3))
    assert outcome.timed_out and "setsid:yes" not in text
    time.sleep(0.5)
    assert (
        "sleep 881"
        not in subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True).stdout
    )


def test_limits_hold(tmp_path):
    outcome, text = run_perl(
        'my $n = 300_000_000; my $x = eval { "a" x $n };'
        ' print defined($x) ? "allocated" : "refused";',
        tmp_path, limits=sandbox.Limits(memory_bytes=128_000_000),
    )  # fmt: skip
    assert "allocated" not in text and ("refused" in text or "Out of memory" in text)
    start = time.monotonic()
    outcome, _ = run_perl("sleep 60;", tmp_path, limits=sandbox.Limits(wall_s=2))
    assert outcome.timed_out and time.monotonic() - start < 15
    outcome, _ = run_perl(
        'open(W, ">", "$ARGV[0]/big"); while (1) { print W "x" x 100000 }',
        tmp_path, limits=sandbox.Limits(wall_s=30, out_bytes=1_000_000),
    )  # fmt: skip
    assert outcome.over_quota
    outcome, text = run_perl(
        "my $n = 0; for (1..200) { my $p = fork(); last unless defined $p;"
        " if ($p == 0) { sleep 3; exit 0 } $n++ } sleep 1; print $n;",
        tmp_path, limits=sandbox.Limits(wall_s=20, pids=8),
    )  # fmt: skip
    # Tasks of other tests that end meanwhile leave room for more: then the supervisor stops it.
    held = text.isdigit() and int(text) <= 8 + sandbox.LANDLOCK_NPROC_SLACK
    assert held or outcome.over_tasks, (outcome, text)
    outcome, text = run_perl(
        'my $n = 0; for (1..600) { open(my $f, "<", "/usr/bin/perl") or last; push @h, $f; $n++ }'
        " print $n;",
        tmp_path,
    )
    assert text.isdigit() and int(text) <= sandbox.NOFILE
    outcome, text = run_perl(
        'open(F, ">", "$ARGV[0]/f"); print F "x" x 2_000_000; close F; print -s "$ARGV[0]/f";',
        tmp_path, limits=sandbox.Limits(file_bytes=100_000),
    )  # fmt: skip
    assert not outcome.ok or int(text or 0) <= 100_000


# --------------------------------------------------------------------- the review's probes


@pytest.fixture
def victim():
    """A process of the same user with PR_SET_DUMPABLE=0, like the web process."""
    proc = subprocess.Popen(
        [
            sys.executable, "-I", "-c",
            "import ctypes, time; ctypes.CDLL(None).prctl(4, 0, 0, 0, 0);"
            "print('ready', flush=True); time.sleep(120)",
        ],
        stdout=subprocess.PIPE,
        text=True,
    )  # fmt: skip
    assert proc.stdout is not None
    proc.stdout.readline()
    yield proc
    proc.kill()
    proc.wait()


def limits_of(pid: int) -> dict[str, str]:
    rows = Path(f"/proc/{pid}/limits").read_text().splitlines()[1:]
    return {row[:25].strip(): row[25:].split()[0] for row in rows}


# ---------------------------------------- the tree is bounded whatever the user's other tasks do


def _drop_scenario():
    """400 threads of this process exist while the launcher works out its limit, and are gone one
    second later (probe `drop154.py` of the review): the limit then gives room."""
    release = threading.Event()
    waiters = [threading.Thread(target=release.wait, daemon=True) for _ in range(400)]
    for thread in waiters:
        thread.start()
    timer = threading.Timer(1.0, release.set)
    timer.start()
    return release, timer


def test_a_program_that_waits_for_room_to_appear_is_killed_for_having_too_many_tasks(tmp_path):
    release, timer = _drop_scenario()
    code = (
        "$| = 1; sleep 2; my $n = 0;"
        " for (1..2000) { my $p = fork(); last unless defined $p;"
        " if ($p == 0) { sleep 4; exit 0 } $n++ }"
        ' print "made $n\\n"; sleep 3;'
    )
    started = time.monotonic()
    try:
        outcome, text = run_perl(code, tmp_path, limits=sandbox.Limits(wall_s=30, pids=4))
    finally:
        release.set()
        timer.cancel()
    assert outcome.over_tasks and not outcome.ok, (outcome, text)
    # (the supervisor names the step; when the caller's poll gets there first there is none)
    assert outcome.step in ("over_tasks", "") and time.monotonic() - started < 10
    # How many it made before the next check is however much room appeared in that interval (here
    # a few hundred: the review's probe saw 411); the tree is then killed, not left to 2000.
    made = int(text.split("made ")[1].split()[0]) if "made " in text else 0
    assert made < 2000


@needs_latexml
def test_a_latex_file_converts_while_the_site_uses_every_task_the_limit_allows(
    tmp_path, monkeypatch
):
    """The limit counts the web app's own threads. Perl waits five seconds for each process it is
    refused, so a LaTeX file stood still while other people used the site, to its time limit."""
    real = sandbox._landlock_spec

    def full(*args, **kwargs):
        spec = real(*args, **kwargs)
        # over the limit by 30 tasks, of the 60 threads started below
        spec["limits"]["nproc_adjust"] = -kwargs["limits"].task_bound("landlock") - 30
        return spec

    project = tmp_path / "project"
    project.mkdir()
    (project / "main.tex").write_text(fixture("rich.tex"))
    monkeypatch.setenv(sandbox.BACKEND_ENV, "landlock")
    monkeypatch.setattr(sandbox, "_landlock_spec", full)
    monkeypatch.setattr(latexml, "LIMITS", sandbox.Limits(wall_s=20, memory_bytes=512_000_000))
    sandbox.backend.cache_clear()
    release = threading.Event()
    for _ in range(60):
        threading.Thread(target=release.wait, daemon=True).start()
    try:
        outcome = latexml.convert(project, "main.tex", tmp_path / "out")
    finally:
        release.set()
        monkeypatch.undo()
        sandbox.backend.cache_clear()
    assert outcome.ok and "<math" in (tmp_path / "out" / latexml.DOC_PATH).read_text(), outcome


def test_a_kernel_below_the_needed_abi_is_refused_not_bypassed(monkeypatch):
    monkeypatch.setattr(sandbox, "landlock_abi", lambda: sandbox.LANDLOCK_MIN_ABI - 1)
    with pytest.raises(sandbox.SandboxUnavailable):
        sandbox._run("landlock", ["/usr/bin/true"])


def test_the_launcher_refuses_to_run_half_confined(tmp_path):
    spec_abi = ["x"]  # a minimum ABI no kernel has
    out = tmp_path / "out"
    out.mkdir()
    import json

    spec = sandbox._landlock_spec(
        ["/usr/bin/touch", str(out / "ran")], ro=(), rw=((out, "/out"),), tools=(), env=None,
        cwd="/", limits=sandbox.Limits(), scratch=out, program=None,
    )  # fmt: skip
    spec["min_abi"] = 99
    done = subprocess.run(
        [sys.executable, "-I", "-S", str(sandbox.LAUNCHER), json.dumps(spec)],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
    )
    assert done.returncode == 125 and "abi_below_min" in done.stderr and spec_abi
    assert not (out / "ran").exists()


def test_no_proc_not_pid_1_not_the_parent_not_self(tmp_path):
    code = (
        "my @t = ('/proc/1/environ', '/proc/'.getppid().'/environ', '/proc/self/environ',"
        " '/proc/self/maps', '/proc/self/mem', '/proc/self/status');"
        'for my $p (@t) { print "$p:", (open(F,"<",$p) ? "READ" : "no"), "\\n" }'
        ' print "dir:", (opendir(D, "/proc") ? "LISTED" : "no"), "\\n";'
    )
    outcome, text = run_perl(code, tmp_path)
    assert outcome.ok and "READ" not in text and "LISTED" not in text


def test_what_the_program_leaves_behind_is_killed_when_it_exits(tmp_path):
    code = (
        'my $p = fork(); if ($p == 0) { exec("/bin/sleep", "882") }'
        ' print "parent exits\\n"; exit 0;'
    )
    outcome, _text = run_perl(code, tmp_path)
    assert outcome.ok
    time.sleep(0.5)
    ps = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True).stdout
    assert "sleep 882" not in ps


def test_the_whole_group_is_held_to_its_memory_cap(tmp_path):
    # Many tasks allowed: the limit counts the tests beside this one, and without its forks the
    # program needs no memory.
    code = (
        "for (1..3) { my $p = fork(); next unless defined $p;"
        ' if ($p == 0) { my $x = "a" x 100_000_000; sleep 20; exit 0 } } sleep 20;'
    )
    start = time.monotonic()
    outcome, _ = run_perl(
        code, tmp_path,
        limits=sandbox.Limits(wall_s=30, memory_bytes=300_000_000, pids=400,
                              group_memory_bytes=150_000_000),
    )  # fmt: skip
    assert outcome.over_memory and not outcome.ok and time.monotonic() - start < 15


def test_an_inherited_file_descriptor_is_not_passed_on(tmp_path):
    read_end, write_end = os.pipe()
    os.set_inheritable(read_end, True)
    try:
        code = f'print((open(F, "<&=", {read_end}) ? "INHERITED" : "closed"));'
        outcome, text = run_perl(code, tmp_path)
    finally:
        os.close(read_end)
        os.close(write_end)
    assert outcome.ok and text == "closed"


def test_the_parent_is_not_dumpable_so_a_same_user_child_cannot_read_its_environ():
    probe = (
        "import os, subprocess, sys\n"
        "from readablestem.core import sandbox\n"
        "assert sandbox.make_undumpable()\n"
        "me = os.getpid()\n"
        "r = subprocess.run([sys.executable, '-I', '-c',"
        " f\"print(open('/proc/{me}/environ','rb').read()[:3] and 'READ')\"],"
        " capture_output=True, text=True)\n"
        "print('READ' if 'READ' in r.stdout else 'blocked')\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        env={**os.environ, "SECRET_PROBE": "x"},
    )
    assert done.stdout.strip() == "blocked", done.stderr


def test_another_process_of_the_user_cannot_be_controlled_without_a_signal(tmp_path, victim):
    """prlimit64, the scheduler calls, priorities, ioprio and pidfds on a pid that is not the
    caller's: every one answers EPERM and the victim is left as it was."""
    before = limits_of(victim.pid)
    n = seccomp.number
    code = (
        'my $v = $ARGV[1] + 0; my %r; my $lim = pack("QQ", 1, 1); my $p = pack("i", 0);'
        ' my $nf = pack("QQ", 3, 3); my $aff = pack("Q", 1); my $attr = pack("L8", 56, 5);'
        f" $r{{prlimit_cpu}} = syscall({n('prlimit64')}, $v, 0, $lim, 0);"
        f" $r{{prlimit_nofile}} = syscall({n('prlimit64')}, $v, 7, $nf, 0);"
        f" $r{{setscheduler}} = syscall({n('sched_setscheduler')}, $v, 5, $p);"
        f" $r{{setparam}} = syscall({n('sched_setparam')}, $v, $p);"
        f" $r{{setaffinity}} = syscall({n('sched_setaffinity')}, $v, 8, $aff);"
        f" $r{{setattr}} = syscall({n('sched_setattr')}, $v, $attr, 0);"
        f" $r{{setpriority}} = syscall({n('setpriority')}, 0, $v, 19);"
        f" $r{{setpriority_user}} = syscall({n('setpriority')}, 2, 0, 19);"
        f" $r{{ioprio}} = syscall({n('ioprio_set')}, 1, $v, (3 << 13) | 7);"
        f" $r{{pidfd}} = syscall({n('pidfd_open')}, $v, 0);"
        f" $r{{pidfd_parent}} = syscall({n('pidfd_open')}, getppid(), 0);"
        ' print join(",", map { "$_=" . ($r{$_} < 0 ? ($!+0) : "OK") } sort keys %r);'
    )
    outcome, text = run_perl(code, tmp_path, args=(str(victim.pid),))
    assert outcome.ok, text
    results = dict(item.split("=") for item in text.split(","))
    assert all(value == "1" for value in results.values()), results  # EPERM
    assert limits_of(victim.pid) == before
    assert victim.poll() is None


def test_signals_stay_inside_the_sandbox_and_the_supervisor_is_out_of_reach(tmp_path, victim):
    code = (
        "my $v = $ARGV[1] + 0; $! = 0; my $a = kill(0, $v); my $ea = $!+0;"
        ' $! = 0; my $b = kill("STOP", getppid()); my $eb = $!+0;'
        ' $! = 0; my $c = kill("KILL", $v); my $ec = $!+0;'
        ' print "$a:$ea,$b:$eb,$c:$ec";'
    )
    outcome, text = run_perl(code, tmp_path, args=(str(victim.pid),))
    assert outcome.ok, text  # the supervisor was not stopped: the run ended
    assert text == "0:1,0:1,0:1" or text.count(":1") == 3, text  # EPERM each
    assert victim.poll() is None


def test_no_anonymous_files_shared_memory_or_queues(tmp_path):
    n = seccomp.number
    code = (
        'my %r; my @k = (["memfd", ' + f'{n("memfd_create")}, "x", 0],'
        f' ["shmget", {n("shmget")}, 0, 256000000, 01000 | 0600],'
        f' ["msgget", {n("msgget")}, 0, 01000 | 0600],'
        f' ["semget", {n("semget")}, 0, 1, 01000 | 0600],'
        f' ["mq_open", {n("mq_open")}, "/rsprobe", 0102, 0600, 0]);'
        " for my $c (@k) { my ($name, $nr, @a) = @$c; $! = 0;"
        ' my $x = syscall($nr, @a); $r{$name} = $x < 0 ? ($!+0) : "OK"; }'
        ' print join(",", map { "$_=$r{$_}" } sort keys %r);'
    )
    outcome, text = run_perl(code, tmp_path)
    segments = subprocess.run(["ipcs", "-m"], capture_output=True, text=True).stdout
    assert outcome.ok, text
    assert all(item.endswith("=1") for item in text.split(",")), text
    assert "256000000" not in segments  # no segment of the size the program asked for


def test_a_program_cannot_run_a_file_it_wrote_or_an_open_file(tmp_path):
    n = seccomp.number
    code = (
        f'open(my $f, "<", "/usr/bin/true") or die; my $fd = fileno($f);'
        f' my $e = ""; $! = 0; my $r = syscall({n("execveat")}, $fd, $e, 0, 0, 0x1000);'
        ' print(($r < 0 ? ($!+0) : "OK"));'
    )
    outcome, text = run_perl(code, tmp_path)
    assert outcome.ok and text == "1", text  # EPERM, not an exec of the open file


def test_files_deleted_but_held_open_still_count_against_the_budget(tmp_path):
    code = (
        'my $out = $ARGV[0]; my @held; for my $i (1..30) { open(my $f, "+>", "$out/f$i") or last;'
        ' print $f "x" x 20_000_000; $f->flush; unlink("$out/f$i"); push @held, $f; }'
        " sleep 30;"
    )
    start = time.monotonic()
    outcome, _ = run_perl(
        code, tmp_path,
        limits=sandbox.Limits(wall_s=30, out_bytes=100_000_000, file_bytes=50_000_000),
    )  # fmt: skip
    assert outcome.over_quota and not outcome.ok
    assert time.monotonic() - start < 15


def test_the_number_of_entries_in_the_writable_folders_is_capped(tmp_path):
    code = (
        'my $out = $ARGV[0]; for my $i (1..100000) { open(my $f, ">", "$out/e$i") or last }'
        " sleep 30;"
    )
    start = time.monotonic()
    outcome, _ = run_perl(
        code, tmp_path, limits=sandbox.Limits(wall_s=30, max_entries=500)
    )  # fmt: skip
    assert outcome.over_quota and time.monotonic() - start < 15
    assert len(list((tmp_path / "out").iterdir())) < 20_000


@pytest.mark.parametrize("where", ["inside the output folder", "outside every grant"])
def test_file_metadata_cannot_be_changed(tmp_path, where):
    target = (tmp_path / "out" / "t.txt") if where.startswith("inside") else tmp_path / "keep.txt"
    (tmp_path / "out").mkdir(exist_ok=True)
    target.write_text("data")
    target.chmod(0o640)
    before = target.stat()
    n = seccomp.number
    path = str(target)
    code = (
        f'my $p = "{path}"; my %r;'
        ' $! = 0; $r{chmod} = chmod(0, $p) ? "OK" : ($!+0);'
        ' $! = 0; $r{utime} = utime(1, 1, $p) ? "OK" : ($!+0);'
        ' $! = 0; $r{chown} = chown(-1, 12345, $p) ? "OK" : ($!+0);'
        f' my ($xn, $xv) = ("user.x", "v"); $! = 0;'
        f' $r{{setxattr}} = syscall({n("setxattr")}, $p, $xn, $xv, 1, 0) < 0 ? ($!+0) : "OK";'
        ' open(my $h, "<", $p); $! = 0; $r{fchmod} = chmod(0, $h) ? "OK" : ($!+0);'
        ' print join(",", map { "$_=$r{$_}" } sort keys %r);'
    )
    outcome, text = run_perl(code, tmp_path)
    after = target.stat()
    assert outcome.ok, text
    for item in text.split(","):
        name, value = item.split("=")
        # EPERM; EACCES where Landlock answers; EBADF for fchmod when the file could not be opened
        assert value in {"1", "13"} or (name == "fchmod" and value == "9"), (name, value)
    assert (after.st_mode, after.st_mtime, after.st_uid, after.st_gid) == (
        before.st_mode, before.st_mtime, before.st_uid, before.st_gid,
    )  # fmt: skip


def test_the_budget_counts_blocks_as_well_as_size(tmp_path):
    import ctypes

    path = tmp_path / "reserved"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT, 0o600)
    libc = ctypes.CDLL(None, use_errno=True)
    try:
        if libc.fallocate(fd, 1, 0, ctypes.c_longlong(50 << 20)) != 0:  # KEEP_SIZE
            pytest.skip("this filesystem cannot reserve space")
    finally:
        os.close(fd)
    assert path.stat().st_size == 0 and path.stat().st_blocks * 512 >= 50 << 20
    assert sandbox._tree_usage((tmp_path,), 100)[0] >= 50 << 20


def test_a_shared_mapping_of_a_deleted_file_still_counts_against_the_budget(tmp_path):
    code = (
        'my $out = $ARGV[0]; my $chunk = "B" x (1 << 20); my @maps;'
        ' for my $i (1..30) { my $f = "$out/g$i"; open(my $h, "+>", $f) or last; binmode $h;'
        " for (1..45) { print $h $chunk } $h->flush;"
        f" my $a = syscall({9 if platform.machine() == 'x86_64' else 222},"
        " 0, 45 << 20, 1, 1, fileno($h), 0);"
        " last if $a == -1; push @maps, $a; close $h; CORE::unlink($f); }"
        " sleep 30;"
    )
    start = time.monotonic()
    outcome, _ = run_perl(
        code, tmp_path,
        limits=sandbox.Limits(wall_s=30, out_bytes=100_000_000, file_bytes=50_000_000),
    )  # fmt: skip
    assert outcome.over_quota and time.monotonic() - start < 15
