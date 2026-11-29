# project-baseline Specification

## Purpose
TBD - created by archiving change project-baseline. Update Purpose after archive.
## Requirements
### Requirement: Maintained system baseline

The repository SHALL contain `openspec/BASELINE.md`, a system map that lists:
- every service in `scripts/services.conf` with its port
- for every agent: its tools, the journey context it writes and reads, the tables it owns, its prompt, tests and golden eval set
- the gateway workflow, routing and handoff rules
- the journey-context contract
- the knowledge corpora
- the operational commands
- change recipes
- the index of capability specs

BASELINE.md SHALL describe the system as it is and SHALL NOT carry a list of open defects; defects are tracked and fixed as OpenSpec changes. CLAUDE.md SHALL direct every session to read it before exploring code.

#### Scenario: New session starts work on an agent
- **WHEN** a session needs an agent's port, tools, context keys or tables
- **THEN** BASELINE.md provides them without reading the agent's code

#### Scenario: Defect found
- **WHEN** an eval or test finds an agent defect
- **THEN** it is fixed through an OpenSpec change, and BASELINE.md is updated only to describe the corrected behavior

### Requirement: Baseline kept in sync

Every OpenSpec change that alters a service, port, tool, context key, handoff rule, knowledge corpus or command SHALL update BASELINE.md in the same change. `tests/test_baseline_doc.py` SHALL fail when a service, port or agent tool is missing from BASELINE.md.

#### Scenario: Tool added without updating the baseline
- **WHEN** an agent gains a tool (and `evals/golden/tool_schemas.json` is re-snapshotted) but BASELINE.md is not updated
- **THEN** `pytest tests/test_baseline_doc.py` fails, naming the missing tool

#### Scenario: Port changed in services.conf
- **WHEN** a port changes in `scripts/services.conf` but not in BASELINE.md
- **THEN** `pytest tests/test_baseline_doc.py` fails, naming the service

### Requirement: Architecture brief reflects the current system

The repository SHALL keep `docs/ConversationalSalesAgent-architecture-brief.md` as the narrative architecture overview for readers new to the system (diagrams, request flow, data model, endpoints, deployment and risks). The brief SHALL state the date and the release it describes and SHALL agree with `openspec/BASELINE.md` on services, agents' tool surfaces, handoff rules, journey context keys, knowledge corpora, observability and deployment. When the two disagree, BASELINE.md is authoritative and the brief SHALL be corrected.

#### Scenario: Reader checks the FAQ agent
- **WHEN** a reader looks up `faq_agent` in the brief
- **THEN** the brief says it calls the catalog service's `search_faq` over MCP and answers only from retrieved FAQ passages, as BASELINE.md §3 does

#### Scenario: Reader checks tracing
- **WHEN** a reader looks for how a turn is traced
- **THEN** the brief describes the export path to Langfuse Cloud and the trace-context headers, matching BASELINE.md §10

