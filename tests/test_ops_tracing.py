"""observability.tracing: only allowlisted, content-free attributes leave the process.

The Langfuse tests run the real SDK (the optional `tracing` extra) with an in-memory span
exporter in place of the network one, so they check exactly what would be sent.
"""

from __future__ import annotations

import json
import uuid

import pytest
from structlog.testing import capture_logs

from readablestem.config import Settings
from readablestem.observability import tracing
from readablestem.observability.tracing import (
    LangfuseTracer,
    safe_attributes,
)

SENTINEL = "quokka"
LATEX = rf"\frac{{{SENTINEL}}}{{2}}"


def settings(**kw) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg]


def enabled(**kw) -> Settings:
    return settings(
        tracing_enabled=True,
        langfuse_public_key=f"pk-lf-test-{uuid.uuid4().hex}",  # one SDK singleton per test
        langfuse_secret_key="sk-lf-test",
        langfuse_host="http://127.0.0.1:9",  # never contacted: the exporter is replaced
        **kw,
    )


# --------------------------------------------------------------------------- masking


def test_safe_attributes_keeps_allowlisted_plain_values_only():
    attrs = {
        "job_id": "3f2a9c",
        "element_id": "p3-e12",
        "model": "gpt-6.1-sol",
        "prompt_version": "equation-1a2b3c4d",
        "input_tokens": 812,
        "cost_usd": 0.0042,
        "is_fallback": False,
        "status": "needs_review",
        # not allowlisted
        "latex": LATEX,
        "text": SENTINEL,
        "filename": "notes.pdf",
        # allowlisted keys with values that are not codes
        "reason": f"the model said {SENTINEL}",
        "outcome": LATEX,
        "latency_ms": float("nan"),
        "page": object(),
    }
    assert safe_attributes(attrs) == {
        "job_id": "3f2a9c",
        "element_id": "p3-e12",
        "model": "gpt-6.1-sol",
        "prompt_version": "equation-1a2b3c4d",
        "input_tokens": 812,
        "cost_usd": 0.0042,
        "is_fallback": False,
        "status": "needs_review",
    }


# --------------------------------------------------------------------------- factory


def test_a_broken_tracer_never_breaks_the_traced_code():
    class Broken:
        def start_as_current_observation(self, **_kw):
            raise RuntimeError("exporter down")

        def flush(self):
            raise RuntimeError("exporter down")

    tracer = LangfuseTracer(Broken())  # type: ignore[arg-type]
    with capture_logs() as logs, tracer.span("convert", job_id="j1") as span:
        span.set(outcome="ok")
        ran = True
    tracer.flush()
    assert ran
    assert {e["stage"] for e in logs} == {"start"}


# --------------------------------------------------------------------------- Langfuse


@pytest.fixture
def exported():
    """A LangfuseTracer whose spans land in memory. Yields (tracer, client, read)."""
    pytest.importorskip("langfuse")
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    client = tracing.build_langfuse_client(enabled(), span_exporter=exporter)

    def read():
        client.flush()
        return exporter.get_finished_spans()

    yield LangfuseTracer(client), client, read
    client.shutdown()


def dump(spans) -> str:
    """Everything a span would carry over the wire, as one string."""
    return json.dumps(
        [
            {
                "name": s.name,
                "attributes": dict(s.attributes or {}),
                "events": [[e.name, dict(e.attributes or {})] for e in s.events],
                "status": s.status.description,
            }
            for s in spans
        ],
        default=str,
    )


def test_exceptions_are_recorded_by_type_without_the_message(exported):
    tracer, _client, read = exported
    with pytest.raises(ValueError), tracer.span("figure", element_id="p1-e3"):
        raise ValueError(f"model returned {LATEX}")
    (span,) = read()
    attrs = dict(span.attributes or {})
    assert attrs["langfuse.observation.level"] == "ERROR"
    assert attrs["langfuse.observation.metadata.error_type"] == "ValueError"
    assert not span.events  # OpenTelemetry's exception event would hold the message
    assert SENTINEL not in dump([span])
