# Proposal: Trace Context Behind Cloud Run

Builds on `langfuse-observability` (archived 2026-11-15).

## Why

A full journey on Cloud Run (2026-11-28, release `4717fb9-20261128033133`, session `SfBo-dVxxG9kq-zP_8tZDKU-`, "JohnCat Inc") ran end to end: register, coverage, plans, quote, cart, order, installation, payment, provisioning, activation and service tests. Langfuse has only the first 5 of its 11 turns (03:36:56–03:39:43 UTC). The 6 turns from the order onward (03:39:51–03:41:16) are missing, and so is every agent-side span of every turn, including the turns that did arrive. No service logged an export failure.

Cause, confirmed against Cloud Logging:

1. Cloud Run's front end adds a W3C `traceparent` header to **every** incoming request. Its sampled flag is set only on the requests Cloud Trace samples.
2. `TraceContextMiddleware` extracts any incoming `traceparent`. That includes the gateway, whose requests come from browsers through Cloud Run's front end, so `chat_turn` is created as a child of Cloud Run's span (in every trace, `chat_turn` has a parent span that never appears in Langfuse).
3. The `TracerProvider` uses OpenTelemetry's default sampler, `ParentBased(ALWAYS_ON)`. Under a remote parent that is not sampled, every span is a non-recording span and nothing is exported. No error is raised and nothing is logged.
4. Each Langfuse trace id equals the Cloud Run request's trace id, and the turns in Langfuse are exactly the gateway requests that Cloud Logging marks `traceSampled: true`: 5 of 5 sampled turns are present and 0 of 6 unsampled turns. The earlier "JohnnyCat Inc" session (`nasF9GS8…`) has 3 of 10 turns, again exactly the sampled ones.
5. On the gateway → agent hop the agent's Cloud Run front end keeps the trace id but sends the agent a `traceparent` it marked unsampled (the agents' request logs show the gateway's trace id with `traceSampled` unset). Agent spans are therefore dropped even when the gateway turn was sampled.

Locally and in docker compose there is no front end, so the problem only shows on Cloud Run, which is the environment demos and townhalls use.

## What Changes

- **Sampling (shared library).** The tracer provider records every span, whatever an incoming `traceparent` says about sampling: `ParentBased(root=ALWAYS_ON, remote_parent_sampled=ALWAYS_ON, remote_parent_not_sampled=ALWAYS_ON)`. Tracing stays opt-in through the Langfuse keys. Sampling is not a feature of this system.
- **Our own propagation headers (shared library).** `inject_trace_headers` also writes the trace context under private header names, `x-csa-traceparent`, `x-csa-tracestate` and `x-csa-baggage`, which Cloud Run does not rewrite. `TraceContextMiddleware` extracts **only** these. A plain `traceparent` from a browser, a proxy or Cloud Run's front end is ignored, so:
  - the gateway's `chat_turn` is a true root span with a trace id of its own;
  - an agent's spans are children of the gateway's `agent_run [<agent>]` span, not of a front-end span Langfuse never receives.
- The standard `traceparent`/`baggage` headers are still sent on A2A requests (Cloud Trace may correlate them), but receivers do not trust them.
- MCP propagation (`_meta` in the JSON-RPC request) is unchanged.

## Capabilities

### New Capabilities
- none

### Modified Capabilities
- `agent-observability`: "One trace per chat turn across services" (propagation headers, root span is a true root, sampling).

## BASELINE.md sections affected

- §10 Observability ("One trace per turn" bullet: propagation headers and sampling).

## Non-goals

- Turns already lost cannot be recovered: their spans were never recorded.
- No head or tail sampling, and no sampling configuration.
- No correlation between Langfuse trace ids and Cloud Logging trace ids (they will now differ on the gateway; the `done` event still carries the Langfuse trace id).
- No change to the Langfuse score API client (`POST /api/public/scores`), although Langfuse Cloud retired the public `GET` trace, session, score and metrics endpoints on 2026-11-16. That is checked separately.
- No redeploy as part of this change; the fix reaches Cloud Run on the next `scripts/deploy_cloud.sh`.

## Impact

- **Agents / gateway:** no code change outside `sales_common` (all services use `TraceContextMiddleware`, `remote_agent()` and `build_tracer_provider`); new images on the next deploy.
- **APIs / MCP servers:** none. A2A requests carry three more headers.
- **Data:** none.
- **Scripts:** none.
- **Docs:** BASELINE §10; `telemetry.py` module docstring; `a2a_server.py` / `a2a_client.py` docstrings.
- **Evals:** no prompt, model, tool or routing change, so golden evals are not affected.
