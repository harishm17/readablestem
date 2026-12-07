"""pipeline.table_model: where the SLANet-plus file lives, the checked download, the
command that fetches it, the Docker build step, and the vendored pre- and
post-processing around the model (RapidTable 3.0.2)."""

from __future__ import annotations

import hashlib

import httpx
import pytest

from readablestem.pipeline import table_model

FAKE = b"slanet-plus stand-in"


@pytest.fixture
def pinned_to_fake(monkeypatch):
    monkeypatch.setattr(table_model, "MODEL_SHA256", hashlib.sha256(FAKE).hexdigest())


def client(body: bytes = FAKE, status: int = 200, seen: list | None = None) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(str(request.url))
        return httpx.Response(status, content=body)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_fetch_installs_a_file_with_the_pinned_checksum(tmp_path, pinned_to_fake):
    seen: list[str] = []
    path = table_model.fetch(tmp_path, client=client(seen=seen))
    assert path.read_bytes() == FAKE and seen == [table_model.MODEL_URL]
    assert path.stat().st_mode & 0o777 == 0o644  # readable by the app user in the image
    table_model.fetch(tmp_path, client=client(seen=seen))  # already there: no download
    assert len(seen) == 1


def test_fetch_refuses_a_different_file_and_leaves_nothing_behind(tmp_path, pinned_to_fake):
    with pytest.raises(table_model.ModelFileError, match="checksum mismatch"):
        table_model.fetch(tmp_path, client=client(b"something else"))
    assert list(tmp_path.iterdir()) == []
