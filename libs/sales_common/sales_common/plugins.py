"""ADK plugins shared by every agent service (registered by ``a2a_server.create_a2a_app``).

``ToolLoopGuardPlugin`` stops runaway tool loops (spec: agent-services "Agents cannot
loop on tools"). Per invocation it:

- refuses the third call of the same tool with the same arguments,
- refuses every tool call after ``AGENT_MAX_TOOL_CALLS`` (default 12) calls,
- ends the run after ``AGENT_MAX_MODEL_CALLS`` (default 20) model calls with a short apology.

A refused tool call returns ``{"success": false, "error": "repeated_call", ...}`` so the
model answers from the results it already has.
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Optional

from google.adk.plugins.base_plugin import BasePlugin
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from .config import env_int

logger = logging.getLogger(__name__)

#: Identical calls allowed per invocation; the next one is refused.
MAX_IDENTICAL_CALLS = 2
DEFAULT_MAX_TOOL_CALLS = 12
DEFAULT_MAX_MODEL_CALLS = 20
STOP_TEXT = (
    "I'm sorry, I couldn't finish that just now. Please tell me how you'd like to continue, "
    "or try again in a moment."
)


@dataclass
class _Usage:
    tools: int = 0
    models: int = 0
    calls: Counter = field(default_factory=Counter)


def _call_key(name: str, args: Any) -> str:
    try:
        return f"{name}:{json.dumps(args, sort_keys=True, default=str)}"
    except (TypeError, ValueError):
        return f"{name}:{args!r}"


class ToolLoopGuardPlugin(BasePlugin):
    """Caps repeated and excessive tool calls and model calls per invocation."""

    def __init__(self, max_tool_calls: Optional[int] = None, max_model_calls: Optional[int] = None) -> None:
        super().__init__(name="tool_loop_guard")
        self.max_tool_calls = max_tool_calls or env_int("AGENT_MAX_TOOL_CALLS", DEFAULT_MAX_TOOL_CALLS)
        self.max_model_calls = max_model_calls or env_int("AGENT_MAX_MODEL_CALLS", DEFAULT_MAX_MODEL_CALLS)
        self._usage: dict[str, _Usage] = {}

    def _for(self, invocation_id: str) -> _Usage:
        return self._usage.setdefault(invocation_id, _Usage())

    async def before_tool_callback(self, *, tool, tool_args, tool_context) -> Optional[dict[str, Any]]:
        usage = self._for(tool_context.invocation_id)
        key = _call_key(tool.name, tool_args)
        usage.calls[key] += 1
        usage.tools += 1
        if usage.calls[key] > MAX_IDENTICAL_CALLS:
            logger.warning("Refused repeated call of %s (%d times this run)", tool.name, usage.calls[key])
            return {
                "success": False,
                "error": "repeated_call",
                "message": f"{tool.name} was already called with these arguments. Use the earlier result "
                           "and reply to the customer now; do not call it again.",
            }
        if usage.tools > self.max_tool_calls:
            logger.warning("Refused %s: %d tool calls this run (limit %d)", tool.name, usage.tools, self.max_tool_calls)
            return {
                "success": False,
                "error": "repeated_call",
                "message": "Too many tool calls in this turn. Reply to the customer now with what you have.",
            }
        return None

    async def before_model_callback(self, *, callback_context, llm_request) -> Optional[LlmResponse]:
        usage = self._for(callback_context.invocation_id)
        usage.models += 1
        if usage.models > self.max_model_calls:
            logger.warning("Ended run after %d model calls (limit %d)", usage.models - 1, self.max_model_calls)
            return LlmResponse(content=types.Content(role="model", parts=[types.Part(text=STOP_TEXT)]))
        return None

    async def after_run_callback(self, *, invocation_context) -> None:
        self._usage.pop(invocation_context.invocation_id, None)
        return None
