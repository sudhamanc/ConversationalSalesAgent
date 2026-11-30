"""Chat turn errors (spec: conversation-orchestration "Busy session message")."""

import asyncio
import json
from types import SimpleNamespace

from google.adk.errors._stale_session_error import StaleSessionError

from api import chat


class _BusyRunner:
    session_service = None

    def run_async(self, **kwargs):
        async def gen():
            raise StaleSessionError("The session has been modified in storage since it was loaded.")
            yield  # pragma: no cover

        return gen()


def test_stale_session_gets_the_busy_message(monkeypatch):
    monkeypatch.setattr(chat, "get_runner", lambda: _BusyRunner())

    async def no_state(runner, session):
        return {}

    monkeypatch.setattr(chat, "_session_state", no_state)
    record = chat._TurnRecord()
    session = SimpleNamespace(user_id="web:u1", session_id="s1")

    async def collect():
        return [line async for line in chat._run_turn(session, "Pay with ACH ending 7890", record, {"type": "done"})]

    events = [json.loads(line[6:]) for chunk in asyncio.run(collect()) for line in chunk.splitlines()
              if line.startswith("data: ")]
    assert {"type": "error", "content": chat.BUSY_SESSION_MESSAGE} in events
    assert events[-1] == {"type": "done"}
    assert record.error == "StaleSessionError: session busy"
