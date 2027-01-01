"""What a model was asked, as a key.

A recorded answer is good for one question and no other. `asked` lists everything that
decides the answer to a request, in the terms the provider receives it:

- the step, the model and the prompt version (named, so a miss can say which changed);
- the system text as sent (the instructions, with the untrusted-text notice when the system
  block carries it);
- each picture by what it shows (`image_identity`), not by how a PNG encoder wrote it;
- the document text as sent: defanged, cut to the request's limit and fenced
  (`base.sent_context`), so a change to the fence or the limit is a new question;
- the token limit and the image detail;
- the thinking effort the client will ask for, and whether a refusal may be answered by
  another model (Claude only);
- the answer format: the JSON schema of the type the reply is parsed into, whose field
  descriptions the model reads.

`question_key` is the SHA-256 of that list. Nothing about the release is in it: a new
pipeline version, a changed routing rule or a new check after the answer leave every key as
it was, and an edit to a prompt, a schema, the fence or a crop changes the keys of exactly
the requests it touches. The same key names an answer in a recorded answers file
(`eval.answers`) and a page-level answer kept for a job's next try (`pipeline.run`).

`difference` says in content-free words why a request has no recorded answer, from the
lists stored beside the recorded ones ("q" on each row).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from functools import cache
from typing import TYPE_CHECKING, Any, Final

from pydantic import BaseModel

from readablestem.config import Settings
from readablestem.core.images import open_within_budget
from readablestem.models.base import VisionRequest, sent_context, sent_system

if TYPE_CHECKING:
    from PIL.Image import Image

KEY_VERSION: Final = 2
# The "answer format" of a free-text request (`VisionRequest.free_text`): never a schema hash.
FREE_TEXT_FORMAT: Final = "free_text"
_ROWS_AT_ONCE: Final = 64


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- images


class EncodedPicture(bytes):
    """A PNG made here from an image in RGB, with its `image_identity`: known from the pixels, so
    the PNG is not decoded again for each question asked about it."""

    identity: str

    @classmethod
    def of(cls, png: bytes, image: Image) -> EncodedPicture:
        made = cls(png)
        made.identity = _pixels_identity(image)
        return made


def image_identity(png: bytes) -> str:
    """SHA-256 of the decoded pixels ("px:..."), or of the bytes ("raw:...") when the
    data is not an image PIL can read."""
    if isinstance(png, EncodedPicture):
        return png.identity
    try:
        with open_within_budget(png) as image:
            image.load()
            return _pixels_identity(image)
    except (OSError, ValueError, SyntaxError):
        return "raw:" + hashlib.sha256(png).hexdigest()


def _pixels_identity(image: Image) -> str:
    """The pixels are taken some rows at a time: 16 MB in one piece takes three times as long."""
    width, height = image.size
    digest = hashlib.sha256(f"{width}x{height}".encode())
    for top in range(0, height, _ROWS_AT_ONCE):
        rows = image.crop((0, top, width, min(height, top + _ROWS_AT_ONCE)))
        digest.update(rows.convert("RGBA").tobytes())
    return "px:" + digest.hexdigest()


# ----------------------------------------------------------------------------- keys


def effective_effort(settings: Settings, request: VisionRequest) -> str:
    """The thinking effort the client will send for `request`."""
    return settings.anthropic_effort_for(request.step, request.model, request.effort)


@cache
def schema_hash(schema: type[BaseModel]) -> str:
    """The answer format as the model is given it: field names, types and descriptions."""
    return _sha(json.dumps(schema.model_json_schema(), sort_keys=True, separators=(",", ":")))


def _asked_free_text(settings: Settings, request: VisionRequest) -> dict[str, Any]:
    """`asked` for a free-text request: the user text is sent as given (no fence, no
    notice), so those are not in it; the lead-in line and the answer format
    ("free_text", which no schema hash equals) are."""
    return {
        "v": KEY_VERSION,
        "step": request.step,
        "model": request.model,
        "prompt": request.prompt_version,
        "system": _sha(request.instructions),
        "images": [image_identity(png) for png in request.images],
        "context": None if request.context_text is None else _sha(request.context_text),
        "lead_in": None if request.lead_in is None else _sha(request.lead_in),
        "max_output_tokens": request.max_output_tokens,
        "image_detail": request.image_detail,
        "effort": effective_effort(settings, request),
        "schema": FREE_TEXT_FORMAT,
    }


def asked(
    settings: Settings, request: VisionRequest, schema: type[BaseModel] | None
) -> dict[str, Any]:
    """Everything that decides the answer to `request` (module docstring). Content-free:
    document text and instructions appear only as hashes. `schema` None: a free-text
    request (`VisionRequest.free_text`)."""
    if request.free_text:
        return _asked_free_text(settings, request)
    if schema is None:
        raise ValueError("a request with an answer format needs its schema")
    notice = settings.anthropic_notice_in_system
    context = sent_context(request.context_text, request.context_limit, notice_in_system=notice)
    return {
        "v": KEY_VERSION,
        "step": request.step,
        "model": request.model,
        "prompt": request.prompt_version,
        "system": _sha(sent_system(request.instructions, notice_in_system=notice)),
        "images": [image_identity(png) for png in request.images],
        "context": None if context is None else _sha(context),
        "max_output_tokens": request.max_output_tokens,
        "image_detail": request.image_detail,
        "effort": effective_effort(settings, request),
        "schema": schema_hash(schema),
        # (named only where it holds: the keys of every other request stay what they were)
        **({"number_pictures": True} if request.number_pictures else {}),
    }


def key_of(parts: Mapping[str, Any]) -> str:
    return _sha(json.dumps(parts, sort_keys=True, ensure_ascii=False, separators=(",", ":")))


def question_key(
    settings: Settings, request: VisionRequest, schema: type[BaseModel] | None = None
) -> str:
    """The key of the answer to `request`: equal keys mean the same question."""
    return key_of(asked(settings, request, schema))


# --------------------------------------------------------------------------- misses

# What each part is called when it is the reason for a miss, in the order they are named.
_PART_NAMES: Final = {
    "model": "model",
    "prompt": "prompt",
    "system": "instructions",
    "schema": "answer format",
    "lead_in": "lead-in line",
    "context": "nearby text",
    "effort": "effort",
    "max_output_tokens": "token limit",
    "image_detail": "image detail",
    "v": "key version",
}
# Parts short and content-free enough to print both values of.
_PRINTED: Final = frozenset({"model", "prompt", "effort", "max_output_tokens", "image_detail", "v"})


def _differing(parts: Mapping[str, Any], other: Mapping[str, Any]) -> list[str]:
    names = [name for name in _PART_NAMES if parts.get(name) != other.get(name)]
    if "prompt" in names and "system" in names:
        names.remove("system")  # a new prompt version is a new text: say it once
    return names


def difference(parts: Mapping[str, Any], recorded: Iterable[Mapping[str, Any]]) -> str:
    """Why the question `parts` has no answer among the `recorded` questions, as a short
    content-free phrase: what differs from the recorded question nearest to it."""
    same_step = [r for r in recorded if r.get("step") == parts["step"]]
    if not same_step:
        return "no answer recorded for this step"
    same_pictures = [r for r in same_step if r.get("images") == parts["images"]]
    if not same_pictures:
        return "no answer recorded for this picture"
    nearest = min(same_pictures, key=lambda r: len(_differing(parts, r)))
    reasons = []
    for name in _differing(parts, nearest):
        label = _PART_NAMES[name]
        if name in _PRINTED:
            reasons.append(f"{label} {nearest.get(name)} recorded, {parts.get(name)} asked")
        else:
            reasons.append(f"{label} changed")
    return "; ".join(reasons) or "recorded under another key"
