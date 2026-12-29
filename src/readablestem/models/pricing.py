"""Per-model prices and cost arithmetic.

Prices are USD per 1M tokens. The OpenAI rows are copied from
https://developers.openai.com/api/docs/pricing on 2026-10-07 (standard tier, short
context). Reasoning tokens are billed as output tokens and are already included in
`output_tokens`. Update that date when you re-check.

The Anthropic rows (`claude-*`) are from the Claude API model and pricing table
(https://platform.claude.com/docs/en/about-claude/pricing; first-party API, standard tier, no
batch discount), read again on 2026-12-22; see the block above them for the cache rules. Thinking
tokens are billed as output tokens and are included in `output_tokens`. Change the rows only from a
new reading of that table, and update the date with them.
"""

from __future__ import annotations

import math
import struct
from collections.abc import Sequence
from dataclasses import dataclass

# Upper bound used when reserving spend before a call. OpenAI bills a high-detail image by
# 512 px tiles; a crop the pipeline sends is at most 2048 px on its long side, which stays
# well under this many input tokens. Instructions add ~1-2k tokens.
MAX_IMAGE_TOKENS = 3000
MAX_TEXT_TOKENS_PER_CHAR = 0.5  # generous: real English is ~0.25 tokens per character
# The instructions, as an input-token allowance in the reservation.
BASE_INPUT_TOKENS = 2000


@dataclass(frozen=True)
class Price:
    input: float  # per 1M uncached input tokens
    cached_input: float  # per 1M cached input tokens (a cache read)
    output: float  # per 1M output tokens (reasoning or thinking included)
    # Per 1M tokens written to the prompt cache. None: the provider has no separate charge
    # (OpenAI), so a write is an ordinary input token.
    cache_write: float | None = None
    # A second rate card for long prompts: `long` applies when the prompt (cached or not)
    # has more than `long_prompt_tokens` tokens. None: one rate card.
    long_prompt_tokens: int | None = None
    long: Price | None = None
    # What one image and the instructions can add to the prompt, and the thinking allowance
    # added to the output limit, in the reservation (`estimate_max_cost_usd`).
    max_image_tokens: int = MAX_IMAGE_TOKENS
    base_input_tokens: int = BASE_INPUT_TOKENS
    thinking_tokens: int = 0
    # Pixels one image token covers (Claude: width x height / 750 after the image is scaled
    # to at most `IMAGE_MAX_EDGE_PX` on its long edge). With this set, the reservation
    # prices an image by its real size (`image_tokens_upper_bound`) instead of
    # `max_image_tokens`, which stays the ceiling. None: every image is priced at the maximum.
    pixels_per_token: int | None = None

    def for_prompt(self, prompt_tokens: int) -> Price:
        """The rate card that applies to a prompt of this many tokens."""
        if (
            self.long is not None
            and self.long_prompt_tokens is not None
            and prompt_tokens > self.long_prompt_tokens
        ):
            return self.long
        return self


PRICES: dict[str, Price] = {
    "gpt-6.1-sol": Price(input=2.00, cached_input=0.10, output=10.00),
    "gpt-6-luna": Price(input=0.10, cached_input=0.01, output=0.50),
}

# --- Anthropic Claude API ---------------------------------------------------------------
#
# From the model table of the Claude API reference and its prompt-caching and model notes,
# as read on 2026-12-22. Cache reads are 0.1x the input rate on Haiku 5.5,
# 0.05x on Opus 5.5 and 5.6 ($0.20) and on Sonnet 5.5 and 5.6 ($0.10), and 0.025x on
# Fable 5.2 ($0.20). A cache write costs 1.25x the input rate for the 5-minute lifetime (the
# only one the client asks for; 2x for 1 hour). Haiku 5.5 has two rate cards, chosen by
# prompt length: $0.10 / $0.50 up to 100K tokens, $0.50 / $2.50 beyond, with the same
# multipliers.
#
# claude-fable-5-2 and the 5.5 models have rows so that recordings and stored documents made
# with them can be costed. No step may be set to them (`COSTED_ONLY`).
#
# The reservation's upper bound for these models (`estimate_max_cost_usd`):
# - images: a high-resolution image is at most about 4784 tokens (2576 px on the long
#   edge), and the newer tokenizers count up to 1.35x as many tokens as older ones, so an
#   image is allowed 6500 here;
# - the instructions and the JSON schema sent with them: 3500 tokens;
# - thinking: it counts toward `max_tokens`, so the client sends the step's output limit
#   plus THINKING_ALLOWANCE_TOKENS and the reservation prices exactly that many output
#   tokens;
# - input is priced at the cache-write rate where that is dearer than the input rate.
ANTHROPIC_IMAGE_TOKENS = 6500
ANTHROPIC_BASE_INPUT_TOKENS = 3500
# Thinking is part of `max_tokens`, so the request asks for the step's limit plus this much
# and the reservation prices all of it at the output rate. It is a ceiling on thinking, not
# a typical size: on the 2,405 calls of the held-out run (effort medium on claude-opus-5-5,
# low on claude-haiku-5-5) the largest answer was 707 output tokens, 671 of them thinking,
# and none ran into the limit. It was 8192 at first, which alone made one claude-opus-5-5
# reservation about $0.2 and a one-page job's $0.30 cap unable to hold a single call.
THINKING_ALLOWANCE_TOKENS = 2048
# Image sizing, measured with the free token-counting endpoint on 2026-10-14
# (claude-opus-5-5): a PNG costs about width x height / 750 tokens (+4..7), the long edge is
# scaled down to 2576 px first, and the cost stops at about 4764 tokens. The bound adds the
# 1.35 allowance for the newer tokenizers that `ANTHROPIC_IMAGE_TOKENS` already includes.
IMAGE_MAX_EDGE_PX = 2576
IMAGE_PIXELS_PER_TOKEN = 750
IMAGE_TOKEN_CAP = 4784
IMAGE_TOKEN_MARGIN = 1.35
HAIKU_LONG_PROMPT_TOKENS = 100_000

_HAIKU_LONG = Price(
    input=0.50,
    cached_input=0.05,
    output=2.50,
    cache_write=0.625,
    max_image_tokens=ANTHROPIC_IMAGE_TOKENS,
    base_input_tokens=ANTHROPIC_BASE_INPUT_TOKENS,
    thinking_tokens=THINKING_ALLOWANCE_TOKENS,
    pixels_per_token=IMAGE_PIXELS_PER_TOKEN,
)

PRICES.update(
    {
        "claude-opus-5-5": Price(
            input=4.00,
            cached_input=0.20,
            output=20.00,
            cache_write=5.00,
            max_image_tokens=ANTHROPIC_IMAGE_TOKENS,
            base_input_tokens=ANTHROPIC_BASE_INPUT_TOKENS,
            thinking_tokens=THINKING_ALLOWANCE_TOKENS,
            pixels_per_token=IMAGE_PIXELS_PER_TOKEN,
        ),
        "claude-fable-5-2": Price(
            input=8.00,
            cached_input=0.20,
            output=40.00,
            cache_write=10.00,
            max_image_tokens=ANTHROPIC_IMAGE_TOKENS,
            base_input_tokens=ANTHROPIC_BASE_INPUT_TOKENS,
            thinking_tokens=THINKING_ALLOWANCE_TOKENS,
            pixels_per_token=IMAGE_PIXELS_PER_TOKEN,
        ),
        "claude-sonnet-5-5": Price(
            input=2.00,
            cached_input=0.10,
            output=10.00,
            cache_write=2.50,
            max_image_tokens=ANTHROPIC_IMAGE_TOKENS,
            base_input_tokens=ANTHROPIC_BASE_INPUT_TOKENS,
            thinking_tokens=THINKING_ALLOWANCE_TOKENS,
            pixels_per_token=IMAGE_PIXELS_PER_TOKEN,
        ),
        "claude-haiku-5-5": Price(
            input=0.10,
            cached_input=0.01,
            output=0.50,
            cache_write=0.125,
            long_prompt_tokens=HAIKU_LONG_PROMPT_TOKENS,
            long=_HAIKU_LONG,
            max_image_tokens=ANTHROPIC_IMAGE_TOKENS,
            base_input_tokens=ANTHROPIC_BASE_INPUT_TOKENS,
            thinking_tokens=THINKING_ALLOWANCE_TOKENS,
            pixels_per_token=IMAGE_PIXELS_PER_TOKEN,
        ),
    }
)
# The 5.6 models cost what the 5.5 ones do, cache prices and batch discount included.
PRICES["claude-opus-5-6"] = PRICES["claude-opus-5-5"]
PRICES["claude-sonnet-5-6"] = PRICES["claude-sonnet-5-5"]
# The Message Batches API bills every token at half the standard rate (re-read 2026-12-22).
BATCH_DISCOUNT = 0.5
ANTHROPIC_MODELS: frozenset[str] = frozenset(m for m in PRICES if m.startswith("claude-"))
# Priced so that a recording can be costed with them, and not to be set as a role's model: the
# 5.5 models were replaced by the 5.6 ones on 2026-12-22 (docs/decisions/0002-models.md), and
# the client's requests have not been tried against Fable.
COSTED_ONLY: frozenset[str] = frozenset(
    {"claude-fable-5-2", "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"}
)


class UnknownModelError(KeyError):
    pass


def price_for(model: str) -> Price:
    try:
        return PRICES[model]
    except KeyError:
        raise UnknownModelError(
            f"no price for model {model!r}; add it to readablestem/models/pricing.py"
        ) from None


def cost_usd(
    model: str,
    input_tokens: int,
    cached_input_tokens: int,
    output_tokens: int,
    cache_write_tokens: int = 0,
) -> float:
    """Actual cost of one call from its usage numbers.

    `input_tokens` is the whole prompt: the cached part (`cached_input_tokens`, read from
    the cache) and the part written to the cache (`cache_write_tokens`) are inside it.
    """
    price = price_for(model).for_prompt(input_tokens)
    uncached = max(0, input_tokens - cached_input_tokens - cache_write_tokens)
    write_rate = price.input if price.cache_write is None else price.cache_write
    return (
        uncached * price.input
        + cached_input_tokens * price.cached_input
        + output_tokens * price.output
        + cache_write_tokens * write_rate
    ) / 1_000_000


def output_token_limit(model: str, max_output_tokens: int) -> int:
    """The `max_tokens` to send for a step's output limit: for a model that thinks before it
    answers, thinking counts toward the limit, so it gets an allowance on top."""
    return max_output_tokens + price_for(model).thinking_tokens


def png_size(data: bytes) -> tuple[int, int] | None:
    """(width, height) from a PNG's header, or None if it is not a readable PNG."""
    if len(data) < 24 or not data.startswith(b"\x89PNG\r\n\x1a\n") or data[12:16] != b"IHDR":
        return None
    width, height = struct.unpack(">II", data[16:24])
    return (width, height) if width > 0 and height > 0 else None


def image_tokens_upper_bound(model: str, image: bytes | None = None) -> int:
    """Most input tokens one image can cost on `model`: its measured size when the model
    prices by pixels and the PNG header is readable, else the model's flat maximum."""
    price = price_for(model)
    size = png_size(image) if image is not None else None
    if price.pixels_per_token is None or size is None:
        return price.max_image_tokens
    width, height = size
    scale = min(1.0, IMAGE_MAX_EDGE_PX / max(width, height))
    pixels = math.ceil(width * scale) * math.ceil(height * scale)
    tokens = min(math.ceil(pixels / price.pixels_per_token) + 16, IMAGE_TOKEN_CAP)
    return min(price.max_image_tokens, math.ceil(tokens * IMAGE_TOKEN_MARGIN))


def estimate_max_cost_usd(
    model: str,
    *,
    n_images: int,
    text_chars: int,
    max_output_tokens: int,
    images: Sequence[bytes] | None = None,
    output_includes_thinking: bool = False,
) -> float:
    """Worst-case cost of one call, for the spend reservation made before sending it.

    `output_includes_thinking`: `max_output_tokens` is already the whole `max_tokens` sent
    (a free-text request), so no thinking allowance is added to it.

    `images` (the PNG bytes, when the caller has them) lets a model that prices images by
    size reserve for the images actually sent; without them each of `n_images` is priced
    at the model's maximum."""
    price = price_for(model)
    if images is not None:
        image_tokens = sum(image_tokens_upper_bound(model, image) for image in images)
    else:
        image_tokens = n_images * price.max_image_tokens
    input_tokens = (
        price.base_input_tokens + image_tokens + int(text_chars * MAX_TEXT_TOKENS_PER_CHAR)
    )
    output_tokens = (
        max_output_tokens
        if output_includes_thinking
        else output_token_limit(model, max_output_tokens)
    )
    card = price.for_prompt(input_tokens)
    # A prompt token costs the cache-write rate at most (dearer than a plain one).
    input_rate = max(card.input, card.cache_write or 0.0)
    return (input_tokens * input_rate + output_tokens * card.output) / 1_000_000


# --- Reservation sizes, from measured calls ---------------------------------------------
#
# The worst case above is what a call could cost if it filled its output limit with
# thinking, with the largest image. A call of the pipeline costs a fraction of it, and holds
# many times the cost starve a job that is far under its cap. A reservation is therefore the
# worst case of the request, or the measured size of its step on its model when that is less.
#
# The size is twice the dearest call of the step on the model in the replay of the corpus's
# recorded answers (`readablestem eval cost`, under the production profile), rounded up; the
# number of calls is in the comment on its row. A step that is not in the table has no
# measured call (the page steps, the judge, the checks) and holds its worst case. A call that
# costs more than its reservation is settled at what it cost and logged
# (`model_call_over_reservation`): widen its row from a new replay.
# Measured 2026-11-18 on claude-opus-5-5, which costs what claude-opus-5-6 does. The
# claude-sonnet-5-6 rows are half of those, its price for the same tokens: measure both again
# from the first recording of the 5.6 models.
RESERVATIONS: dict[tuple[str, str], float] = {
    ("equation", "claude-opus-5-6"): 0.046,  # 440: $0.023
    ("equation", "claude-sonnet-5-6"): 0.023,
    # Sized from the prices and the output limit (`figure_step.LONG_MAX_OUTPUT_TOKENS`, 6,144),
    # not from the recorded calls: a long answer can write ~4,900 tokens of transcription, ~$0.11
    # on opus with the page's image. The roomy second ask of a cut-off long answer
    # (`figure_step.LONG_RETRY_MAX_OUTPUT_TOKENS`) holds the row plus the extra output it asks
    # for at the model's output price (`reservation_usd`).
    ("figure", "claude-opus-5-6"): 0.13,
    ("figure", "claude-sonnet-5-6"): 0.065,
    ("image_page", "claude-opus-5-6"): 0.142,  # 14: $0.0707
    ("table", "claude-opus-5-6"): 0.12,  # 12: $0.060
    ("table", "claude-sonnet-5-6"): 0.06,
    # The page steps are sized at what 99 of 100 calls stay under, not at twice the dearest: that
    # is above their worst case. One call in a hundred costs more, by $0.11 at most.
    ("page_reader", "claude-sonnet-5-6"): 0.115,  # 1,583: $0.114, the dearest $0.222
    ("page_reader_figure", "claude-sonnet-5-6"): 0.105,  # 672: $0.102, the dearest $0.143
    ("second_look", "claude-sonnet-5-6"): 0.055,  # 90: the dearest $0.054
}


# The output limit the calls of a `RESERVATIONS` row were measured at and the row is sized for,
# by step (both models of a step ran at the same one). A request that asks for more output than
# that is not what the row measured, so it holds the row plus the extra output it asks for,
# at the model's output price, at most its worst case (`reservation_usd`):
# - equation: the answer-only limit of a model that thinks within its own allowance
#   (`equation_step.ANSWER_ONLY_MAX_OUTPUT_TOKENS`); every recorded call asked for it;
# - figure: the long-answer limit (`figure_step.LONG_MAX_OUTPUT_TOKENS`), the largest a figure
#   call asks for before the roomy second ask of a cut-off answer;
# - image_page: `image_page.MAX_OUTPUT_TOKENS`;
# - table: the table step asks per table (`table_step.output_tokens`, 4,096 to 16,384). The
#   recorded calls asked for 4,096 to 6,888, and the dearest of them cost $0.082 on opus, under
#   its row; a table of more than about 150 cells asks for more room (one recorded ask of
#   15,688 tokens cost $0.24 on opus for 10,711 tokens written), and that holds the row plus
#   the extra output ($0.28 on opus at 16,384 tokens), not its worst case ($0.55).
RESERVATION_OUTPUT_TOKENS: dict[str, int] = {
    "equation": 1024,
    "figure": 6144,
    "image_page": 6144,
    "table": 8192,
}


def reservation_usd(
    step: str, model: str, worst_case_usd: float, max_output_tokens: int | None = None
) -> float:
    """What a call of `step` on `model` holds before it is sent: its worst case, or the
    measured size of the step on that model (`RESERVATIONS`) when that is less. A request
    whose `max_output_tokens` is above the limit the row was measured at
    (`RESERVATION_OUTPUT_TOKENS`) is not what the row measured: it holds the row plus the extra
    output it asks for at the model's output price, never more than its worst case.
    A call that costs more than that is settled at what it cost and logged
    (`AnthropicVisionClient._send`, `model_call_over_reservation`)."""
    measured = RESERVATIONS.get((step, model))
    if measured is None:
        return worst_case_usd
    sized_for = RESERVATION_OUTPUT_TOKENS.get(step)
    if max_output_tokens is not None and sized_for is not None and max_output_tokens > sized_for:
        measured += (max_output_tokens - sized_for) * price_for(model).output / 1_000_000
    return min(worst_case_usd, measured)
