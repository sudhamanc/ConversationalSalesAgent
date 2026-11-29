## ADDED Requirements

### Requirement: Architecture brief reflects the current system

The repository SHALL keep `docs/ConversationalSalesAgent-architecture-brief.md` as the narrative architecture overview for readers new to the system (diagrams, request flow, data model, endpoints, deployment and risks). The brief SHALL state the date and the release it describes and SHALL agree with `openspec/BASELINE.md` on services, agents' tool surfaces, handoff rules, journey context keys, knowledge corpora, observability and deployment. When the two disagree, BASELINE.md is authoritative and the brief SHALL be corrected.

#### Scenario: Reader checks the FAQ agent
- **WHEN** a reader looks up `faq_agent` in the brief
- **THEN** the brief says it calls the catalog service's `search_faq` over MCP and answers only from retrieved FAQ passages, as BASELINE.md §3 does

#### Scenario: Reader checks tracing
- **WHEN** a reader looks for how a turn is traced
- **THEN** the brief describes the export path to Langfuse Cloud and the trace-context headers, matching BASELINE.md §10
