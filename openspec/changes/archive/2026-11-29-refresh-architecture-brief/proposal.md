# Proposal: Refresh Architecture Brief

## Why

`docs/ConversationalSalesAgent-architecture-brief.md` was written on 2026-09-30 for the ADK 2.x / A2A / MCP rewrite. Eleven changes have been archived since then, and the brief describes none of them. Readers get a wrong picture:

- It has no Langfuse tracing, A2UI cards, guided checkout, secure payment form, returning-customer resume, suggestions, `progress` events, warm-up or on-demand email dispatch.
- It calls `faq_agent` "prompt-only", but the agent answers from catalog RAG (`search_faq` over MCP).
- It gives ChromaDB a single product corpus, but the catalog service indexes two: product docs and FAQ docs. ChromaDB is still the vector store.
- It lists 2 handoff rules (there are 5), 5 journey keys (6), 4 migrations (6), and old SSE events, gateway routes and Secret Manager secrets.

## What Changes

- Bring the brief in line with `openspec/BASELINE.md` and the archived changes up to `2026-11-29-trace-context-behind-cloud-run`. The overview, drivers, context and container diagrams, request flow, technology stack, data model, API endpoints, deployment and risks are updated.
- Add two sections: "Generative UI and Checkout" and "Observability (Langfuse)", the latter with a diagram of how spans reach Langfuse Cloud and what Langfuse runs internally.
- The brief states the date and release it describes.

## Capabilities

### New Capabilities
- none

### Modified Capabilities
- `project-baseline`: the architecture brief is a maintained, dated document.

## BASELINE.md sections affected

- none (the brief is derived from BASELINE.md, not the other way round).

## Non-goals

- No code, prompt, tool or routing change; golden evals are not affected.
- `docs/generate_architecture_diagram.py` is not regenerated.
- The brief does not replace BASELINE.md as the system map.

## Impact

- Docs only: `docs/ConversationalSalesAgent-architecture-brief.md`.
