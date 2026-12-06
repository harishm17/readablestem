"""The proof with the Anthropic provider: recorded with Claude, replayed from the recording.

Offline, like test_proof_engine.py: the model is the fake client, the layout and scoring code
are real. What is checked here is which provider and models the recording carries and that a
replay follows them, while a recording that names no provider (every one made before) keeps
meaning OpenAI.
"""

from __future__ import annotations

import pytest

from proof_support import SET_ID, PdfMedia, fake_client, make_project
from readablestem.config import Settings
from readablestem.core.types import Check
from readablestem.pipeline import html_checks
from readablestem.proof import engine, runner
from readablestem.proof.errors import ProofError

DATE = "2026-10-14"
OPUS, HAIKU = "claude-opus-5-5", "claude-haiku-5-5"


@pytest.fixture(scope="module")
def claude_run(tmp_path_factory):
    root = make_project(tmp_path_factory.mktemp("project"))
    work = tmp_path_factory.mktemp("work")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(html_checks, "axe_checks", lambda html: [Check(name="axe", passed=True)])
        result = engine.run_proof(
            engine.ProofOptions(
                root=root,
                live=True,
                max_usd=5.0,
                date=DATE,
                work_dir=work,
                client_factory=fake_client,
                media_factory=PdfMedia,
                out=root / "PROOF-claude.md",
                n_boot=200,
                provider="anthropic",
            ),
            say=lambda _msg: None,
        )
    return root, work, work / "bundles" / f"{SET_ID}-{DATE}", result


def test_a_live_run_on_another_provider_never_overwrites_proof_md(tmp_path):
    root = make_project(tmp_path / "project")
    options = engine.ProofOptions(
        root=root,
        live=True,
        max_usd=1.0,
        date=DATE,
        work_dir=tmp_path / "work",
        client_factory=fake_client,
        media_factory=PdfMedia,
        provider="anthropic",
    )
    with pytest.raises(ProofError, match="needs --out"):
        engine.run_proof(options, say=lambda _m: None)
    assert not (root / "PROOF.md").exists()


def _full(settings: Settings) -> dict:
    return runner.code_identity(settings)


def _same(settings: Settings) -> dict:
    full = runner.code_identity(settings)
    return {k: v for k, v in full.items() if k != "settings"}
