"""The finished document as an IMS Common Cartridge 1.3 package (T3-8).

A cartridge is the one file format Canvas, Blackboard, Moodle, D2L and Brightspace all import:
a ZIP with `imsmanifest.xml` at its root, which lists the resources, how they are organised,
and the files each resource holds. This module wraps the Canvas version of the document
(`export_canvas`: styles written into the page, pictures as files) in one:

    imsmanifest.xml
    web_resources/<folder>/index.html
    web_resources/<folder>/images/image-01.png ...

The manifest has the cartridge metadata (schema "IMS Common Cartridge", version 1.3.0, the
document's title and language), one organization (a rooted hierarchy: an empty root item
holding one item, titled as the document, that points at the page), and one resource of type
`webcontent` whose files are the page and its pictures. Nothing else goes in: no quizzes, no
discussions, no links to the web, and no script. Nothing in the document's text, MathML,
alt text, headings, tables or links is changed; the page is `export_canvas`'s `index.html`.

The tests check each package against the rules of the Common Cartridge 1.3 profile that
apply to this content (`tests/_cartridge_check.py`). That is not the IMS validator: the official
XML schemas are not in this repository and nothing here fetches them, so a real import into a
Canvas sandbox (docs/canvas-sandbox-test.md) is what shows how a particular LMS reads the file.
"""

from __future__ import annotations

import hashlib
import re
import zipfile
from html import escape
from io import BytesIO
from urllib.parse import quote

from readablestem.pipeline.assemble import DEFAULT_TITLE, with_medium
from readablestem.pipeline.export_canvas import ZIP_TIME, CanvasExport

NS_CP = "http://www.imsglobal.org/xsd/imsccv1p3/imscp_v1p1"
NS_LOMIMSCC = "http://ltsc.ieee.org/xsd/imsccv1p3/LOM/manifest"
NS_LOM = "http://ltsc.ieee.org/xsd/imsccv1p3/LOM/resource"
NS_XSI = "http://www.w3.org/2001/XMLSchema-instance"
SCHEMA_LOCATION = (
    f"{NS_CP} http://www.imsglobal.org/profile/cc/ccv1p3/ccv1p3_imscp_v1p2_v1p0.xsd "
    f"{NS_LOM} http://www.imsglobal.org/profile/cc/ccv1p3/LOM/ccv1p3_lomresource_v1p0.xsd "
    f"{NS_LOMIMSCC} http://www.imsglobal.org/profile/cc/ccv1p3/LOM/ccv1p3_lommanifest_v1p0.xsd"
)
SCHEMA = "IMS Common Cartridge"
SCHEMA_VERSION = "1.3.0"
MANIFEST = "imsmanifest.xml"
WEB_RESOURCES = "web_resources"
RESOURCE_TYPE = "webcontent"
_LANGUAGE = re.compile(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*\Z")


def _id(prefix: str, seed: str) -> str:
    """A stable XML ID: a letter prefix and a hash, so the same document gives the same file."""
    return f"{prefix}_{hashlib.sha256(f'{prefix}:{seed}'.encode()).hexdigest()[:16]}"


def _language(lang: str) -> str:
    return lang if _LANGUAGE.match(lang) else "en"


def manifest_xml(export: CanvasExport, files: list[str]) -> str:
    """`imsmanifest.xml` for the cartridge holding `files` (paths inside the zip, the page
    first)."""
    title = escape(" ".join(export.title.split()) or DEFAULT_TITLE, quote=True)
    seed = export.folder
    page = files[0]
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<manifest identifier="{_id("MANIFEST", seed)}" xmlns="{NS_CP}" '
        f'xmlns:lom="{NS_LOM}" xmlns:lomimscc="{NS_LOMIMSCC}" xmlns:xsi="{NS_XSI}" '
        f'xsi:schemaLocation="{SCHEMA_LOCATION}">',
        "  <metadata>",
        f"    <schema>{SCHEMA}</schema>",
        f"    <schemaversion>{SCHEMA_VERSION}</schemaversion>",
        "    <lomimscc:lom>",
        "      <lomimscc:general>",
        f'        <lomimscc:title><lomimscc:string language="{_language(export.lang)}">'
        f"{title}</lomimscc:string></lomimscc:title>",
        "      </lomimscc:general>",
        "    </lomimscc:lom>",
        "  </metadata>",
        "  <organizations>",
        f'    <organization identifier="{_id("ORG", seed)}" structure="rooted-hierarchy">',
        f'      <item identifier="{_id("ROOT", seed)}">',
        f'        <item identifier="{_id("ITEM", seed)}" identifierref="{_id("RES", seed)}">',
        f"          <title>{title}</title>",
        "        </item>",
        "      </item>",
        "    </organization>",
        "  </organizations>",
        "  <resources>",
        f'    <resource identifier="{_id("RES", seed)}" type="{RESOURCE_TYPE}" '
        f'href="{escape(quote(page), quote=True)}">',
        *(f'      <file href="{escape(quote(name), quote=True)}"/>' for name in files),
        "    </resource>",
        "  </resources>",
        "</manifest>",
        "",
    ]
    return "\n".join(lines)


def build_cartridge(export: CanvasExport) -> bytes:
    """The Common Cartridge zip of an export, in a fixed order with a fixed timestamp (the
    same document gives the same bytes). The page is `export.index_html`; its pictures keep
    their relative addresses, so they sit beside it."""
    base = f"{WEB_RESOURCES}/{export.folder}"
    page = f"{base}/index.html"
    pictures = sorted(f"{base}/{name}" for name in export.images)
    files = [page, *pictures]
    entries: list[tuple[str, bytes]] = [(MANIFEST, manifest_xml(export, files).encode("utf-8"))]
    entries.append((page, with_medium(export.index_html, "Common Cartridge").encode("utf-8")))
    entries += [(f"{base}/{name}", data) for name, data in sorted(export.images.items())]
    out = BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries:
            info = zipfile.ZipInfo(name, ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            info.create_system = 3
            archive.writestr(info, data)
    return out.getvalue()
