"""A bubblewrap sandbox for a program that reads a document someone else wrote.

LaTeXML (`source/`) is the first user: a `.tex` file is a program, and the one that runs it is
a Perl interpreter in the same container as the web app. What stops it reading the API key or
another person's file is not a setting of the program but the mount namespace this module
builds:

- the program sees a minimal root (the system's `/usr` and libraries read-only, nothing of the
  application, no `/home`, `/proc/1` hidden), one read-only input folder and one writable output
  folder, and tmpfs for `/tmp` and the home directory;
- no network (a fresh network namespace), a fresh pid namespace that dies with the caller, a
  new session, and an empty environment (only what the caller names);
- `prlimit` caps address space, CPU time and the size of any one file in front of the command,
  and the caller kills the whole group at a time limit (`own_time`) or when the output folder
  grows past a byte budget.

Where bubblewrap cannot start (a platform without unprivileged user namespaces) a second backend
takes over automatically: Landlock plus a stricter seccomp filter, applied by a launcher
(`core/landlock_exec.py`) in a process of its own just before the program is exec'd. It has no
mount namespace, so the program sees the host's real paths: callers name a path with `where()`,
which is the path inside for bubblewrap and the host path for Landlock. When neither backend can
run the call is refused with `SandboxUnavailable`: there is no unsandboxed fallback
(docs/security.md, "Running uploaded TeX").
`readablestem ops sandbox-probe` (ops/sandbox_probe.py) checks all of this on the deployed
image, because a platform may forbid user namespaces.

Nothing here reads or logs what the program printed: its output goes to a file the caller names.
"""

from __future__ import annotations

import contextlib
import errno
import functools
import os
import re
import select
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import IO

POLL_SECONDS = 0.1
# How long the Landlock supervisor has to kill and reap the program's tree after SIGTERM.
TERM_GRACE_SECONDS = 3.0
# However little of the processor a program gets, it is stopped after this many times its limit.
WAITING_FACTOR = 4
# How often `run_confined` lets its caller look around while the child works (`waiting`).
WAITING_POLL_SECONDS = 0.5
# The most a child of `run_confined` may write, for a caller that names no limit of its own: more
# than the largest honest answer, the part somebody chose of a 100 MB PDF.
MAX_CONFINED_OUTPUT = 256 * 1024 * 1024
# The same for an answer that is read as JSON, which takes up to 50 times its size once read when
# it is hostile. The longest honest one is the text of a page or the sizes of a long file's pages.
MAX_JSON_OUTPUT = 4 * 1024 * 1024
# Processes (threads count) the program and what it starts may add to what this user already has,
# and open files. RLIMIT_NPROC counts every task of the user, the web app's threads included, so
# the limit is "now plus this much", worked out when the sandbox starts (`_nproc_limit`).
NPROC_EXTRA = 64
NOFILE = 256
# Landlock backend: RLIMIT_NPROC counts every task of the user, the web app's threads included,
# which come and go while a conversion runs; this many more than asked for keep a thread started
# meanwhile from making the program's own tasks (pandoc's threads) fail. It adds to the tasks of
# the bound (`Limits.task_bound`), so it is small.
LANDLOCK_NPROC_SLACK = 2
TMPFS_BYTES = 128_000_000

# Read-only system trees; each is skipped when absent. No /home, /root, /var, /mnt or /srv.
_SYSTEM_TREES = ("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64")
# The few files and folders of /etc and /var/lib that Perl, TeX and ImageMagick read.
_SYSTEM_FILES = (
    "/etc/ld.so.cache", "/etc/ld.so.conf", "/etc/ld.so.conf.d", "/etc/alternatives",
    "/etc/perl", "/etc/texmf", "/etc/xml", "/etc/fonts", "/etc/ImageMagick-6",
    "/etc/ImageMagick-7", "/var/lib/texmf",
)  # fmt: skip


def _own_tasks() -> int:
    """Tasks (processes and threads) this user owns now: what RLIMIT_NPROC compares with."""
    uid = os.getuid()
    total = 0
    with contextlib.suppress(OSError):
        for entry in os.scandir("/proc"):
            if entry.name.isdigit():
                with contextlib.suppress(OSError):
                    if entry.stat().st_uid == uid:
                        total += len(os.listdir(f"/proc/{entry.name}/task"))
    return total


@functools.cache
def _nproc_counted_inside() -> bool:
    """Whether RLIMIT_NPROC counts a new user namespace's tasks from zero (kernels from 5.14: the
    count is per namespace), found by trying: a limit of 8 inside the sandbox lets some forks
    through and then stops. When it does, the limit can be small and absolute; when it counts the
    user's tasks outside as well (older kernels), forks would fail at once, so the limit has to
    be "tasks now plus some"."""
    bwrap, prlimit = bwrap_path(), prlimit_path()
    if bwrap is None or prlimit is None:
        return False
    program = (
        "my $n = 0; for (1..40) { my $p = fork(); last unless defined $p; "
        "if ($p == 0) { sleep 3; exit 0 } $n++; } print $n;"
    )
    argv = [
        bwrap, "--die-with-parent", "--unshare-all", *_system_mounts(), "--proc", "/proc",
        "--dev", "/dev", "--", prlimit, "--nproc=8", "--", "/usr/bin/perl", "-e", program,
    ]  # fmt: skip
    try:
        run = subprocess.run(
            argv, capture_output=True, timeout=20, stdin=subprocess.DEVNULL,
            env={"PATH": "/usr/bin:/bin"},
        )  # fmt: skip
        return 0 < int(run.stdout.strip() or 0) <= 8
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return False


# The one machine-wide lock a child confined by `confined` takes (`exclusive`): one source
# conversion at a time (`source.convert.GATE_NAME`).
SOURCE_LOCK = "source-conversion"
# Where the machine's locks are, for a confined child whose temporary folder is its own.
LOCK_DIR_ENV = "RS_LOCK_DIR"


def _lock_path(name: str, folder: str | None = None) -> Path:
    return Path(folder or os.environ.get(LOCK_DIR_ENV) or tempfile.gettempdir()) / (
        f"readablestem-{name}.lock"
    )


@contextlib.contextmanager
def exclusive(name: str, timeout_s: float):
    """One holder at a time across every process of this machine (an `flock` on a file in the
    temporary folder, or the folder `LOCK_DIR_ENV` names in a confined child): waits up to
    `timeout_s`, then raises `TimeoutError`. Used so that one source conversion runs at a time,
    which makes `tasks x address space` the bound for the whole server and not for each
    conversion."""
    import fcntl

    handle = _lock_path(name).open("a")
    deadline = time.monotonic() + timeout_s
    try:
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise TimeoutError(name) from None
                time.sleep(0.1)
        yield
    finally:
        handle.close()


def nproc_limit(extra: int) -> int:
    """The `--nproc` for a sandbox: `extra` when the count starts from zero inside, else this
    user's tasks now plus `extra`."""
    return extra if _nproc_counted_inside() else _own_tasks() + extra


class SandboxUnavailable(RuntimeError):
    """The sandbox cannot be built here (no bubblewrap, no user namespaces, no prlimit)."""


@dataclass(frozen=True)
class Limits:
    # The program's own time (`own_time`): the wall clock, less the time it waited for a processor
    # that other work had. It is stopped at `WAITING_FACTOR` times this by the wall clock alone.
    wall_s: int = 120
    cpu_s: int = 120
    memory_bytes: int = 1_500_000_000
    file_bytes: int = 50_000_000
    out_bytes: int = 200_000_000  # all the program may leave in its writable folders and its log
    pids: int = NPROC_EXTRA  # tasks the program may have at once (a cgroup limit when there is one)
    # Resident memory of the whole group together, checked every poll (0: not checked). Where a
    # cgroup cannot be made it is what bounds the sum over tasks that the per-process address
    # space limit does not.
    group_memory_bytes: int = 0
    # Entries (files and folders) the program may have made in its writable folders; over it the
    # group is killed (a million empty files fill the inodes, not the bytes).
    max_entries: int = 5000
    # Tasks the program may have on the Landlock backend, whose first task is the program
    # itself (there is no init and no `prlimit` in front of it): None means `pids`.
    landlock_pids: int | None = None

    def task_bound(self, backend_name: str | None) -> int:
        """The most tasks the program and what it starts can be, on a backend."""
        if backend_name == "landlock":
            return (self.landlock_pids or self.pids) + LANDLOCK_NPROC_SLACK
        return self.pids


@dataclass
class Outcome:
    returncode: int
    timed_out: bool = False
    over_quota: bool = False
    over_memory: bool = False
    # The program's tree grew past `Limits.task_bound` (the other tasks of the user that made room
    # for the RLIMIT_NPROC limit left): killed by the supervisor or by the poll.
    over_tasks: bool = False
    # The program could not fork or start because the machine had no room for more tasks
    # (the user's task count was at the limit): not the document's fault, try again.
    busy: bool = False
    # Landlock backend: the setup step that failed (a fixed code, `landlock_exec.fail`) and the
    # errno's name, read from the launcher's own report, never from the program.
    step: str = ""
    step_errno: str = ""
    used_s: float = 0.0  # what it used of `Limits.wall_s`

    @property
    def ok(self) -> bool:
        return (
            self.returncode == 0
            and not self.timed_out
            and not self.over_quota
            and not self.over_memory
            and not self.over_tasks
        )


def bwrap_path() -> str | None:
    return shutil.which("bwrap")


def prlimit_path() -> str | None:
    return shutil.which("prlimit")


BACKEND_ENV = "READABLESTEM_SANDBOX_BACKEND"  # "bwrap" or "landlock": try only that one
# Path rights plus REFER (2) and TRUNCATE (3), TCP rules (4), IOCTL_DEV (5), and the scopes that
# keep a signal or an abstract unix socket inside the sandbox (6).
LANDLOCK_MIN_ABI = 6
LAUNCHER = Path(__file__).with_name("landlock_exec.py")
# The interpreter the Landlock launcher runs in: this process's own, as it started.
_INTERPRETER = sys.executable


# Why a backend was refused at the last `backend()` (and so, for the probe, why the sandbox does
# not start): name -> (step code, errno name, exit status). Fixed codes only.
_FAILURES: dict[str, tuple[str, str, int]] = {}
_STEP = re.compile(r"([a-z_]+(?::[a-z_]+)?)(?: (E[A-Z0-9]+))?")


def _read_step(folder: Path | None) -> tuple[str, str]:
    """The step the Landlock launcher reported (`landlock_exec.fail`) and the errno's name; only
    text of the fixed shape counts, and the file is in a folder the program cannot write."""
    if folder is None:
        return "", ""
    try:
        text = (folder / "step").read_text(errors="replace").strip()
    except OSError:
        return "", ""
    match = _STEP.fullmatch(text)
    return (match.group(1), match.group(2) or "") if match else ("", "")


def backend_failure(name: str) -> tuple[str, str, int] | None:
    """Why `name` was refused by the last `backend()`: (step code, errno name, exit status), or None
    when it was not tried or worked. Codes: `abi_below_min`, `landlock_create_ruleset`,
    `landlock_add_rule:<exec|read|write|files_rw|files_read>`, `no_new_privs`,
    `landlock_restrict_self`, `seccomp_install`, `prlimit_<resource>`, `chdir`, `fork`, `exec`,
    `caller_gone`, `supervisor_gone`, `count_tasks`, `launcher_exception`, `no_report` (the
    launcher ended without naming a step), `unavailable`."""
    return _FAILURES.get(name)


@functools.cache
def backend() -> str | None:
    """The sandbox this machine can start: "bwrap", else "landlock", else None. Found by running
    `true` inside each; cached for the life of the process. `READABLESTEM_SANDBOX_BACKEND` limits
    the choice to one (for tests and for the probe)."""
    forced = os.environ.get(BACKEND_ENV)
    _FAILURES.clear()
    for name in (forced,) if forced in ("bwrap", "landlock") else ("bwrap", "landlock"):
        try:
            outcome = _run(name, ["/usr/bin/true"], limits=Limits(wall_s=20))
        except SandboxUnavailable:
            _FAILURES[name] = ("abi_below_min" if name == "landlock" else "unavailable", "", 0)
            continue
        except OSError:
            _FAILURES[name] = ("unavailable", "", 0)
            continue
        if outcome.ok:
            return name
        _FAILURES[name] = (outcome.step or "no_report", outcome.step_errno, outcome.returncode)
    return None


def available() -> bool:
    """Whether a sandbox can be started here at all."""
    return backend() is not None


def make_undumpable() -> bool:
    """`PR_SET_DUMPABLE=0` for this process: another process of the same user (a sandboxed
    program on the Landlock backend, which shares the user and the pid namespace) can no longer
    read this process's `/proc/<pid>/environ`, `mem` or `maps`, which hold the keys. Called at
    start by the web process and the conversion child (their parents of the sandbox). It is
    not inherited by a program that is exec'd. False when the call failed."""
    import ctypes

    try:
        return ctypes.CDLL(None, use_errno=True).prctl(4, 0, 0, 0, 0) == 0  # PR_SET_DUMPABLE
    except OSError:
        return False


def where(host: Path, inside: str) -> str:
    """The path the sandboxed program uses for `host`: `inside` under bubblewrap (which mounts
    it there), the host path itself under Landlock (which has no mounts)."""
    return inside if backend() == "bwrap" else str(host)


def landlock_abi() -> int:
    """The Landlock ABI of this kernel (0: none, or the call is filtered), and 0 when seccomp is
    not known on this machine (the backend needs its filter)."""
    import ctypes

    from readablestem.core import seccomp

    if not seccomp.supported():
        return 0
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        value = libc.syscall(444, None, 0, 1)  # landlock_create_ruleset(NULL, 0, VERSION)
    except OSError:
        return 0
    return int(value) if value > 0 else 0


def system_paths() -> tuple[list[str], list[str]]:
    """(trees to read and execute, files and folders to read) of the system that exist here: the
    same list the bubblewrap root is built from."""
    trees = [n for n in _SYSTEM_TREES if Path(n).exists()]
    reads = [n for n in _SYSTEM_FILES if Path(n).exists()]
    return trees, reads


def _system_mounts() -> list[str]:
    args: list[str] = []
    for name in _SYSTEM_TREES:
        path = Path(name)
        if path.is_symlink():
            args += ["--symlink", os.readlink(path), name]
        elif path.exists():
            args += ["--ro-bind", name, name]
    for name in _SYSTEM_FILES:
        if Path(name).exists():
            args += ["--ro-bind", name, name]
    return args


def build_argv(
    command: list[str],
    *,
    ro: tuple[tuple[Path, str], ...] = (),
    rw: tuple[tuple[Path, str], ...] = (),
    env: dict[str, str] | None = None,
    cwd: str = "/",
    limits: Limits | None = None,
    seccomp_fd: int | None = None,
) -> list[str]:
    """The `bwrap` command line for `command` (a list, never a shell string). `ro` and `rw` are
    (host path, path inside) pairs; every path is absolute and `inside` never overlaps
    `/proc`, `/dev` or `/tmp`."""
    limits = limits or Limits()
    bwrap, prlimit = bwrap_path(), prlimit_path()
    if bwrap is None:
        raise SandboxUnavailable("bubblewrap (bwrap) is not installed")
    if prlimit is None:
        raise SandboxUnavailable("prlimit (util-linux) is not installed")
    args = [bwrap]
    if seccomp_fd is not None:
        args += ["--seccomp", str(seccomp_fd)]
    args += [
        "--die-with-parent", "--new-session", "--unshare-all", "--clearenv",
        *_system_mounts(), "--proc", "/proc", "--dev", "/dev",
        "--size", str(TMPFS_BYTES), "--tmpfs", "/tmp",
    ]  # fmt: skip
    for host, inside in ro:
        args += ["--ro-bind", str(host), inside]
    for host, inside in rw:
        args += ["--bind", str(host), inside]
    # bubblewrap is pid 1 of the sandbox: hide what it was started with.
    for hidden in ("/proc/1/environ", "/proc/1/cmdline"):
        args += ["--ro-bind", "/dev/null", hidden]
    for key, value in {"PATH": "/usr/local/bin:/usr/bin:/bin", **(env or {})}.items():
        args += ["--setenv", key, value]
    args += [
        "--chdir", cwd, "--",
        prlimit, f"--as={limits.memory_bytes}", f"--cpu={limits.cpu_s}",
        f"--fsize={limits.file_bytes}", "--core=0", f"--nofile={NOFILE}",
        f"--nproc={nproc_limit(limits.pids)}", "--", *command,
    ]  # fmt: skip
    return args


def process_tree(root: int) -> tuple[set[int], int]:
    """(pids of `root` and every descendant of it, their resident memory in bytes), from /proc:
    the tree by parent, which holds whatever the program does to its own group or session."""
    page = os.sysconf("SC_PAGE_SIZE")
    parents: dict[int, int] = {}
    pages: dict[int, int] = {}
    with contextlib.suppress(OSError):
        for entry in os.scandir("/proc"):
            if not entry.name.isdigit():
                continue
            try:
                with open(f"/proc/{entry.name}/stat") as handle:
                    text = handle.read()
                fields = text[text.rindex(")") + 2 :].split()
                parents[int(entry.name)] = int(fields[1])
                pages[int(entry.name)] = int(fields[21])  # rss, in pages
            except (OSError, ValueError, IndexError):
                continue
    tree = {root}
    grew = True
    while grew:
        grew = False
        for pid, parent in parents.items():
            if parent in tree and pid not in tree:
                tree.add(pid)
                grew = True
    return tree, sum(pages.get(pid, 0) for pid in tree) * page


def _processor(pids: set[int]) -> tuple[float, bool]:
    """(processor seconds these processes and the children they waited for have had, whether one
    of them is running or ready to run), from /proc."""
    ticks, ready = 0, False
    for pid in pids:
        with contextlib.suppress(OSError, ValueError, IndexError):
            text = Path(f"/proc/{pid}/stat").read_text()
            fields = text[text.rindex(")") + 2 :].split()
            ticks += sum(int(field) for field in fields[11:15])
            ready = ready or fields[0] == "R"
    return ticks / os.sysconf("SC_CLK_TCK"), ready


def own_time(elapsed_s: float, processor_s: float, not_ready_s: float) -> float:
    """How much of `elapsed_s` counts against a program: its processor time and the time it was
    not asking for a processor. What is left out is the wait for one. A document converts beside
    others, and on a small machine a neighbour that keeps the processor busy must not make a file
    fail that converts alone."""
    return min(elapsed_s, processor_s + not_ready_s)


def _tree_tasks(pids: set[int]) -> int:
    """Tasks (threads count) of these processes, from /proc."""
    total = 0
    for pid in pids:
        with contextlib.suppress(OSError):
            total += len(os.listdir(f"/proc/{pid}/task"))
    return total


def deleted_open_bytes(pids: set[int]) -> int:
    """Bytes held by regular files that these processes still have open but that are no longer
    in any folder (unlinked): the folder counters cannot see them."""
    total = 0
    for pid in pids:
        try:
            names = os.listdir(f"/proc/{pid}/fd")
        except OSError:
            continue
        for name in names:
            try:
                info = os.stat(f"/proc/{pid}/fd/{name}")
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode) and info.st_nlink == 0:
                total += info.st_blocks * 512
    return total


def deleted_mapped_bytes(pids: set[int]) -> int:
    """Bytes of files that these processes have mapped but that are no longer in any folder: a
    mapping keeps a deleted file's blocks after its descriptor is closed. Each file once, by its
    size on disk (read through `map_files`) or else by the length of the mapping."""
    seen: dict[tuple[str, str], int] = {}
    for pid in pids:
        try:
            with open(f"/proc/{pid}/maps") as handle:
                lines = handle.read().splitlines()
        except OSError:
            continue
        for line in lines:
            if not line.endswith("(deleted)"):
                continue
            parts = line.split(None, 5)
            if len(parts) < 6 or parts[4] == "0" or not parts[5].startswith("/"):
                continue
            start, end = (int(x, 16) for x in parts[0].split("-"))
            size = end - start
            with contextlib.suppress(OSError):
                info = os.stat(f"/proc/{pid}/map_files/{parts[0]}")
                size = max(info.st_size, info.st_blocks * 512)
            key = (parts[3], parts[4])
            seen[key] = max(seen.get(key, 0), size)
    return sum(seen.values())


def _tree_usage(roots: tuple[Path, ...], cap: int) -> tuple[int, int]:
    """(bytes, entries) under `roots`; stops counting once entries pass `cap`."""
    total = entries = 0
    for root in roots:
        for folder, dirs, files in os.walk(root):
            entries += len(dirs) + len(files)
            if entries > cap:
                return total, entries
            for name in files:
                with contextlib.suppress(OSError):
                    info = os.lstat(os.path.join(folder, name))
                    # Blocks as well as size: space can be reserved without a size.
                    total += max(info.st_size, info.st_blocks * 512)
    return total, entries


_CGROUP_TAG = "readablestem-sandbox"
# Writes the shell's own pid into the cgroup, then becomes the program (a failed write only means
# the limits are the per-process ones; the sandbox still runs).
JOIN_SCRIPT = '{ echo $$ > "$0"; } 2>/dev/null; exec "$@"'


def cgroup_parent() -> Path | None:
    """This process's own cgroup directory (cgroup v2), or None."""
    try:
        line = next(
            ln for ln in Path("/proc/self/cgroup").read_text().splitlines() if ln.startswith("0::")
        )
    except (OSError, StopIteration):
        return None
    path = Path("/sys/fs/cgroup") / line[3:].lstrip("/")
    return path if path.is_dir() else None


class Cgroup:
    """A child cgroup with a memory and a pids limit for one sandbox run, when the container lets
    this process make one (cgroup v2, delegated). `make` returns None when it cannot: the limits
    are then per process (`prlimit`) and the probe says `sandbox_cgroup=unavailable`."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @classmethod
    def make(cls, limits: Limits, parent: Path | None = None) -> Cgroup | None:
        parent = parent if parent is not None else cgroup_parent()
        if parent is None:
            return None
        path = parent / f"{_CGROUP_TAG}-{os.getpid()}-{time.monotonic_ns()}"
        try:
            path.mkdir()
            (path / "memory.max").write_text(str(limits.memory_bytes))
            with contextlib.suppress(OSError):
                (path / "memory.swap.max").write_text("0")
            (path / "pids.max").write_text(str(limits.pids))
        except OSError:
            with contextlib.suppress(OSError):
                path.rmdir()
            return None
        return cls(path)

    def add(self, pid: int) -> bool:
        try:
            (self.path / "cgroup.procs").write_text(str(pid))
        except OSError:
            return False
        return True

    def remove(self) -> None:
        with contextlib.suppress(OSError):
            (self.path / "cgroup.kill").write_text("1")
        for _ in range(20):
            try:
                self.path.rmdir()
                return
            except OSError as exc:
                if exc.errno != errno.EBUSY:
                    return
                time.sleep(0.05)


def run(
    command: list[str],
    *,
    ro: tuple[tuple[Path, str], ...] = (),
    rw: tuple[tuple[Path, str], ...] = (),
    tools: tuple[tuple[Path, str], ...] = (),
    env: dict[str, str] | None = None,
    cwd: str = "/",
    limits: Limits | None = None,
    log: Path | None = None,
    seccomp: bool = True,
    cgroup: bool = True,
    cgroup_parent: Path | None = None,
) -> Outcome:
    """Run `command` in the sandbox this machine has (`backend()`) and wait. The caller's own
    environment is not passed on, not even to the launcher. A wall-clock timeout, or more than
    `limits.out_bytes` in the `rw` host folders plus `log`, kills the whole group. `ro`: read-only
    inputs; `tools`: read-only and executable (programs the command runs); `rw`: writable
    folders. All are (host path, path inside) pairs: the second is where bubblewrap mounts it,
    and Landlock ignores it (`where()`). The same goes for `cwd` and for the paths in `command`
    and `env`; an environment value of exactly "/tmp" is a private scratch folder on the Landlock
    backend. `log` receives the program's stdout and stderr (never read here); without it they
    are discarded. `seccomp`: the filter of `core.seccomp`. `cgroup`: a memory and pids limit for
    the whole group when the container allows one."""
    name = backend()
    if name is None:
        raise SandboxUnavailable("no sandbox can start here (bubblewrap and Landlock both failed)")
    return _run(
        name, command, ro=ro, rw=rw, tools=tools, env=env, cwd=cwd, limits=limits, log=log,
        seccomp=seccomp, cgroup=cgroup, cgroup_parent=cgroup_parent,
    )  # fmt: skip


# What a confined child may read beyond the system trees: `/proc` (Landlock still refuses the
# `environ`, `mem` and `maps` of every process outside the child's own domain: the web process,
# the launcher, pid 1), the processor and cgroup facts ONNX Runtime and LibreOffice read, the
# font cache, and LibreOffice's own settings (Debian links its `main.xcd` there).
_CONFINED_READS = (
    "/proc", "/sys/devices/system/cpu", "/sys/fs/cgroup", "/var/cache/fontconfig",
    "/etc/libreoffice",
)  # fmt: skip
_CONFINED_DEVICES = ("/dev/zero", "/dev/urandom", "/dev/random")


def _python_trees() -> list[str]:
    """The folders the interpreter and the installed packages are in: the environment, the base
    interpreter it links to, and the folder holding this package (site-packages, or `src/` in a
    checkout)."""
    import sysconfig

    installed = sysconfig.get_paths()
    paths = {
        sys.prefix, sys.exec_prefix, sys.base_prefix, sys.base_exec_prefix,
        *(installed.get(key, "") for key in ("stdlib", "platstdlib", "purelib", "platlib")),
        str(Path(__file__).resolve().parents[2]),
    }  # fmt: skip
    return sorted(path for path in paths if path and Path(path).is_dir())


def confinement_available() -> bool:
    """Whether `confined` confines here: Landlock in the kernel and a seccomp filter for this
    machine. The probe's `pid1_environ_readable` says what a confined child can read."""
    from readablestem.core import seccomp as filters

    return filters.supported() and landlock_abi() >= 1


@contextlib.contextmanager
def confined(
    command: list[str],
    env: dict[str, str],
    *,
    read: tuple[Path, ...] = (),
    keep_fds: tuple[int, ...] = (),
    source: bool = False,
    sockets: tuple[str, ...] = (),
    programs: tuple[Path, ...] = (),
):
    """`(argv, env)` to start `command` (with `env`, its whole environment) as a child that parses
    uploaded bytes: through the Landlock launcher (`core/landlock_exec.py`), so a code-execution
    bug in MuPDF or LibreOffice cannot read the keys or reach the network.

    The child reads and executes the system trees and the interpreter's folders (`_python_trees`),
    reads `read` and `_CONFINED_READS`, reads and executes `command[0]` and `programs` (files or
    folders: a configured LibreOffice), and writes only a private folder made for this run (its
    `TMPDIR` and working folder, removed when the block ends). It cannot read another process's
    environment or memory (Landlock: a process outside its domain), open a socket other than
    AF_UNIX, or act on another process of the user (`seccomp.program(parser=True)`). From ABI 6
    it cannot signal a process outside its domain either. Descriptors in `keep_fds` stay open
    (the conversion child's socket to its parent), as do stdin, stdout and stderr; the exit
    status is the program's. `source`: the conversion child of a LaTeX or Word source job, which
    runs its own sandbox (`run`) inside this one: it also takes the machine's source lock
    (`exclusive`) and makes its cgroup under this process's. Only the Landlock backend can start
    inside (the filter refuses the namespaces bubblewrap is made of), so where that backend is
    not to be had (the kernel's ABI, or `env` names bubblewrap) this child is not confined, and
    bubblewrap holds the LaTeX program as before. `sockets`: folders it may make a Unix socket
    in, and nothing else there (LibreOffice's pipe, `uploads._office_child`).

    Where the kernel has no Landlock or the machine no filter (`confinement_available`), the
    command is started as it is, as before; the deployed probe fails on that
    (`ops/sandbox_probe.py`, `pid1_environ_readable`)."""
    import base64
    import json

    from readablestem.core import seccomp as filters

    program = filters.program(parser=True)
    needed = LANDLOCK_MIN_ABI if source else 1
    if program is None or landlock_abi() < needed or (source and env.get(BACKEND_ENV) == "bwrap"):
        yield command, env
        return
    scratch = Path(tempfile.mkdtemp(prefix="rs-child-"))
    environment = {**env, "TMPDIR": str(scratch)}
    trees, reads = system_paths()
    files_rw = ["/dev/null"]
    write = [str(scratch)]
    if source:
        lock = _lock_path(SOURCE_LOCK)
        lock.touch()
        files_rw.append(str(lock))
        environment[LOCK_DIR_ENV] = str(lock.parent)
        group = cgroup_parent()
        if group is not None:
            write.append(str(group))
    spec = {
        "min_abi": 1,
        "cwd": str(scratch),
        "exec": [*trees, *_python_trees(), str(scratch), str(Path(command[0]).resolve())]
        + [str(path) for path in programs],
        "read": [*reads, *_CONFINED_READS, *(str(path) for path in read)],
        "write": write,
        "files_rw": files_rw,
        "files_read": [d for d in _CONFINED_DEVICES if Path(d).exists()],
        "sockets": list(sockets),
        "env": environment,
        "limits": {"core": 0},
        "seccomp": base64.b64encode(program).decode(),
        "cmd": command,
        "keep_fds": list(keep_fds),
        "parent_pid": os.getpid(),
    }
    try:
        yield (
            [_INTERPRETER, "-I", "-S", str(LAUNCHER), json.dumps(spec)],
            {"PATH": "/usr/bin:/bin"},
        )
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


class TooMuchOutput(OSError):
    """A child wrote more than its caller takes (`exchange`)."""


def run_confined(
    command: list[str],
    env: dict[str, str],
    data: bytes | Callable[[IO[bytes]], None],
    timeout_s: float,
    *,
    read: tuple[Path, ...] = (),
    waiting: Callable[[], None] | None = None,
    max_output: int = MAX_CONFINED_OUTPUT,
) -> subprocess.CompletedProcess[bytes]:
    """`command` run to its end as a `confined` child (reading `read` too), with `data` on its
    stdin (or what `data` writes there itself, from a thread, so a large input is not held twice)
    and its stdout captured. Its stderr is discarded: MuPDF's messages can quote the PDF. Raises
    what `subprocess.run` raises (`TimeoutExpired`, once `stop` has ended it, and `OSError`), and
    `TooMuchOutput`, an `OSError`, for a child that writes more than `max_output`: it may be one
    a file has taken over, and what it writes is held here. `waiting` is called every
    `WAITING_POLL_SECONDS` while it runs; what it raises ends the child and is raised here."""
    with (
        confined(command, env, read=read) as (argv, environment),
        subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=environment,
        ) as proc,
    ):
        try:
            out = exchange(proc, data, timeout_s, max_output=max_output, waiting=waiting)
        except BaseException:
            stop(proc)
            raise
        return subprocess.CompletedProcess(argv, proc.returncode, out)


def exchange(
    proc: subprocess.Popen[bytes],
    data: bytes | Callable[[IO[bytes]], None],
    timeout_s: float,
    *,
    max_output: int,
    waiting: Callable[[], None] | None = None,
) -> bytes:
    """Give a child that has just been started `data`, and take what it writes until it has
    ended: `run_confined`'s limits, for a caller that starts the child itself. Whatever this
    raises, the caller ends the child (`stop`)."""
    ends = time.monotonic() + timeout_s

    def look() -> None:
        if time.monotonic() >= ends:
            raise subprocess.TimeoutExpired(proc.args, timeout_s)
        if waiting is not None:
            waiting()

    try:
        threading.Thread(target=_feed, args=(proc.stdin, data), daemon=True).start()
    except RuntimeError as exc:  # no thread to be had: the machine is full, as for a process
        raise OSError(str(exc)) from None
    proc.stdin = None  # the thread's, which closes it
    out = _output(proc, max_output, look)
    while proc.poll() is None:  # it closed its stdout before it ended
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(WAITING_POLL_SECONDS)
            break
        look()
    return out


def _output(proc: subprocess.Popen[bytes], most: int, look: Callable[[], None]) -> bytes:
    """What the child writes, to its end. `look` is asked at least every `WAITING_POLL_SECONDS`."""
    assert proc.stdout is not None
    fd, out, looked = proc.stdout.fileno(), bytearray(), time.monotonic()
    ready = select.poll()  # (not `select`: a busy server's descriptors go past 1024)
    ready.register(fd, select.POLLIN)
    while True:
        if ready.poll(WAITING_POLL_SECONDS * 1000):
            chunk = os.read(fd, 1 << 20)
            if not chunk:
                return bytes(out)
            if len(out) + len(chunk) > most:
                raise TooMuchOutput("the child wrote more than it may")
            out += chunk
        if time.monotonic() - looked >= WAITING_POLL_SECONDS:
            look()
            looked = time.monotonic()


def _feed(stdin: IO[bytes], data: bytes | Callable[[IO[bytes]], None]) -> None:
    with contextlib.suppress(OSError), stdin:  # the child ended before it had read it all
        if isinstance(data, bytes):
            stdin.write(data)
        else:
            data(stdin)


def stop(proc: subprocess.Popen, *, group: bool = False) -> None:
    """End a child started with `confined` and reap it. SIGTERM first: the launcher's supervisor
    answers it by killing and reaping everything the program started, so nothing is left as a
    zombie or an orphan. Then SIGKILL, to its process group with `group` (a child started with
    `start_new_session`), the backstop for one that did not end. Where the child is the program
    itself (no confinement on this machine) the SIGTERM goes to the program."""
    if proc.poll() is None:
        with contextlib.suppress(ProcessLookupError):
            proc.send_signal(signal.SIGTERM)
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=TERM_GRACE_SECONDS)
    with contextlib.suppress(ProcessLookupError, PermissionError):
        if group:
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=TERM_GRACE_SECONDS)


def _landlock_spec(
    command: list[str],
    *,
    ro: tuple[tuple[Path, str], ...],
    rw: tuple[tuple[Path, str], ...],
    tools: tuple[tuple[Path, str], ...],
    env: dict[str, str] | None,
    cwd: str,
    limits: Limits,
    scratch: Path,
    program: bytes | None,
    busy_marker: str = "",
    step_file: str = "",
) -> dict:
    import base64

    trees, reads = system_paths()
    # The files of /dev a Perl uses; nothing else of /dev, and nothing of /proc.
    names = ("/dev/null", "/dev/zero", "/dev/urandom", "/dev/random")
    devices = [d for d in names if Path(d).exists()]
    wanted = {"PATH": "/usr/local/bin:/usr/bin:/bin", **(env or {})}
    environment = {k: (str(scratch) if v == "/tmp" else v) for k, v in wanted.items()}
    return {
        "min_abi": LANDLOCK_MIN_ABI,
        "cwd": cwd,
        "exec": [*trees, *(str(h) for h, _ in tools)],
        "read": [*reads, *(str(h) for h, _ in ro)],
        "write": [str(scratch), *(str(h) for h, _ in rw)],
        "files_rw": ["/dev/null"],
        "files_read": [d for d in devices if d != "/dev/null"],
        "env": environment,
        "limits": {
            "as": limits.memory_bytes, "cpu": limits.cpu_s, "fsize": limits.file_bytes,
            "core": 0, "nofile": NOFILE, "pids": limits.landlock_pids or limits.pids,
            "slack": LANDLOCK_NPROC_SLACK,
        },
        "seccomp": base64.b64encode(program).decode() if program else "",
        "cmd": command,
        "busy_marker": busy_marker,
        "parent_pid": os.getpid(),  # the launcher checks its parent is the process that started it
        "step_file": step_file,
    }  # fmt: skip


def _run(
    name: str,
    command: list[str],
    *,
    ro: tuple[tuple[Path, str], ...] = (),
    rw: tuple[tuple[Path, str], ...] = (),
    tools: tuple[tuple[Path, str], ...] = (),
    env: dict[str, str] | None = None,
    cwd: str = "/",
    limits: Limits | None = None,
    log: Path | None = None,
    seccomp: bool = True,
    cgroup: bool = True,
    cgroup_parent: Path | None = None,
) -> Outcome:
    """`run` on a named backend ("bwrap" or "landlock")."""
    import json

    from readablestem.core import seccomp as filters

    limits = limits or Limits()
    landlock = name == "landlock"
    read_end = write_end = None
    scratch = marker_dir = marker = None
    sink = None
    group = None
    if landlock:
        if landlock_abi() < LANDLOCK_MIN_ABI:
            raise SandboxUnavailable("Landlock is not available here (kernel too old or filtered)")
        program = filters.program(strict=True) if seccomp else None
        if program is None:
            raise SandboxUnavailable("the Landlock backend needs its seccomp filter")
        scratch = Path(tempfile.mkdtemp(prefix="rs-sandbox-"))
        # Where the launcher says the machine was busy: in no folder the program is granted, so
        # only the launcher can make the file.
        marker_dir = Path(tempfile.mkdtemp(prefix="rs-marker-"))
        marker = marker_dir / "busy"
        spec = _landlock_spec(
            command, ro=ro, rw=rw, tools=tools, env=env, cwd=cwd, limits=limits,
            scratch=scratch, program=program, busy_marker=str(marker),
            step_file=str(marker_dir / "step"),
        )  # fmt: skip
        argv = [_INTERPRETER, "-I", "-S", str(LAUNCHER), json.dumps(spec)]
        rw_hosts = (*(host for host, _ in rw), scratch)
    else:
        program = filters.program() if seccomp else None
        if program is not None:
            read_end, write_end = os.pipe()
            os.write(write_end, program)
            os.close(write_end)
        argv = build_argv(
            command, ro=(*ro, *tools), rw=rw, env=env, cwd=cwd, limits=limits,
            seccomp_fd=read_end,
        )  # fmt: skip
        rw_hosts = tuple(host for host, _ in rw)
    try:
        sink = log.open("wb") if log is not None else None
        group = Cgroup.make(limits, cgroup_parent) if cgroup else None
        if group is not None:
            # The process joins the cgroup before it becomes the sandbox, so everything it starts
            # is born in it: moving a running process would leave the children it has already
            # forked outside the limits.
            argv = ["/bin/sh", "-c", JOIN_SCRIPT, str(group.path / "cgroup.procs"), *argv]
        proc = subprocess.Popen(
            argv,
            env={"PATH": "/usr/bin:/bin"},
            stdin=subprocess.DEVNULL,
            stdout=sink or subprocess.DEVNULL,
            stderr=subprocess.STDOUT if sink else subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
            pass_fds=(read_end,) if read_end is not None else (),
        )
        started = looked = time.monotonic()
        processor = not_ready = used = 0.0
        while True:
            try:
                proc.wait(timeout=POLL_SECONDS)
                step, step_errno = _read_step(marker_dir) if proc.returncode else ("", "")
                return Outcome(
                    proc.returncode,
                    busy=bool(proc.returncode) and marker is not None and marker.exists(),
                    over_tasks=step == "over_tasks",
                    step=step,
                    step_errno=step_errno,
                    used_s=used,
                )
            except subprocess.TimeoutExpired:
                pass
            size, entries = _tree_usage(rw_hosts, limits.max_entries)
            tree, resident = process_tree(proc.pid)
            before, looked = looked, time.monotonic()
            # The program's time, not the launcher's, which looks through /proc all the while.
            if program := tree - {proc.pid}:
                had, ready = _processor(program)
                processor = max(processor, had)
                not_ready += 0.0 if ready else looked - before
            used = own_time(looked - started, processor, not_ready)
            timed_out = max(used, (looked - started) / WAITING_FACTOR) > limits.wall_s
            written = (
                size
                + deleted_open_bytes(tree)
                + deleted_mapped_bytes(tree)
                + (log.stat().st_size if log and log.exists() else 0)
            )
            over = written > limits.out_bytes or entries > limits.max_entries
            heavy = bool(limits.group_memory_bytes) and resident > limits.group_memory_bytes
            # (The supervisor checks this too, faster; this is the backstop. Its own task is not the
            # program's.)
            grown = landlock and _tree_tasks(tree - {proc.pid}) > limits.task_bound("landlock")
            if timed_out or over or heavy or grown:
                if landlock:
                    # The supervisor first: it kills what the program started and reaps it
                    # (nothing is left as a zombie for pid 1), then ends. The group kill below
                    # is the backstop for a supervisor that does not.
                    with contextlib.suppress(ProcessLookupError):
                        os.kill(proc.pid, signal.SIGTERM)
                    with contextlib.suppress(subprocess.TimeoutExpired):
                        proc.wait(timeout=TERM_GRACE_SECONDS)
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
                return Outcome(
                    -9, timed_out=timed_out, over_quota=over, over_memory=heavy, over_tasks=grown,
                    used_s=used,
                )  # fmt: skip
    finally:
        if landlock:
            # No pid namespace to end with the program: whatever it left in its group (it cannot
            # leave the group: setsid and setpgid are denied) is killed with it.
            with contextlib.suppress(ProcessLookupError, UnboundLocalError, PermissionError):
                os.killpg(proc.pid, signal.SIGKILL)
        if read_end is not None:
            os.close(read_end)
        if sink is not None:
            sink.close()
        if group is not None:
            group.remove()
        for folder in (scratch, marker_dir):
            if folder is not None:
                shutil.rmtree(folder, ignore_errors=True)
