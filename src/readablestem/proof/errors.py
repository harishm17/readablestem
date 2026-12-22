"""Errors of the proof check. Each carries the exit code the CLI returns for it."""

from __future__ import annotations


class ProofError(RuntimeError):
    """Something the user has to fix before the check can run. Exit code 2."""

    code = 2


class PinMismatch(ProofError):
    """A hash or pin does not match: the gold, the preregistration or a bundle file is not
    the one the registry names. Exit code 3."""

    code = 3


class BundleError(ProofError):
    """The recorded run is missing or damaged. Exit code 3."""

    code = 3
