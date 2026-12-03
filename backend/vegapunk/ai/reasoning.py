"""Thinking and effort: what a model lets Vegapunk change, measured, and the request fields
that change it.

Providers name the control differently and ignore fields they don't know, so nothing is
assumed from a model's name: `measure` asks the model a fixed question with each known
request shape and keeps the one that measurably changes its reasoning. `request_fields` then
sends only that shape. Every field comes from the fixed shapes below; nothing typed by the
administrator or written by a model is ever sent as a field.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from logpose import (
    AuthError,
    CompletionDone,
    CompletionRequest,
    Message,
    ProviderError,
    ProviderTextDelta,
    ProviderThinkingDelta,
    TextBlock,
)

Switch = Literal["thinking", "template"]
Thinking = Literal["on", "off"]
Effort = Literal["low", "medium", "high"]
SWITCHES: tuple[Switch, ...] = ("thinking", "template")
THINKING: tuple[Thinking, ...] = ("on", "off")
EFFORTS: tuple[Effort, ...] = ("low", "medium", "high")

QUESTION = (
    "A container restarts every 20 seconds with exit code 1. Give one likely cause in one sentence."
)
MAX_TOKENS = 400
REQUEST_TIMEOUT = 90.0  # seconds; a local model thinking can take about 50 s
PROBE_TIMEOUT = 480.0  # seconds, the whole probe
MAX_REQUESTS = 5
# Refused because of the request's shape: the field is not supported. Anything else
# (a rate limit, a timeout, a server error) says nothing about the field.
REFUSED = frozenset({400, 422})
# Hidden reasoning: at least this many output tokens, and more than the visible answer
# could account for (about four characters a token).
HIDDEN_MIN_TOKENS = 100


def switch_fields(switch: Switch, on: bool) -> dict[str, Any]:
    if switch == "thinking":
        return {"thinking": {"type": "enabled" if on else "disabled"}}
    return {"chat_template_kwargs": {"enable_thinking": on}}


def effort_fields(effort: Effort) -> dict[str, Any]:
    return {"reasoning_effort": effort}


@dataclass(frozen=True)
class Capabilities:
    """What a model was measured to support."""

    switch: Switch | None  # the request shape that turns its thinking on and off
    effort: bool  # whether `reasoning_effort` changes how much it reasons
    reasoned: bool  # whether it reasoned with no field at all


def request_fields(
    caps: Capabilities | None,
    thinking: Thinking | None,
    effort: Effort | None,
    *,
    title: bool = False,
) -> dict[str, Any]:
    """The extra request fields for a run: only shapes the measurement found, so a setting
    the model wasn't measured for sends nothing. `title`: a conversation title, which never
    needs to think."""
    if caps is None:
        return {}
    if title:
        if caps.switch:
            return switch_fields(caps.switch, False)
        return effort_fields("low") if caps.effort and caps.reasoned else {}
    if thinking == "off":
        return switch_fields(caps.switch, False) if caps.switch else {}
    fields: dict[str, Any] = {}
    on = thinking == "on" and caps.switch is not None
    if on:
        fields |= switch_fields(caps.switch, True)  # type: ignore[arg-type]
    # Effort was measured with thinking on: by default when the model reasons on its own,
    # else together with the switch's on.
    if effort and caps.effort and (caps.reasoned or on):
        fields |= effort_fields(effort)
    return fields


def describe(fields: dict[str, Any]) -> tuple[Thinking | None, Effort | None]:
    """What a run's fields ask for, for its record: (thinking, effort), each None when that
    part is left to the model."""
    thinking: Thinking | None = None
    if "thinking" in fields:
        thinking = "on" if fields["thinking"].get("type") == "enabled" else "off"
    elif "chat_template_kwargs" in fields:
        thinking = "on" if fields["chat_template_kwargs"].get("enable_thinking") else "off"
    return thinking, fields.get("reasoning_effort")


def refused(status_code: int | None, fields: dict[str, Any]) -> bool:
    """Whether a run's provider error was most likely a refusal of its thinking fields."""
    return bool(fields) and status_code in REFUSED


REFUSED_TEXT = (
    "Your AI provider refused the thinking setting for {model}. Test connection again, "
    "or set Thinking and Effort to Model default. ({detail})"
)


class ProbeStopped(Exception):
    """The probe could not finish: the reason is safe to show (no key)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Sample:
    reasoned: bool
    amount: int  # reasoning, in tokens or an estimate of them


def judge(
    thinking_chars: int, text_chars: int, output_tokens: int, reasoning_tokens: int
) -> Sample:
    """Whether one reply reasoned, and how much."""
    visible = text_chars // 4
    hidden = output_tokens >= HIDDEN_MIN_TOKENS and output_tokens >= 4 * max(visible, 1)
    reasoned = thinking_chars > 0 or reasoning_tokens > 0 or hidden
    if reasoning_tokens > 0:
        amount = reasoning_tokens
    elif thinking_chars > 0:
        amount = max(thinking_chars // 4, 1)
    else:
        amount = max(output_tokens - visible, 0) if hidden else 0
    return Sample(reasoned, amount)


# How much more one reply must reason than another to count as a real difference: one sample
# each varies from run to run (measured: about 1.2x for a model ignoring the field).
EFFORT_MARGIN = 2
# A switch's off may leave a token-sized thought (measured: GLM 5.3 Flash on Z.ai still
# writes "Simple." with thinking disabled, 10 against 180), so off counts when the reasoning
# falls clearly, not only when it stops.
SWITCH_MARGIN = 3


def clearly_more(low: Sample, high: Sample, margin: int = EFFORT_MARGIN) -> bool:
    """Whether `high` reasoned clearly more than `low`."""
    if not high.reasoned:
        return False
    return not low.reasoned or high.amount >= margin * max(low.amount, 1)


def switched(baseline: Sample, sample: Sample) -> bool:
    """Whether a switch shape turned the model's thinking the other way."""
    if baseline.reasoned:
        return clearly_more(sample, baseline, SWITCH_MARGIN)  # off: clearly less
    return sample.reasoned  # on: it reasons where it didn't


async def ask(provider: Any, model: str, fields: dict[str, Any]) -> Sample | None:
    """One probe request. None: refused for its shape (400 or 422). Raises ProbeStopped for
    anything that says nothing about the field."""
    req = CompletionRequest(
        messages=[Message(role="user", content=[TextBlock(text=QUESTION)])],
        model=model,
        max_tokens=MAX_TOKENS,
        extra=dict(fields),
    )
    thinking = text = 0
    usage = None

    async def run() -> None:
        nonlocal thinking, text, usage
        async for event in provider.stream(req):
            if isinstance(event, ProviderThinkingDelta):
                thinking += len(event.text)
            elif isinstance(event, ProviderTextDelta):
                text += len(event.text)
            elif isinstance(event, CompletionDone):
                usage = event.usage

    try:
        await asyncio.wait_for(run(), REQUEST_TIMEOUT)
    except AuthError as exc:
        raise ProbeStopped("the server rejected the API key") from exc
    except TimeoutError as exc:
        raise ProbeStopped(f"a request took longer than {int(REQUEST_TIMEOUT)} seconds") from exc
    except ProviderError as exc:
        if fields and exc.status_code in REFUSED:
            return None
        if exc.status_code == 429:
            raise ProbeStopped("the server is rate limiting requests; try again later") from exc
        if exc.status_code is None:
            raise ProbeStopped("couldn't reach the server") from exc
        raise ProbeStopped(f"the server answered with status {exc.status_code}") from exc
    out = usage.output_tokens if usage else 0
    reasoning = usage.reasoning_tokens if usage else 0
    return judge(thinking, text, out, reasoning)


async def measure(
    provider: Any,
    model: str,
    *,
    on_request: Callable[[int], None] | None = None,
) -> Capabilities:
    """Measure what `model` supports, in at most MAX_REQUESTS requests, one at a time.
    Raises ProbeStopped when it cannot tell (the baseline failed, a rate limit, a timeout)."""
    count = 0

    async def probe(fields: dict[str, Any]) -> Sample | None:
        nonlocal count
        count += 1
        if on_request is not None:
            on_request(count)
        return await ask(provider, model, fields)

    baseline = await probe({})
    assert baseline is not None  # a request with no field is never "refused for its shape"
    switch: Switch | None = None
    for shape in SWITCHES:
        sample = await probe(switch_fields(shape, not baseline.reasoned))
        if sample is None:
            continue
        if switched(baseline, sample):
            switch = shape
            break
    # Effort needs thinking on: as it is by default, or through the switch.
    if baseline.reasoned or switch is not None:
        on = {} if baseline.reasoned else switch_fields(switch, True)  # type: ignore[arg-type]
        low = await probe(on | effort_fields("low"))
        high = await probe(on | effort_fields("high")) if low is not None else None
        effort = low is not None and high is not None and clearly_more(low, high)
    else:
        effort = False
    return Capabilities(switch=switch, effort=effort, reasoned=baseline.reasoned)
