# ADR 0002: Models for the vision steps

| Field | Value |
|---|---|
| Status | **Accepted** (Harish, 2026-10-07); since 2026-12-22 the default is the Claude pair production uses (see the updates below) |
| Date | 2026-10-07 |
| Decider | Harish |

## Decision

- Provider: **OpenAI**, Responses API, structured outputs (`responses.parse` with a
  Pydantic schema), Python SDK `openai>=3.26`.
- Models: **`gpt-6.1-sol`** (main) and **`gpt-6-luna`** (cheap). Each is the other's
  fallback when a call fails (timeout, API error, refusal, invalid output).
- Routing: simple inline equations started on `gpt-6-luna`; display equations, figures, and
  any cheap-model result below the auto-accept confidence or failing a check escalated to
  `gpt-6.1-sol`. Since 2026-12-05 the main model reads every equation, figure, table and image
  page first and the cheap model is the fallback and a second reader ([ADR
  0012](0012-earned-marks.md) point 6).
- Prices checked 2026-10-07 on developers.openai.com/api/docs/pricing (USD per 1M tokens):

  | Model | Input | Cached input | Output |
  |---|---|---|---|
  | gpt-6.1-sol | 2.00 | 0.10 | 10.00 |
  | gpt-6-luna | 0.10 | 0.01 | 0.50 |

- Data handling: OpenAI API inputs are not used for training by default. Private test
  runs on `private-inputs/` keep tracing off.

**Update (2026-10-29).** The default in code is still `MODEL_PROVIDER=openai` with the pair
above (until 2026-12-22, see below), but production runs `MODEL_PROVIDER=anthropic`: `claude-opus-5-5` (main) and
`claude-haiku-5-5` (cheap), each the other's fallback, with their own spend-limit defaults
(`PROVIDER_LIMIT_DEFAULTS` in `config.py`). The decision above is kept as written; the OpenAI
path still works as an alternative.

**Update (2026-11-04).** Unchanged: production runs `MODEL_PROVIDER=anthropic`. The Claude prices the app uses are in `models/pricing.py` (claude-opus-5-5 $4 / $20 per million tokens, claude-haiku-5-5 $0.10 / $0.50); the OpenAI table above is the 2026-10-07 reading and was not re-checked.

**Update (2026-12-22).** The code's default is now `MODEL_PROVIDER=anthropic` too, so a checkout runs
what production runs; the OpenAI path stays an alternative.

**Update (2026-12-28).** The OpenAI route is removed. It ran without the page reader, at an accuracy
nobody had measured. `MODEL_PROVIDER=openai` refuses to start; results stored by it still open.

## Smoke test (2026-10-07)

One rendered equation (`v = d / t = 12 m / 4 s`), both models, structured output:

| Model | Latency | Input tokens | Output tokens | Result |
|---|---|---|---|---|
| gpt-6-luna | 3.75 s | 213 | 82 (42 reasoning) | correct LaTeX, confidence 0.99 |
| gpt-6.1-sol | 3.29 s | 213 | 41 | correct LaTeX, confidence 0.99 |

## Consequences

Drafted from what the repository shows; the author confirms or edits.

- **Easier.** One provider and one SDK. Structured outputs make every answer pass a schema
  before any check sees it. Because each model is the other's fallback, one model failing
  does not stop a conversion. Run costs are small: `docs/eval.md` records $0.0017 per
  equation and $0.0034 per PDF page on the sample.
- **Harder.** The product depends on one provider's availability, prices and model names;
  the price table above is dated 2026-10-07 and must be re-checked. Model answers are not
  deterministic, so two runs on the same input can differ (the eval reports give
  confidence intervals for this reason). Document images and the text around them are
  sent to that provider, which the privacy page has to say.
- **When to revisit.** A price change, a model being retired, or a drop in the eval
  gate's numbers after a model or prompt change (`readablestem eval gate`, removed in December 2026).

**Update (2026-12-22, the 5.6 models).** The owner's decision: the app uses only the 5.6 models.
`claude-opus-5-6` is the main model; `claude-sonnet-5-6` is the page reader and the cheap role
(page order, and the second try when the main model fails), where `claude-haiku-5-5` was, because
there is no Haiku 5.6. Prices per token are those of the 5.5 pair; the cheap role costs 20 times
what it did. The settings refuse a 5.5 model in any role; their prices stay so that older documents
and recordings can be costed. Anthropic's server-side `fallbacks` was removed with them, because it
answers a declined request with an earlier model: a refusal now goes once to the other 5.6 model.
