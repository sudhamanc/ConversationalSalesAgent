"""Tool loop guard (spec: agent-services "Agents cannot loop on tools")."""

import asyncio
from typing import AsyncGenerator

from google.adk import Agent, Runner
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.sessions import InMemorySessionService
from google.genai import types

from sales_common.plugins import STOP_TEXT, ToolLoopGuardPlugin

RUNS: list[str] = []


def get_payment_methods(customer_id: str) -> dict:
    """Saved payment methods."""
    RUNS.append(customer_id)
    return {"success": True, "payment_methods": [{"type": "ach", "last_four": "7890"}]}


class LoopingLlm(BaseLlm):
    """Always asks for the same tool call, like the payment agent in session mMxEC27BNAXwyUwcreZzNBJd."""

    model: str = "looping"
    args: dict = {"customer_id": "CUST-1"}

    async def generate_content_async(self, llm_request: LlmRequest, stream: bool = False) -> AsyncGenerator[LlmResponse, None]:
        call = types.FunctionCall(name="get_payment_methods", args=dict(self.args))
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(function_call=call)]))


def _run(llm, plugin):
    RUNS.clear()
    agent = Agent(name="payment_agent", model=llm, tools=[get_payment_methods])
    runner = Runner(app_name="t", agent=agent, session_service=InMemorySessionService(),
                    auto_create_session=True, plugins=[plugin])

    async def go():
        return [e async for e in runner.run_async(
            user_id="u", session_id="s",
            new_message=types.Content(role="user", parts=[types.Part(text="use my saved payment method")]))]

    return asyncio.run(go())


def _texts(events):
    return [p.text for e in events for p in (e.content.parts if e.content else []) if p.text]


def _responses(events):
    return [p.function_response.response for e in events for p in (e.content.parts if e.content else [])
            if p.function_response]


def test_identical_calls_are_refused_after_two_and_the_run_ends():
    events = _run(LoopingLlm(), ToolLoopGuardPlugin(max_tool_calls=12, max_model_calls=6))
    assert len(RUNS) == 2  # the tool itself ran twice
    refused = [r for r in _responses(events) if r.get("error") == "repeated_call"]
    assert refused and "already called" in refused[0]["message"]
    assert _texts(events)[-1] == STOP_TEXT  # model calls capped: the run ends


class VaryingLlm(LoopingLlm):
    """Different arguments every time (no identical repeats): the total tool cap applies."""

    async def generate_content_async(self, llm_request: LlmRequest, stream: bool = False) -> AsyncGenerator[LlmResponse, None]:
        n = len(llm_request.contents or [])
        call = types.FunctionCall(name="get_payment_methods", args={"customer_id": f"CUST-{n}"})
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(function_call=call)]))


def test_total_tool_calls_are_capped():
    _run(VaryingLlm(), ToolLoopGuardPlugin(max_tool_calls=3, max_model_calls=8))
    assert len(RUNS) == 3


def test_limits_come_from_env(monkeypatch):
    monkeypatch.setenv("AGENT_MAX_TOOL_CALLS", "5")
    monkeypatch.setenv("AGENT_MAX_MODEL_CALLS", "9")
    guard = ToolLoopGuardPlugin()
    assert (guard.max_tool_calls, guard.max_model_calls) == (5, 9)
