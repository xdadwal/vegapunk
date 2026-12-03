import asyncio

import pytest
from logpose import (
    AuthError,
    CompletionDone,
    Message,
    ProviderError,
    ProviderTextDelta,
    ProviderThinkingDelta,
    TextBlock,
    Usage,
)

from vegapunk.ai import reasoning
from vegapunk.ai.reasoning import Capabilities, ProbeStopped, judge, measure, request_fields


def reply(thinking=0, text=40, out=None, reasoning_tokens=0):
    """A scripted reply: thinking and text in characters; output tokens default to both / 4."""
    return {
        "thinking": thinking,
        "text": text,
        "out": out if out is not None else (thinking + text) // 4,
        "reasoning": reasoning_tokens,
    }


class Scripted:
    """A provider whose reply depends on the request's extra fields."""

    def __init__(self, answer):
        self.answer = answer
        self.sent: list[dict] = []

    async def stream(self, req):
        self.sent.append(dict(req.extra))
        result = self.answer(req.extra)
        if isinstance(result, BaseException):
            raise result
        if result["thinking"]:
            yield ProviderThinkingDelta(text="t" * result["thinking"])
        yield ProviderTextDelta(text="a" * result["text"])
        yield CompletionDone(
            message=Message(role="assistant", content=[TextBlock(text="a")]),
            stop_reason="end_turn",
            usage=Usage(output_tokens=result["out"], reasoning_tokens=result["reasoning"]),
        )


def refused(status=400):
    return ProviderError("unknown field", status_code=status)


def run(provider, **kw):
    return asyncio.run(measure(provider, "m", **kw))


def thinks_unless(off_shape):
    """Reasons by default; the given switch shape (and only it) turns it off; effort ignored."""

    def answer(extra):
        if off_shape == "thinking" and extra.get("thinking") == {"type": "disabled"}:
            return reply()
        off = {"enable_thinking": False}
        if off_shape == "template" and extra.get("chat_template_kwargs") == off:
            return reply()
        if "thinking" in extra and off_shape != "thinking":
            return refused()
        return reply(thinking=1200)

    return answer


def test_switch_thinking_found_and_template_not_tried():
    p = Scripted(thinks_unless("thinking"))
    caps = run(p)
    assert caps == Capabilities(switch="thinking", effort=False, reasoned=True)
    assert not any("chat_template_kwargs" in s for s in p.sent)


def test_an_off_that_leaves_a_token_sized_thought_still_counts():
    """GLM 5.3 Flash on Z.ai, measured: disabled still writes "Simple." (10 against 180)."""

    def answer(extra):
        if extra.get("thinking") == {"type": "disabled"}:
            return reply(thinking=40)
        return reply(thinking=720)

    assert run(Scripted(answer)).switch == "thinking"


def test_an_off_that_only_trims_the_reasoning_is_not_a_switch():
    def answer(extra):
        if "thinking" in extra or "chat_template_kwargs" in extra:
            return reply(thinking=500)  # 1.4x less: noise, not a switch
        return reply(thinking=700)

    assert run(Scripted(answer)).switch is None


def test_switch_template_after_thinking_refused():
    p = Scripted(thinks_unless("template"))
    caps = run(p)
    assert caps.switch == "template" and caps.reasoned
    assert p.sent[1] == {"thinking": {"type": "disabled"}}


def test_no_reasoning_by_default_switch_on_found():
    def answer(extra):
        on = extra.get("chat_template_kwargs") == {"enable_thinking": True}
        if on and extra.get("reasoning_effort") == "low":
            return reply()
        return reply(thinking=1500) if on else reply()

    p = Scripted(answer)
    caps = run(p)
    assert caps == Capabilities(switch="template", effort=True, reasoned=False)
    # effort was measured together with the switch's on
    on = {"chat_template_kwargs": {"enable_thinking": True}}
    assert p.sent[-2] == on | {"reasoning_effort": "low"}


def test_ignores_everything():
    p = Scripted(lambda extra: reply(thinking=800))
    caps = run(p)
    assert caps == Capabilities(switch=None, effort=False, reasoned=True)
    assert len(p.sent) == 5


def test_plain_model_ignoring_everything_uses_three_requests():
    p = Scripted(lambda extra: reply())
    caps = run(p)
    assert caps == Capabilities(switch=None, effort=False, reasoned=False)
    assert len(p.sent) == 3  # baseline and the two switch shapes; no effort without thinking


def test_hidden_reasoning_counts_from_output_tokens():
    def answer(extra):
        if extra.get("thinking") == {"type": "disabled"}:
            return reply(text=120, out=30)
        return reply(text=120, out=350)  # nothing visible but far more tokens than the answer

    caps = run(Scripted(answer))
    assert caps.reasoned and caps.switch == "thinking"


def test_effort_needs_a_clear_margin():
    def answer(level_amounts):
        def inner(extra):
            if "thinking" in extra or "chat_template_kwargs" in extra:
                return refused()
            level = extra.get("reasoning_effort")
            return reply(thinking=level_amounts.get(level, 1000))

        return inner

    assert run(Scripted(answer({"low": 1000, "high": 2400}))).effort
    assert not run(Scripted(answer({"low": 1600, "high": 1400}))).effort  # gemma4, streamed
    assert not run(Scripted(answer({"low": 1000, "high": 1500}))).effort  # noise
    assert run(Scripted(answer({"low": 0, "high": 300}))).effort


def test_reasoning_tokens_count_without_text():
    def answer(extra):
        if "thinking" in extra or "chat_template_kwargs" in extra:
            return refused()
        tokens = {"low": 50, "high": 900}.get(extra.get("reasoning_effort"), 300)
        return reply(out=tokens + 10, reasoning_tokens=tokens)

    caps = run(Scripted(answer))
    assert caps == Capabilities(switch=None, effort=True, reasoned=True)


def test_effort_refused_is_unsupported():
    def answer(extra):
        if "reasoning_effort" in extra or "thinking" in extra:
            return refused(422)
        if "chat_template_kwargs" in extra:
            return reply()
        return reply(thinking=900)

    p = Scripted(answer)
    caps = run(p)
    assert caps == Capabilities(switch="template", effort=False, reasoned=True)
    assert len(p.sent) == 4  # high is not tried once low is refused


@pytest.mark.parametrize(
    "error, text",
    [
        (ProviderError("slow down", status_code=429), "rate limiting"),
        (ProviderError("busy", status_code=503), "status 503"),
        (ProviderError("timeout", status_code=408), "status 408"),
        (ProviderError("no route", status_code=None), "couldn't reach"),
        (AuthError("bad key"), "rejected the API key"),
    ],
)
def test_errors_that_say_nothing_about_the_field_stop_the_probe(error, text):
    def answer(extra):
        return error if extra else reply(thinking=500)

    with pytest.raises(ProbeStopped, match=text):
        run(Scripted(answer))


def test_failed_baseline_stops_even_on_400():
    with pytest.raises(ProbeStopped, match="status 404"):
        run(Scripted(lambda extra: ProviderError("no such model", status_code=404)))
    with pytest.raises(ProbeStopped, match="status 400"):
        run(Scripted(lambda extra: refused()))


def test_timeout_stops(monkeypatch):
    monkeypatch.setattr(reasoning, "REQUEST_TIMEOUT", 0.01)

    class Slow:
        async def stream(self, req):
            await asyncio.sleep(1)
            yield ProviderTextDelta(text="x")

    with pytest.raises(ProbeStopped, match="longer than"):
        run(Slow())


def test_on_request_counts():
    seen = []
    run(Scripted(lambda extra: reply(thinking=800)), on_request=seen.append)
    assert seen == [1, 2, 3, 4, 5]


def test_probe_sends_fixed_question_and_cap():
    class Capture(Scripted):
        async def stream(self, req):
            self.req = req
            async for event in super().stream(req):
                yield event

    p = Capture(lambda extra: reply())
    run(p)
    assert p.req.max_tokens == reasoning.MAX_TOKENS
    assert p.req.messages[0].content[0].text == reasoning.QUESTION


def test_judge():
    assert judge(0, 140, 27, 0).reasoned is False
    assert judge(10, 140, 30, 0).reasoned
    assert judge(0, 140, 30, 5).amount == 5
    assert judge(0, 1600, 400, 0).reasoned is False  # a long answer is not hidden reasoning


THINK = Capabilities(switch="thinking", effort=False, reasoned=True)
TEMPLATE_EFFORT = Capabilities(switch="template", effort=True, reasoned=False)
EFFORT_ONLY = Capabilities(switch=None, effort=True, reasoned=True)
NOTHING = Capabilities(switch=None, effort=False, reasoned=True)


@pytest.mark.parametrize(
    "caps, thinking, effort, expected",
    [
        (None, "on", "high", {}),
        (NOTHING, "off", "high", {}),
        (THINK, None, None, {}),
        (THINK, "off", None, {"thinking": {"type": "disabled"}}),
        (THINK, "on", "high", {"thinking": {"type": "enabled"}}),  # effort not measured
        (EFFORT_ONLY, None, "high", {"reasoning_effort": "high"}),
        (EFFORT_ONLY, "off", "high", {}),  # no switch: off can't be sent, and effort is not
        (EFFORT_ONLY, "on", "low", {"reasoning_effort": "low"}),
        (TEMPLATE_EFFORT, None, "high", {}),  # effort needs thinking on for this model
        (
            TEMPLATE_EFFORT,
            "on",
            "medium",
            {"chat_template_kwargs": {"enable_thinking": True}, "reasoning_effort": "medium"},
        ),
        (TEMPLATE_EFFORT, "off", "high", {"chat_template_kwargs": {"enable_thinking": False}}),
    ],
)
def test_request_fields(caps, thinking, effort, expected):
    assert request_fields(caps, thinking, effort) == expected


def test_title_fields():
    assert request_fields(THINK, "on", None, title=True) == {"thinking": {"type": "disabled"}}
    assert request_fields(EFFORT_ONLY, None, "high", title=True) == {"reasoning_effort": "low"}
    assert request_fields(NOTHING, None, None, title=True) == {}
    assert request_fields(None, None, None, title=True) == {}


def test_describe():
    assert reasoning.describe({}) == (None, None)
    assert reasoning.describe({"thinking": {"type": "enabled"}}) == ("on", None)
    assert reasoning.describe({"thinking": {"type": "disabled"}}) == ("off", None)
    off = {"chat_template_kwargs": {"enable_thinking": False}}
    assert reasoning.describe(off | {"reasoning_effort": "low"}) == ("off", "low")
    assert reasoning.describe({"reasoning_effort": "high"}) == (None, "high")


def test_refused():
    assert reasoning.refused(400, {"reasoning_effort": "low"})
    assert reasoning.refused(422, {"reasoning_effort": "low"})
    assert not reasoning.refused(400, {})
    assert not reasoning.refused(500, {"reasoning_effort": "low"})
