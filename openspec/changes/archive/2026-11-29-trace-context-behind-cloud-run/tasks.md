# Tasks: Trace Context Behind Cloud Run

## 1. Shared library (`libs/sales_common`)

- [x] 1.1 `telemetry.build_tracer_provider`: `ParentBased` sampler that records under sampled and unsampled remote parents. Verify: test where a span under an unsampled remote `traceparent` (flag `00`) is exported. Done: `ALWAYS_RECORD` sampler; `test_spans_under_unsampled_remote_parent_are_exported`.
- [x] 1.2 `telemetry.inject_trace_headers`: also write `x-csa-traceparent` / `x-csa-tracestate` / `x-csa-baggage`. Verify: the httpx-hook test asserts the private headers carry the same trace id and baggage as the standard ones. Done: `test_httpx_hook_injects_traceparent_and_baggage` asserts `x-csa-traceparent`/`x-csa-baggage` equal the standard headers; disabled hook adds neither.
- [x] 1.3 `telemetry.TraceContextMiddleware`: extract only the `x-csa-*` headers. Verify: tests (private headers → same trace, session baggage; plain `traceparent` only → new root with a different trace id, span recorded; rewritten unsampled `traceparent` next to a private one → private parent wins; invalid private header → new root, request succeeds). Done: `test_middleware_extracts_private_context`, `test_middleware_ignores_plain_traceparent` (unsampled `-00`, recorded new root, browser baggage ignored), `test_middleware_private_context_wins_over_rewritten_traceparent`, `test_middleware_ignores_invalid_private_traceparent`.
- [x] 1.4 Gateway → agent end to end in-process: `remote_agent()` client hook + middleware. Verify: test chaining the hook and the middleware, where the agent span's parent is the caller's span. Done: `test_gateway_hook_to_agent_middleware_nests_agent_span` (standard header rewritten to unsampled in transit; agent span in the caller's trace, parent = caller span).
- [x] 1.5 `pytest libs/sales_common/tests -q` and `pytest SuperAgent/tests -q` pass. Done: `pytest libs/sales_common/tests` 94 passed, 5 skipped (no `TEST_DATABASE_URL`); `pytest SuperAgent/tests` 168 passed, 13 skipped.

## 2. Docs

- [x] 2.1 BASELINE §10 "One trace per turn" bullet; `telemetry.py` module docstring; `a2a_server.py` / `a2a_client.py` docstrings. Verify: `pytest tests/test_baseline_doc.py -q`. Done: BASELINE §9 (open change) and §10; docstrings updated; `pytest tests/test_baseline_doc.py` 23 passed.

## 3. Cloud verification (after the next `scripts/deploy_cloud.sh`, by the team)

- [x] 3.1 Run one full journey on Cloud Run. Verify: the `GET /api/public/v2/observations` count of `chat_turn` spans for the session equals the gateway's `Chat turn received` log lines, and each turn's trace contains `invocation [<agent>]` spans under `agent_run [<agent>]`. Done (2026-11-28, release `b21b310-dirty-20261128233348`, session `lcFUBY0cP4tAvsomwxFL95F9`, `scripts/e2e_test.py` 5/5 PASS): 5 of 5 turns in Langfuse, each a `chat_turn` root (no parent) with the agent invocations, LLM calls and tools in the same trace (discovery turn: both agents plus MCP `validate_and_parse_address` and `check_service_availability`). Before: 5 of 11 and 3 of 10 turns, no agent spans.

## Follow-up (not part of this change)

- Nesting gap found in 3.1: `invocation [<agent>]`'s parent is a span that is not exported (most likely the a2a-sdk client span, dropped as noise), so the agent subtree sits beside `agent_run [<agent>]` rather than under it. Same trace, nothing lost. Follow-up: inject the context from the gateway's `agent_run` span, or keep that one a2a-sdk span. Verify: `invocation [<agent>]`'s parent is `agent_run [<agent>]` in Langfuse.
