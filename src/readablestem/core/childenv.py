"""The environment and the memory of child processes that parse files from the internet.

MuPDF is C code reading untrusted bytes. If a crafted file ever got code running in the child,
the child's environment would be the first place to look for keys, so it gets only what an
interpreter needs to start: no API keys, session secret, cron token or database URL
(`tests/test_audit_uploads.py`).

Kept free of heavy imports: every such child loads this module.
"""

from __future__ import annotations

import os

# Names an interpreter or the C library may want; nothing here is a secret.
_ALLOWED = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "TZ", "SYSTEMROOT")


# Every child that reads a PDF runs under an address-space cap (RLIMIT_AS). numpy's BLAS and
# OpenMP start one thread per core, and each thread reserves stack and a malloc arena, so on a
# many-core host (16+ cores) importing numpy alone can exceed the cap and the child fails before
# reading anything (an upload refused as "could not be opened"). None of these children needs
# parallel linear algebra.
_FIXED = {
    "OPENBLAS_NUM_THREADS": "1",
    "OMP_NUM_THREADS": "1",
    "MKL_NUM_THREADS": "1",
    "MALLOC_ARENA_MAX": "2",
    # ONNX Runtime's usage telemetry to Microsoft, on by default (readablestem/__init__.py).
    "ORT_DISABLE_TELEMETRY": "1",
}


# What a parent sets for a child whose PDF the server vouches was moved
# (`core.structure_move.Moved`): the child does not move the bytes again.
MOVED_ENV = "RS_BYTES_MOVED"


def child_env(*, moved: bool = False) -> dict[str, str]:
    """A copy of the allowed variables of this process's environment, plus fixed thread and
    arena limits that keep a capped child inside its address-space limit on any host. With
    `moved` the child is told the PDF it reads is `structure_move.Moved`."""
    env = {name: os.environ[name] for name in _ALLOWED if name in os.environ}
    env.update(_FIXED)
    if moved:
        env[MOVED_ENV] = "1"
    return env


def limit_memory(max_bytes: int) -> None:
    """Cap this process's address space (Linux, macOS). Best effort elsewhere."""
    try:
        import resource

        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        if hard != resource.RLIM_INFINITY:
            max_bytes = min(max_bytes, hard)
        if soft == resource.RLIM_INFINITY or soft > max_bytes:
            resource.setrlimit(resource.RLIMIT_AS, (max_bytes, hard))
    except (ImportError, ValueError, OSError):
        pass


def limit_arenas() -> None:
    """The arena limit of `child_env` for this process itself, before it starts its threads (glibc;
    best effort elsewhere). Without it each thread that draws pages keeps the memory of its own
    largest picture."""
    try:
        import ctypes

        ctypes.CDLL(None).mallopt(-8, int(_FIXED["MALLOC_ARENA_MAX"]))  # M_ARENA_MAX
    except (ImportError, OSError, AttributeError, TypeError):
        pass


def give_back_memory() -> None:
    """Return what this process has freed to the system (glibc; best effort elsewhere). The C
    library otherwise keeps it: resident memory falls, the address space stays."""
    try:
        import ctypes

        ctypes.CDLL(None).malloc_trim(0)
    except (ImportError, OSError, AttributeError):
        pass
