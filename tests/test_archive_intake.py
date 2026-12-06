"""Unpacking an uploaded zip (`readablestem.web.archive_intake`): every refusal, and that a
plain project unpacks as it is. No LaTeXML and no sandbox here: this is the archive layer."""

from __future__ import annotations

import io
import stat
import struct
import tempfile
import zipfile
from pathlib import Path

import pytest

from readablestem.web import archive_intake as arc

LIMITS = arc.ArchiveLimits()


def zip_with(members: list[tuple[str, bytes, int | None]], *, method=zipfile.ZIP_DEFLATED) -> bytes:
    """(name, data, external_attr or None) members as a zip."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", method) as archive:
        for name, data, attr in members:
            info = zipfile.ZipInfo(name)
            if attr is not None:
                info.external_attr = attr
            archive.writestr(info, data, compress_type=method)
    return buffer.getvalue()


def plain(*names: str) -> bytes:
    return zip_with([(n, b"x", None) for n in names])


def refused(data: bytes, tmp_path: Path, limits: arc.ArchiveLimits = LIMITS) -> str:
    dest = Path(tempfile.mkdtemp(dir=tmp_path))
    with pytest.raises(arc.ArchiveRefused) as raised:
        arc.extract(data, dest, limits)
    return raised.value.code


def test_a_project_unpacks_with_its_own_paths(tmp_path):
    data = zip_with(
        [
            ("main.tex", b"\\documentclass{article}", None),
            ("chapters/one.tex", b"one", None),
            ("figs/a.png", b"\x89PNG", None),
            ("chapters/", b"", None),
        ]
    )
    dest = tmp_path / "p"
    dest.mkdir()
    written = arc.extract(data, dest)
    assert sorted(e.path for e in written) == ["chapters/one.tex", "figs/a.png", "main.tex"]
    assert (dest / "chapters" / "one.tex").read_bytes() == b"one"
    assert oct((dest / "main.tex").stat().st_mode & 0o777) == "0o600"


@pytest.mark.parametrize(
    "name",
    [
        "../evil.tex",
        "/etc/passwd.tex",
        "C:\\evil.tex",
        "a\nb.tex",
        "x/" * 20 + "a.tex",
    ],
)
def test_unsafe_paths_are_refused(name, tmp_path):
    assert refused(plain(name), tmp_path) == "unsafe_path"


def test_a_symlink_member_is_refused(tmp_path):
    link = (stat.S_IFLNK | 0o777) << 16
    data = zip_with([("main.tex", b"/etc/passwd", link)])
    assert refused(data, tmp_path) == "symlink"


@pytest.mark.parametrize("kind", [stat.S_IFCHR, stat.S_IFIFO])
def test_devices_fifos_and_sockets_are_refused(kind, tmp_path):
    data = zip_with([("a.tex", b"", (kind | 0o644) << 16)])
    assert refused(data, tmp_path) == "symlink"


def test_a_zip_over_the_archive_limit_is_refused_before_it_is_opened(tmp_path):
    small = arc.ArchiveLimits(max_zip_bytes=100)
    assert refused(plain("a.tex", "b.tex", "c.tex"), tmp_path, small) == "too_large"


def test_declared_unpacked_size_over_the_limit(tmp_path):
    limits = arc.ArchiveLimits(max_unpacked_bytes=1000, max_file_bytes=900)
    data = zip_with([("a.tex", b"a" * 600, None), ("b.tex", b"b" * 600, None)])
    assert refused(data, tmp_path, limits) == "unpacked_too_large"
    one = zip_with([("a.tex", b"a" * 950, None)])
    assert refused(one, tmp_path, limits) == "unpacked_too_large"


def test_a_zip_bomb_is_refused_by_its_ratio(tmp_path):
    bomb = zip_with([("a.tex", b"\0" * (30 * 1024 * 1024), None)])
    assert len(bomb) < 100_000
    limits = arc.ArchiveLimits(max_file_bytes=50 * 1024 * 1024)
    assert refused(bomb, tmp_path, limits) == "bomb"


def lying_zip(real: bytes, claimed: int) -> bytes:
    """A zip whose central directory and local header claim `claimed` bytes for a member that
    really holds `real` compressed to nothing much."""
    data = bytearray(zip_with([("a.tex", real, None)]))
    packed = struct.pack("<I", claimed)
    # local file header: crc(14) comp(18) uncomp(22); central directory: uncomp at +24
    for marker, offset in ((b"PK\x03\x04", 22), (b"PK\x01\x02", 24)):
        at = data.find(marker)
        data[at + offset : at + offset + 4] = packed
    return bytes(data)


def test_a_header_that_understates_its_size_still_stops_at_the_limit(tmp_path):
    real = b"a" * (3 * 1024 * 1024)
    lying = lying_zip(real, 10)  # claims 10 bytes, holds 3 MB
    limits = arc.ArchiveLimits(max_file_bytes=1024 * 1024, max_unpacked_bytes=2 * 1024 * 1024)
    dest = Path(tempfile.mkdtemp(dir=tmp_path))
    with pytest.raises(arc.ArchiveRefused) as raised:
        arc.extract(lying, dest, limits)
    assert raised.value.code in {"unpacked_too_large", "bad_zip", "bomb"}
    assert sum(p.stat().st_size for p in dest.rglob("*") if p.is_file()) <= 1024 * 1024 + 65536


def test_an_encrypted_member_is_refused(tmp_path):
    data = bytearray(plain("a.tex"))
    for marker, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        at = data.find(marker)
        data[at + offset] |= 0x01  # general purpose flag bit 0: encrypted
    assert refused(bytes(data), tmp_path) == "encrypted"


@pytest.mark.parametrize("data", [b"not a zip at all", b"PK\x03\x04" + b"\0" * 10])
def test_not_a_zip_or_a_damaged_one(data, tmp_path):
    assert refused(data, tmp_path) in {"not_zip", "bad_zip"}


@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("fig.eps", "eps"),
        ("nested.zip", "unsupported_file"),
        (".latexmkrc", "unsupported_file"),
    ],
)
def test_extensions_off_the_list_are_refused(name, code, tmp_path):
    assert refused(plain("main.tex", name), tmp_path) == code


def test_ignored_files_still_count_against_the_limits(tmp_path):
    limits = arc.ArchiveLimits(max_unpacked_bytes=100, max_file_bytes=100)
    data = zip_with([("main.tex", b"x" * 60, None), ("main.aux", b"y" * 60, None)])
    assert refused(data, tmp_path, limits) == "unpacked_too_large"
