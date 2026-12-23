"""The ways to sign in on this server, worded once.

Every page that names the sign-in methods (the sign-in page, the legal pages, the landing
page, the share page, the admin page, llms.txt) reads this, so a method that is switched
off is named nowhere and one that is on is named everywhere.
"""

from __future__ import annotations


def sign_in_words(*, google: bool, microsoft: bool) -> str:
    """Every way a person can sign in, and so make an account when sign-up is open: "Google",
    "Microsoft" or "Google or Microsoft". Empty when none is on (development sign-in only), so
    no page names a provider that is not there."""
    return " or ".join(name for name, on in (("Google", google), ("Microsoft", microsoft)) if on)
