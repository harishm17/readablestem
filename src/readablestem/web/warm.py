"""What the first visitors after a start would otherwise wait for, done before the port opens.

- **Templates.** Jinja compiles a template when a page first uses it, up to 0.2 s for one, and
  1.2 s for them all. The image build compiles them (`write_templates`, `readablestem ops
  page-templates`) and a start loads them in 0.04 s. Compiled code is used only for the very text
  it was made from; one that is missing, unreadable or of another text is compiled as before.
- **Routes.** FastAPI builds the routes of a router at the first request that reaches it.

A checkout has no compiled templates (they are never committed), and its server compiles each at
first use: a restart there stays quick.
"""

from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path
from types import CodeType

import jinja2
from fastapi import FastAPI
from jinja2.bccache import Bucket
from starlette.routing import NoMatchFound

from readablestem.web.logsafe import log_event

logger = logging.getLogger(__name__)

# Written by the image build (`readablestem ops page-templates`), never committed.
COMPILED_DIR = Path(__file__).resolve().parent / "templates_compiled"


class CompiledTemplates(jinja2.FileSystemBytecodeCache):
    """The image's compiled templates, only read: the app user cannot write there."""

    def __init__(self) -> None:
        super().__init__(str(COMPILED_DIR))

    def load_bytecode(self, bucket: Bucket) -> None:
        try:
            super().load_bytecode(bucket)
            if bucket.code is None or isinstance(bucket.code, CodeType):
                return
            reason = "not_code"
        except Exception as exc:  # Jinja itself only expects a file cut short at the end
            reason = type(exc).__name__
        bucket.reset()  # it is compiled, as without the file
        log_event(logger, "compiled_template_unreadable", logging.WARNING, reason=reason)

    def dump_bytecode(self, bucket: Bucket) -> None:
        """Nothing: what a request compiles is kept in memory."""


def write_templates() -> int:
    """Compile every template into `COMPILED_DIR`, for the image build; how many. One that does
    not compile raises, and ends the build: its page would fail for every visitor."""
    from readablestem.web.app import make_templates

    shutil.rmtree(COMPILED_DIR, ignore_errors=True)  # made by this code, all of them
    COMPILED_DIR.mkdir()
    env = make_templates().env
    env.bytecode_cache = jinja2.FileSystemBytecodeCache(str(COMPILED_DIR))
    names = env.list_templates()
    for name in names:
        env.get_template(name)
    for file in COMPILED_DIR.iterdir():
        file.chmod(0o644)  # Jinja's are for their owner alone: root, and not the app user
    return len(names)


def warm(app: FastAPI) -> None:
    """Load the image's templates and build every route. Whatever fails is logged and left to the
    request that needs it: one broken page does not keep the site from starting."""
    started = time.perf_counter()
    env = app.state.ctx.templates.env
    names = env.list_templates() if COMPILED_DIR.is_dir() else []
    for name in names:
        try:
            env.get_template(name)
        except Exception as exc:
            log_event(
                logger, "template_broken", logging.ERROR, template=name, reason=type(exc).__name__
            )
    try:
        app.url_path_for("")  # no route has this name, so every one is built and asked
    except NoMatchFound:
        pass
    except Exception as exc:
        log_event(logger, "routes_not_built", logging.ERROR, reason=type(exc).__name__)
    ms = round((time.perf_counter() - started) * 1000)
    log_event(logger, "pages_warm", templates=len(names), ms=ms)
