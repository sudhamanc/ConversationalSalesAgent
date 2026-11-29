## MODIFIED Requirements

### Requirement: One trace per chat turn across services

With tracing enabled, each `POST /api/chat` turn SHALL produce one trace whose root span is named `chat_turn`. The `chat_turn` span SHALL be a true root: the gateway SHALL NOT continue a trace context that arrives with the browser's request, including a `traceparent` added by a proxy or by Cloud Run's front end. The gateway SHALL send the trace context on its A2A requests under the private headers `x-csa-traceparent`, `x-csa-tracestate` and `x-csa-baggage`, in addition to the W3C `traceparent` and `baggage` headers. Agent services SHALL extract the trace context only from the private headers, so the remote agent's spans join the gateway's trace as children of the gateway's span for that agent call. A standard `traceparent` without a private header SHALL be ignored. MCP tool calls SHALL carry the trace context in the JSON-RPC `_meta` field, so the tool service's `tools/call` span joins the same trace. Every service SHALL record its spans whatever sampling decision an incoming trace context carries. The root span SHALL record the user message as input, the streamed reply text as output, the answering agents as tags, and the number of handoff hops and retry attempts as metadata. It SHALL have error status when the turn ends in a stream `error`.

#### Scenario: Discovery hands off to serviceability
- **WHEN** a turn routes to `discovery_agent` and hands off to `serviceability_agent`, which calls `check_service_availability` over MCP
- **THEN** one trace contains the gateway workflow spans, both agents' invocation spans and the serviceability service's `tools/call check_service_availability` span

#### Scenario: Agent unavailable
- **WHEN** the routed agent service is down and the turn ends with a stream `error`
- **THEN** the `chat_turn` span has error status and the trace shows the failing hop

#### Scenario: Unsampled traceparent from Cloud Run's front end
- **WHEN** a chat request reaches the gateway with `traceparent: 00-<T>-<S>-00` added by Cloud Run
- **THEN** the turn is recorded and exported, and `chat_turn` has no parent and a trace id other than `<T>`

#### Scenario: Agent behind a rewriting front end
- **WHEN** an agent request carries `x-csa-traceparent: 00-<R>-<G>-01` and a `traceparent` that Cloud Run rewrote to `00-<R>-<F>-00`
- **THEN** the agent's spans are recorded in trace `<R>` with parent span `<G>`
