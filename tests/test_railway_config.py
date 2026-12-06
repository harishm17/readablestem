"""The Railway infrastructure file (.railway/railway.ts) names the right services and settings,
points at things that exist, keeps the web and cron services apart, and no legacy
railway.json is left to compete with it (docs/deploy-railway.md).

The file is TypeScript run by the Railway CLI, so these tests read it as text. They do not
reach Railway: `railway config plan` is the check against the live project.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

from readablestem.cli.main import build_parser
from readablestem.web.routes.pages import router as pages_router

ROOT = Path(__file__).resolve().parents[1]
IAC = ROOT / ".railway" / "railway.ts"


def service_block(name: str) -> str:
    """The text of `service("<name>", { ... });` in railway.ts."""
    text = IAC.read_text()
    match = re.search(rf'service\("{name}", \{{\n(.*?)\n  \}}\);', text, re.DOTALL)
    assert match, f"no service({name!r}) in {IAC}"
    return match.group(1)


def setting(block: str, key: str) -> str | None:
    """The value of a top-level `key: <value>,` line of a service block, unquoted."""
    match = re.search(rf"^    {key}: (.+),$", block, re.MULTILINE)
    if not match:
        return None
    value = match.group(1)
    return value[1:-1] if value[:1] == '"' and value[-1:] == '"' else value


def backup_script() -> str:
    """The backup service's start command: the `String.raw` template `backupScript`."""
    match = re.search(r"const backupScript = String\.raw`(.*?)`;", IAC.read_text(), re.DOTALL)
    assert match, "no backupScript template in railway.ts"
    return match.group(1)


def parses_as_cli(command: str) -> bool:
    """`readablestem <args>` is a command the argument parser accepts."""
    words = shlex.split(command)
    assert words[0] == "readablestem", command
    build_parser().parse_args(words[1:])  # exits (SystemExit) on an unknown command
    return True


def test_the_project_has_the_four_services_and_no_literal_secrets():
    text = IAC.read_text()
    for name in ("web", "cron", "backup"):
        service_block(name)
    assert 'postgres("Postgres"' in text
    assert 'project("readablestem"' in text
    # Production's variables hold secrets: every one stays out of the repository.
    assert "preserve()" in text
    assert not re.search(r'(KEY|SECRET|TOKEN|PASSWORD|URL)\w*: "', text)


def test_healthcheck_path_is_a_route_that_answers_get():
    path = setting(service_block("web"), "healthcheck")
    get_routes = {
        route.path for route in pages_router.routes if "GET" in getattr(route, "methods", set())
    }
    assert path in get_routes
    # Railway's deploy check needs the database only: a worker or provider problem (/readyz)
    # must not stop a deploy that would otherwise go out.
    assert path == "/healthz"
    assert int(setting(service_block("web"), "healthcheckTimeout") or 0) >= 60
