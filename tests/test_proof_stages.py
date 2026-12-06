"""The seams other work packages fill: stage plugins, the parsers hook, the shared form of
other systems' outputs."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from readablestem.proof import stages
from readablestem.proof.bundle import BundleWriter
from readablestem.proof.errors import BundleError, ProofError
from readablestem.proof.intermediate import parse_system_section

# Contract with proof/parsers: `make proof PDF_DIR=... OUT_DIR=...` writes
# OUT_DIR/<arm>/<book>__<page>.json for each PDF in PDF_DIR. This one writes "{}".
DEMO_MAKEFILE = (
    "proof:\n"
    "\tmkdir -p $(OUT_DIR)/demo\n"
    "\tfor f in $(PDF_DIR)/*.pdf; do b=`basename $$f .pdf`; "
    "echo '{}' > $(OUT_DIR)/demo/$$b.json; done\n"
)


def test_the_repository_wires_every_stage_plugin():
    loaded = stages.load_plugins()
    assert loaded == [
        "readablestem.proof.invented",
        "readablestem.proof.comparison",
        "readablestem.proof.parsers",
        "readablestem.proof.labels",
    ]


# ------------------------------------------------------------------ the parsers hook


def record_context(root: Path, work: Path, pdfs: dict[str, Path], said: list[str]):
    return stages.RecordContext(
        pset=None,  # type: ignore[arg-type]
        root=root,
        gold_dir=work,
        records=[],
        arm=None,  # type: ignore[arg-type]
        settings=None,  # type: ignore[arg-type]
        work_dir=work,
        pdf_paths=pdfs,
        say=said.append,
    )


def parser_stage():
    return stages.default_stages()["parser_comparison"]


@pytest.mark.skipif(shutil.which("make") is None, reason="needs make")
def test_proof_parsers_is_run_with_the_pdfs_and_its_output_lands_in_the_bundle(tmp_path):
    root = tmp_path / "root"
    folder = root / "proof" / "parsers"
    folder.mkdir(parents=True)
    (folder / "Makefile").write_text(DEMO_MAKEFILE)
    pdf = tmp_path / "in.pdf"
    pdf.write_bytes(b"%PDF-1.4 demo")
    writer = BundleWriter(tmp_path / "bundle")
    parser_stage().record(record_context(root, tmp_path / "work", {"physics/p-1": pdf}, []), writer)
    assert (writer.partial / "systems" / "demo" / "physics__p-1.json").is_file()
    copied = tmp_path / "work" / "parser-pdfs" / "physics__p-1.pdf"
    assert copied.read_bytes() == pdf.read_bytes()


@pytest.mark.skipif(shutil.which("make") is None, reason="needs make")
def test_a_failing_parsers_run_stops_the_proof(tmp_path):
    root = tmp_path / "root"
    (root / "proof" / "parsers").mkdir(parents=True)
    (root / "proof" / "parsers" / "Makefile").write_text("proof:\n\tfalse\n")
    writer = BundleWriter(tmp_path / "bundle")
    with pytest.raises(ProofError, match="proof/parsers failed"):
        parser_stage().record(record_context(root, tmp_path / "w", {}, []), writer)


# ------------------------------------------------------------ the shared output form


def section_json(**extra) -> dict:
    return {
        "arm": "docling-default",
        "section": "physics/p-1",
        "status": "ok",
        "seconds": 1.5,
        "headings": [{"order": 0, "level": 2, "text": "A heading"}],
        **extra,
    }


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"status": "great"}, "status must be one of"),
        ({"headings": [{"level": "2", "text": "x"}]}, "integer level"),
    ],
)
def test_a_malformed_system_section_is_refused_with_its_place(change, message):
    with pytest.raises(BundleError, match=message):
        parse_system_section(section_json(**change), where="systems/a/b.json")
