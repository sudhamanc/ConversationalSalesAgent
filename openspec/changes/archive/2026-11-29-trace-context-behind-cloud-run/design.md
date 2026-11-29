# Design: Trace Context Behind Cloud Run

## Context

`sales_common.telemetry` installs one `opentelemetry.sdk.trace.TracerProvider` per process (`build_tracer_provider`). Propagation between our services uses the global W3C propagators (`opentelemetry.propagate.inject` / `extract`: `TraceContextTextMapPropagator` + `W3CBaggagePropagator`):

- gateway → agent: `ainject_trace_headers`, an httpx request hook on the `remote_agent()` client (`sales_common.a2a_client`);
- agent / gateway receiving: `TraceContextMiddleware` (ASGI), added by `create_a2a_app` (`sales_common.a2a_server`) and by `SuperAgent/server/main.py`;
- agent → MCP tool service: the mcp 2.2 client and server carry the context in JSON-RPC `_meta`. This is unaffected.

On Cloud Run each request passes through Google's front end, which sets `traceparent` (and `X-Cloud-Trace-Context`) on the request it forwards to the container. Only the sampled share of requests gets trace flag `01`.

## Before

```mermaid
sequenceDiagram
    participant B as Browser
    participant FE1 as Cloud Run front end (gateway)
    participant G as Gateway
    participant FE2 as Cloud Run front end (agent)
    participant A as Agent service
    B->>FE1: POST /api/chat
    FE1->>G: traceparent 00-T-F1-00 (usually unsampled)
    Note over G: middleware extracts it, ParentBased → chat_turn non-recording
    G->>FE2: A2A + traceparent 00-T-G-01
    FE2->>A: traceparent 00-T-F2-00 (rewritten, unsampled)
    Note over A: middleware extracts it → all agent spans non-recording
```

## After

```mermaid
sequenceDiagram
    participant B as Browser
    participant FE1 as Cloud Run front end (gateway)
    participant G as Gateway
    participant FE2 as Cloud Run front end (agent)
    participant A as Agent service
    participant LF as Langfuse
    B->>FE1: POST /api/chat
    FE1->>G: traceparent (ignored)
    Note over G: no x-csa-traceparent → chat_turn is a recording root, trace R
    G->>FE2: A2A + traceparent + x-csa-traceparent 00-R-G-01 + x-csa-baggage
    FE2->>A: x-csa-* untouched
    Note over A: middleware extracts x-csa-* → spans are children of agent_run (R)
    G-->>LF: OTLP spans of R
    A-->>LF: OTLP spans of R
```

## Decisions

1. **Sampler: always record.** `opentelemetry.sdk.trace.sampling.ParentBased(root=ALWAYS_ON, remote_parent_sampled=ALWAYS_ON, remote_parent_not_sampled=ALWAYS_ON)`. Even with decision 2 in place, an upstream sampled flag must never silently drop our spans. Tracing is already opt-in by keys, and turn volume is low.
2. **Private header names, extracted exclusively.** The prefix `x-csa-` is applied to whatever keys the global propagator writes (`traceparent`, `tracestate`, `baggage`). Inject writes both the standard and the prefixed names. Extract reads only the prefixed names and strips the prefix before calling `propagate.extract`, so the W3C parsing and validation are unchanged. Alternatives considered:
   - *Keep extracting `traceparent`, fix only the sampler*: drops stop, but the gateway trace id stays Cloud Run's, `chat_turn` keeps a phantom parent, and agent spans hang off a front-end span id that Langfuse never receives (broken nesting).
   - *Disable extraction on the gateway only*: the gateway becomes a root, but agents still receive a rewritten `traceparent`.
   - *Custom `TextMapPropagator` set globally*: this would also change what the MCP `_meta` carries. Prefixing only at the HTTP edges keeps MCP as it is.
3. **Invalid private header → new root.** The behavior is the same as for invalid `traceparent` today: `propagate.extract` returns an empty context and the request still succeeds.

## Risks

- Mixed versions during a rolling deploy: an old gateway sends no `x-csa-*`, so a new agent starts its own root trace for that call (visible, not lost). `deploy_cloud.sh` deploys agents before the gateway, so the window is short.
- Volume: all turns are now exported. The Langfuse Cloud plan's unit quota should be checked after a busy demo day.
