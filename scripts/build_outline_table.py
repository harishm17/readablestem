"""Build the outline decode's glyph table from the MathJax maths fonts.

    uv run python scripts/build_outline_table.py [--fonts DIR] [--out DIR] [--check]
        [--audit FILE]

The input is the 55 OTF faces of the MathJax 1.1.1 font archive (`archive/STIXv1.1.1/Fonts/
STIX-MathJax/otf/` in the GitHub repository stipub/stixfonts). Without `--fonts` they are
fetched with `gh api` into a temporary folder. Each face's SHA-256 and name IDs 0, 13 and 14
are recorded in `faces.json` and compared with the copy already committed there: a face that
differs stops the build. fontTools is needed here and nowhere else (the `dev` group).

It writes into `--out` (default `src/readablestem/pipeline/data/outline-glyphs/`):

- `outline-glyphs.json.gz`: the table the decode ships (`layout/outline_table.py` reads it):
  every glyph with an outline (contours in font units, y down, rounded to 0.01) and its class,
  and every class (canonical character, style, base characters, the rule that chose it, size);
- `faces.json`: each face's SHA-256 and name IDs, the text of each name written once.

`--audit` also writes the class audit, to read after a change of the rules: every class with
more than one member, its canonical character and the rule that chose it, and the glyphs that
pass the round-shape test.

Classes. Outlines that score within `TOL` of each other (`outline_table.dist`) at the same
height and bottom (one font unit) are one class. A class's canonical character is chosen by
these rules, in this order:

1. a mathematical alphanumeric code point folds to its base character;
2. a Latin letter wins over its Greek and Cyrillic look-alikes (the lowest Latin code point);
3. otherwise the lowest code point (so U+007C, U+2223 and U+23D0 are U+007C; U+2016 and
   U+2225 are U+2016; U+2216 and U+29F5 are U+2216; U+2210 and U+2A3F are U+2210).

No face, file or label of the output carries the fonts' reserved names: faces are named by
their family and variant ("Main-Bold").

`--check` builds into a temporary folder and compares it with the committed files instead of
writing them.
"""

from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import subprocess
import sys
import tempfile
import unicodedata
from bisect import bisect_right
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from fontTools.pens.recordingPen import RecordingPen  # noqa: E402
from fontTools.ttLib import TTFont  # noqa: E402

from readablestem.pipeline.layout import outline_table as T  # noqa: E402

DEFAULT_OUT = REPO / "src" / "readablestem" / "pipeline" / "data" / "outline-glyphs"
REPOSITORY = "stipub/stixfonts"
FOLDER = "archive/STIXv1.1.1/Fonts/STIX-MathJax/otf"
FILE_PREFIX = "STIXMathJax_"
SIZE_TOL = 1.0  # font units: the same class has the same height and bottom
ROUND_ASPECT = (0.9, 1.1)
# Unicode math class L ("large": n-ary operators, integrals, and the radicals, MathClass.txt
# revision 15), as code point ranges. MathJax, following TeX, sets these on the maths axis (a
# radical sign grows with its radicand): none sits on the line's baseline.
LARGE_OPERATORS = (
    (0x0606, 0x0607),
    (0x2140, 0x2140),
    (0x220F, 0x2211),
    (0x221A, 0x221C),
    (0x222B, 0x2233),
    (0x22C0, 0x22C3),
    (0x27CC, 0x27CC),
    (0x27D5, 0x27D9),
    (0x29F8, 0x29F9),
    (0x2A00, 0x2A21),
    (0x2AFC, 0x2AFC),
    (0x2AFF, 0x2AFF),
)
SIZE_FACE_PREFIX = "Size"  # the faces of the delimiters drawn larger than the text: Size1..Size5

_FAMILY_BASE = {
    "Script": "script",
    "Fraktur": "fraktur",
    "DoubleStruck": "double-struck",
    "SansSerif": "sans-serif",
    "Monospace": "monospace",
}
_VARIANT_STYLE = {
    "Regular": "upright",
    "Bold": "bold",
    "Italic": "italic",
    "BoldItalic": "bold-italic",
}


def fetch(into: Path) -> None:
    """The OTF faces of the archive, with `gh api` (the GitHub CLI, signed in)."""
    listing = subprocess.run(
        ["gh", "api", f"repos/{REPOSITORY}/contents/{FOLDER}", "--jq", ".[].name"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split()
    for name in listing:
        if not name.endswith(".otf"):
            continue
        raw = subprocess.run(
            [
                "gh",
                "api",
                "-H",
                "Accept: application/vnd.github.raw",
                f"repos/{REPOSITORY}/contents/{FOLDER}/{name}",
            ],
            check=True,
            capture_output=True,
        ).stdout
        (into / name).write_bytes(raw)


# ------------------------------------------------------------------ characters and styles


def fold(ch: str) -> str:
    """Rule 1: a mathematical alphanumeric (a font variant by decomposition) folds to its base."""
    if unicodedata.decomposition(ch).startswith("<font>"):
        n = unicodedata.normalize("NFKC", ch)
        if len(n) == 1:
            return n
    return ch


def script_of(ch: str) -> str:
    try:
        name = unicodedata.name(ch)
    except ValueError:
        return "?"
    for word in ("LATIN", "GREEK", "CYRILLIC"):
        if name.startswith(word):
            return word.lower()
    return "other"


def face_style(face: str) -> str:
    family, variant = face.split("-", 1)
    base = _FAMILY_BASE.get(family)
    style = _VARIANT_STYLE[variant]
    if base:
        return base if variant == "Regular" else f"{base}-{style}"
    return style


def code_point_style(ch: str) -> str | None:
    """The style a code point's own name gives (a mathematical alphanumeric), else None."""
    try:
        name = unicodedata.name(ch)
    except ValueError:
        return None
    if not unicodedata.decomposition(ch).startswith("<font>"):
        return None
    words = (
        name.replace("SANS-SERIF", "SANS_SERIF")
        .replace("DOUBLE-STRUCK", "DOUBLE_STRUCK")
        .replace("BLACK-LETTER", "FRAKTUR")
        .split()
    )
    family = None
    for word, value in (
        ("SANS_SERIF", "sans-serif"),
        ("MONOSPACE", "monospace"),
        ("DOUBLE_STRUCK", "double-struck"),
        ("SCRIPT", "script"),
        ("FRAKTUR", "fraktur"),
    ):
        if word in words:
            family = value
    bold, italic = "BOLD" in words, "ITALIC" in words
    modifier = (("bold-" if bold else "") + ("italic" if italic else "")).rstrip("-")
    if "MATHEMATICAL" not in words and not family and not bold and not italic:
        return None  # a letterlike with no style word (PLANCK CONSTANT): the face says
    if family:
        return family + (("-" + modifier) if modifier else "")
    return modifier or "upright"


def on_axis(face: str, ch: str) -> bool:
    """Is a glyph of `face` for `ch` one that MathJax centres on the maths axis and does not set
    on the baseline: a size variant of a delimiter (a face of the Size family, which also holds
    the stretched pieces) or a large operator (Unicode math class L)?"""
    cp = ord(fold(ch))
    return face.startswith(SIZE_FACE_PREFIX) or any(lo <= cp <= hi for lo, hi in LARGE_OPERATORS)


def member_style(face: str, ch: str) -> str:
    return code_point_style(ch) or face_style(face)


# ------------------------------------------------------------------ reading the fonts


def read_faces(folder: Path) -> tuple[list[dict], list[dict]]:
    """(faces, glyph entries) of every OTF face of `folder`, sorted by file name."""
    faces, entries = [], []
    for path in sorted(folder.glob("*.otf")):
        raw = path.read_bytes()
        font = TTFont(path)
        names = font["name"]
        face = path.stem.removeprefix(FILE_PREFIX)
        cmap = font.getBestCmap()
        glyph_set = font.getGlyphSet()
        by_glyph: dict[str, list[int]] = collections.defaultdict(list)
        for cp, name in cmap.items():
            by_glyph[name].append(cp)
        with_outline = 0
        for name, cps in sorted(by_glyph.items(), key=lambda kv: min(kv[1])):
            pen = RecordingPen()
            glyph_set[name].draw(pen)
            contours: list[list[tuple[float, float]]] = []
            for op, args in pen.value:
                if op == "moveTo":
                    contours.append([(round(float(args[0][0]), 2), round(-float(args[0][1]), 2))])
                elif op in ("lineTo", "curveTo", "qCurveTo"):
                    contours[-1].extend(
                        (round(float(x), 2), round(-float(y), 2)) for x, y in args if x is not None
                    )
            npts = sum(len(c) for c in contours)
            if not contours or npts < 3:
                continue
            pts = [p for c in contours for p in c]
            ys = [p[1] for p in pts]
            with_outline += 1
            entries.append(
                {
                    "face": face,
                    "cps": sorted(cps),
                    "contours": contours,
                    "h": max(ys) - min(ys),
                    "bottom": max(ys),
                    "curved": any(op in ("curveTo", "qCurveTo") for op, _ in pen.value),
                }
            )
        faces.append(
            {
                "face": face,
                "bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
                "units_per_em": font["head"].unitsPerEm,
                "mapped_glyphs": len(by_glyph),
                "glyphs_with_outline": with_outline,
                "name_id_0": names.getDebugName(0),
                "name_id_13": names.getDebugName(13),
                "name_id_14": names.getDebugName(14),
            }
        )
    return faces, entries


def faces_record(faces: list[dict]) -> dict:
    """`faces.json`: the name IDs' text is written once and each face points at it."""
    texts: list[str] = []
    out = []
    for f in faces:
        row = {k: v for k, v in f.items() if not k.startswith("name_id_")}
        for key in ("name_id_0", "name_id_13", "name_id_14"):
            text = f[key]
            if text not in texts:
                texts.append(text)
            row[key] = texts.index(text)
        out.append(row)
    return {"names": texts, "faces": out}


# ------------------------------------------------------------------ classes


def build_classes(entries: list[dict]) -> tuple[list[dict], list[int]]:
    for i, e in enumerate(entries):
        pts = [p for c in e["contours"] for p in c]
        e["id"], e["nc"], e["np"] = i, len(e["contours"]), len(pts)
        e["norm"], e["asp"] = T.normed(pts)
    parent = list(range(len(entries)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    by_nc: dict[int, list[int]] = collections.defaultdict(list)
    for e in entries:
        by_nc[e["nc"]].append(e["id"])
    for nc, ids in by_nc.items():
        if nc > 8:
            continue
        ids.sort(key=lambda i: entries[i]["asp"])
        asps = [entries[i]["asp"] for i in ids]
        for pos, i in enumerate(ids):
            a = entries[i]
            hi = bisect_right(asps, a["asp"] + T.aspect_band(a["asp"]) * 1.5, pos + 1)
            for j in ids[pos + 1 : hi]:
                b = entries[j]
                if not (T.aspect_ok(a["asp"], b["asp"]) or T.aspect_ok(b["asp"], a["asp"])):
                    continue
                if not (T.points_ok(a["np"], b["np"]) or T.points_ok(b["np"], a["np"])):
                    continue
                if (
                    abs(a["h"] - b["h"]) <= SIZE_TOL
                    and abs(a["bottom"] - b["bottom"]) <= SIZE_TOL
                    and T.dist(a["norm"], b["norm"]) <= T.TOL
                ):
                    parent[find(i)] = find(j)
    groups: dict[int, list[int]] = collections.defaultdict(list)
    for i in range(len(entries)):
        groups[find(i)].append(i)
    classes, class_of = [], [0] * len(entries)
    for _, ids in sorted(groups.items(), key=lambda kv: min(kv[1])):
        members = sorted(
            ((e["face"], cp) for i in ids for e in [entries[i]] for cp in e["cps"]),
            key=lambda m: (m[1], m[0]),
        )
        every = {fold(chr(cp)) for _, cp in members}
        # STIX keeps private-use copies of glyphs: aliases of the real character, not a meaning.
        private = {b for b in every if 0xE000 <= ord(b) <= 0xF8FF}
        bases = (every - private) or every
        scripts = {script_of(b) for b in bases}
        latin = [b for b in bases if script_of(b) == "latin"]
        if latin and scripts & {"greek", "cyrillic"}:
            canon, rule = min(latin, key=ord), "2"
        elif len(bases) > 1:
            canon, rule = min(bases, key=ord), "3"
        else:
            canon = next(iter(bases))
            rule = "1" if any(fold(chr(cp)) != chr(cp) for _, cp in members) else "-"
        styles = {member_style(face, chr(cp)) for face, cp in members}
        style = styles.pop() if len(styles) == 1 else "unknown"
        first = entries[ids[0]]
        for i in ids:
            class_of[i] = len(classes)
        classes.append(
            {
                "canon": canon,
                "style": style,
                "bases": "".join(sorted(bases)),
                "rule": rule,
                "pua_only": bases == private,
                # Every member: a class that also holds a glyph set on the baseline (the bar of
                # Main-Regular has the outline of the vertical-line extension) is not certain.
                "axis": all(on_axis(face, chr(cp)) for face, cp in members),
                "h": first["h"] + 0.0,
                "bottom": first["bottom"] + 0.0,  # + 0.0: no "-0"
                "members": members,
                "ids": ids,
            }
        )
    return classes, class_of


def round_glyphs(entries: list[dict], classes: list[dict], class_of: list[int]) -> list[dict]:
    """The classes of one closed curved contour of aspect 0.9 to 1.1 whose points are all within
    `ROUND_DEV` of their mean distance to the box's centre (a dot, a circle, a bullet)."""
    found: dict[int, dict] = {}
    for e in entries:
        if e["nc"] != 1 or not e["curved"] or not ROUND_ASPECT[0] <= e["asp"] <= ROUND_ASPECT[1]:
            continue
        if T.radial_dev(T.dedup(e["contours"][0])) <= T.ROUND_DEV:
            found[class_of[e["id"]]] = classes[class_of[e["id"]]]
    return [found[k] for k in sorted(found)]


def audit(faces: list[dict], entries: list[dict], classes: list[dict], rounds: list[dict]) -> str:
    multi = [c for c in classes if len(c["members"]) > 1]
    lines = [
        f"Class audit of the outline glyph table: {len(faces)} faces, {len(entries)} glyphs "
        f"with an outline, {len(classes)} classes, {len(multi)} with more than one member.",
        f"A class is outlines within TOL={T.TOL} (symmetric mean nearest-point distance, in glyph "
        f"heights) at the same height and bottom (+-{SIZE_TOL:g} font unit).",
        "Canonical character, by rule, in this order: 1 a mathematical alphanumeric folds to its "
        "base; 2 a Latin letter wins over Greek and Cyrillic look-alikes; 3 the lowest code point.",
        "In the rule column '-' is a class with one base character. Style 'unknown': the "
        "members' faces or code points disagree.",
        "",
    ]
    for n, c in enumerate(classes):
        if len(c["members"]) < 2:
            continue
        lines.append(
            f"class {n}: canonical {c['canon']!r} (U+{ord(c['canon']):04X}), rule {c['rule']}, "
            f"style {c['style']}, {len(c['members'])} members, height {c['h']:g}, "
            f"bottom {c['bottom']:g}"
        )
        lines.extend(
            f"    {face} U+{cp:04X} {unicodedata.name(chr(cp), '?')}" for face, cp in c["members"]
        )
    by_rule = collections.Counter(c["rule"] for c in multi)
    lines += [
        "",
        "SUMMARY",
        f"classes with more than one member: {len(multi)}",
        f"by the rule that chose the canonical character: {dict(sorted(by_rule.items()))}",
        f"classes with style unknown: {sum(c['style'] == 'unknown' for c in multi)}",
        f"classes of private-use code points only: {sum(c['pua_only'] for c in classes)}",
        f"classes set on the maths axis, not the baseline: {sum(c['axis'] for c in classes)}",
        "",
        f"ROUND GLYPHS (one closed curved contour, aspect {ROUND_ASPECT[0]} to {ROUND_ASPECT[1]}, "
        f"every point within {T.ROUND_DEV} of the mean radius): {len(rounds)} classes",
    ]
    for c in rounds:
        name = unicodedata.name(c["canon"], "?")
        lines.append(f"    {c['canon']!r} U+{ord(c['canon']):04X} {name}")
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ output


def render(
    faces: list[dict], entries: list[dict], classes: list[dict], class_of: list[int]
) -> dict:
    table = {
        "glyphs": [
            [class_of[e["id"]], [[list(p) for p in c] for c in e["contours"]]] for e in entries
        ],
        "classes": [
            [
                c["canon"],
                c["style"],
                c["bases"],
                c["rule"],
                c["pua_only"],
                c["h"],
                c["bottom"],
                c["axis"],
            ]
            for c in classes
        ],
    }
    gz = gzip.compress(
        json.dumps(table, separators=(",", ":"), ensure_ascii=False).encode(), 9, mtime=0
    )
    return {
        T.TABLE_FILE: gz,
        "faces.json": (
            json.dumps(faces_record(faces), indent=1, ensure_ascii=False) + "\n"
        ).encode(),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--fonts", type=Path, help="a folder with the OTF faces (else fetched)")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--check", action="store_true", help="compare with the committed files")
    parser.add_argument("--audit", type=Path, help="also write the class audit to this file")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        folder = args.fonts
        if folder is None:
            folder = Path(tmp)
            fetch(folder)
        faces, entries = read_faces(folder)
        committed = args.out / "faces.json"
        if committed.exists():
            known = {f["face"]: f["sha256"] for f in json.loads(committed.read_text())["faces"]}
            changed = [f["face"] for f in faces if known.get(f["face"]) != f["sha256"]]
            if changed or len(known) != len(faces):
                print(f"faces differ from {committed}: {changed or 'count'}", file=sys.stderr)
                return 1
        classes, class_of = build_classes(entries)
        files = render(faces, entries, classes, class_of)
    multi = sum(len(c["members"]) > 1 for c in classes)
    print(
        f"{len(faces)} faces, {len(entries)} glyphs, {len(classes)} classes, "
        f"{multi} with several members"
    )
    if args.audit is not None:
        rounds = round_glyphs(entries, classes, class_of)
        args.audit.write_text(audit(faces, entries, classes, rounds), encoding="utf-8")
    if args.check:
        stale = [
            n
            for n, b in files.items()
            if not (args.out / n).exists() or (args.out / n).read_bytes() != b
        ]
        print("committed files are current" if not stale else f"stale: {stale}")
        return 1 if stale else 0
    args.out.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (args.out / name).write_bytes(data)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
