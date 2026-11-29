# Tasks: Refresh Architecture Brief

## 1. Docs

- [x] 1.1 Update `docs/ConversationalSalesAgent-architecture-brief.md` against BASELINE.md §1–§10 (overview, evolution table, drivers, context and container diagrams, request flow, technology stack, data model, endpoints, deployment, risks, metadata). Verify: every agent's tool surface, the handoff rules, the journey keys and the secrets in the brief match BASELINE.md §3–§5, §10 and `scripts/setup_gcp.sh`; `grep -n "prompt-only" ` shows only `greeting_agent`. Done: tool counts per agent match BASELINE §3 (discovery 13, order 11, payment 10, fulfillment 13, communication 8; catalog 9 MCP tools); 5 handoff rules and 6 journey keys from §4–§5; secrets per service account from `setup_gcp.sh` grants; `prompt-only` appears only for `greeting_agent`; ChromaDB kept (still the catalog vector store, now with both corpora).
- [x] 1.2 Add "Generative UI and Checkout" and "Observability (Langfuse)" sections. Verify: every Mermaid block in the brief renders (`npx -y @mermaid-js/mermaid-cli` parses each block without error). Done: `mmdc` (mermaid-cli 11, system Chrome) rendered all 6 blocks; the Langfuse diagram was checked visually.
