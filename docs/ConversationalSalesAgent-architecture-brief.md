# ConversationalSalesAgent Architecture Brief

> **Scope:** The system as deployed on 2026-11-29 (release `b21b310` + `trace-context-behind-cloud-run`). It covers the ADK 2.x / A2A / MCP rewrite (openspec changes `adk2-workflow-orchestration`, `a2a-agent-services`, `catalog-serviceability-mcp`, `multi-service-scripts`) and every change archived since: `langfuse-observability`, `customer-voice-suggestions`, `db-connection-budget`, `a2ui-generative-cards`, `guided-checkout`, `returning-customer-resume`, `turn-feedback-and-email-dispatch` and `trace-context-behind-cloud-run`. The original single-container design is summarized in [Architecture Evolution](#architecture-evolution). The maintained system map is [openspec/BASELINE.md](../openspec/BASELINE.md); where the two differ, BASELINE.md is right.

## Table of Contents

- [Overview](#overview)
  - [Architecture Evolution](#architecture-evolution)
- [Problem Definitions & Business Context](#problem-definitions--business-context)
  - [Problem Statement](#problem-statement)
  - [Business Context](#business-context)
  - [Architectural Drivers](#architectural-drivers)
- [C4 System Context Diagram](#c4-system-context-diagram)
- [System Overview](#system-overview)
  - [C4 Container Diagram](#c4-container-diagram)
  - [C4 Container Diagram Explanation](#c4-container-diagram-explanation)
  - [Request Flow Sequence](#request-flow-sequence)
  - [Generative UI and Checkout](#generative-ui-and-checkout)
  - [Observability (Langfuse)](#observability-langfuse)
  - [Technology Stack](#technology-stack)
- [System Data Models](#system-data-models)
  - [Data Model ER Diagram](#data-model-er-diagram)
  - [Data Model Explanation](#data-model-explanation)
- [API Endpoints](#api-endpoints)
  - [Core API Routes](#core-api-routes)
- [Deployment Architecture](#deployment-architecture)
  - [Local Deployment](#local-deployment)
  - [GCP Cloud Run Deployment](#gcp-cloud-run-deployment)
- [Known Architectural Risks](#known-architectural-risks)
- [Document Metadata](#document-metadata)

## Overview

ConversationalSalesAgent is a B2B conversational sales assistant for a broadband/telecom provider (customer-facing brand: **Connectivity Max**). A business buyer, or an inside-sales rep reading generated phone scripts, chats with one React web UI. Behind it, a Google ADK 2.x system walks the prospect through the full quote-to-activation journey, by typing or by clicking cards:

1. **Greeting** and product overview (`greeting_agent`)
2. **Discovery**: company lookup/registration, contacts, BANT qualification, returning-customer recognition (`discovery_agent`)
3. **Serviceability**: address validation and network coverage (`serviceability_agent` over the serviceability MCP server)
4. **Product**: catalog lookup, comparison, RAG over product documents (`product_agent` over the catalog MCP server)
5. **Offer management**: deterministic pricing, bundle/term/BANT discounts, quotes (`offer_management_agent`)
6. **Order**: cart, order creation, contract generation (`order_agent`)
7. **Service fulfillment**: installation scheduling, equipment, activation, service tests (`service_fulfillment_agent`)
8. **Payment**: credit check, saved payment methods, payment, invoicing (`payment_agent`)
9. **Customer communication**: notification outbox dispatch and history (`customer_communication_agent`)
10. **FAQ**: policies, SLAs, support topics, answered only from retrieved FAQ passages (`faq_agent` over the catalog MCP server)

The system is a set of **13 independently deployable services plus PostgreSQL**:

- **Gateway** (`SuperAgent/`): FastAPI, the built React UI, and the ADK 2.x `sales_journey` **Workflow graph**. Per turn it runs `prepare_turn`, an LLM router (`route_intent`, structured `RouteDecision` output), `dispatch`, one remote agent node, and a deterministic `HandoffPolicyNode` (up to 2 follow-on hops). It turns tool results into **A2UI cards**, generates three suggested replies, streams progress, triggers email dispatch, and records customer feedback. It is the only public service.
- **10 A2A agent services**: each domain agent is an ADK `Agent` exposed with `to_a2a(...)` through `sales_common.a2a_server.create_a2a_app`. Each publishes an Agent Card at `/.well-known/agent-card.json` and keeps its own ADK sessions and A2A tasks in PostgreSQL. Two also serve a model-free REST route: payment (`POST /payment-methods`) and customer communication (`POST /dispatch`).
- **2 REST + MCP tool services** (`services/catalog`, `services/serviceability`): deterministic tools served both as a FastAPI REST API under `/api/v1` and as an MCP `MCPServer` at `/mcp/` (streamable HTTP). The catalog service also owns the two RAG corpora (product docs and FAQ docs) in ChromaDB.
- **PostgreSQL 16**: the single system of record, holding business tables, the notification outbox, catalog and coverage data, stored serviceability checks, ADK sessions, A2A tasks, and long-term memory.

Every service exports OpenTelemetry traces to **Langfuse Cloud** when the Langfuse keys are set: one trace per chat turn across gateway, agents and tool services.

All business-critical values (addresses, prices, IDs, coverage) come from deterministic tools backed by PostgreSQL or ChromaDB, never from free LLM generation. The cards in the UI are built by the gateway from tool results, never by a model. LLM judgment is limited to intent routing, suggested replies and each agent's conversational replies.

### Architecture Evolution

| Concern | Baseline (commit `b3cb18a`) | Current (this brief) |
|---|---|---|
| Deployment unit | One container (`Dockerfile` + `entrypoint.sh`), one Cloud Run instance | 13 Cloud Run services + Cloud Run job `csa-db-init`; `docker-compose.yml` locally |
| Agent coupling | `importlib` isolation wrappers in `SuperAgent/super_agent/sub_agents/*`, 7 `sys.modules` cross-calls | One A2A service per agent; the gateway calls agents only through `RemoteA2aAgent`; no cross-package imports |
| Orchestration | ADK 1.x root `LlmAgent` with `transfer_to_agent`, 3 `after_agent_callback` handoff hacks, synthetic "Proceed to payment" re-run | ADK 2.10 `Workflow` graph with an LLM router node and a data-driven `HandoffPolicyNode` (5 rules) |
| Data store | One shared database file, synced to GCS | PostgreSQL 16 (Cloud SQL), versioned migrations `db/migrations/001-006`, seeds in `db/seed/` |
| Sessions and auth | `InMemorySessionService`, in-memory token registry | `DatabaseSessionService` on PostgreSQL; stateless `itsdangerous` signed tokens with a `revoked_sessions` table |
| Memory and context | None | `PostgresMemoryService` (`adk_memories`, full-text search), event compaction, Gemini context caching |
| Catalog, coverage and knowledge | Python dicts duplicated in ProductAgent, OfferManagement and ServiceabilityAgent; product RAG inside the product agent | `products` and `coverage_zones` tables behind REST + MCP services; product and FAQ RAG (ChromaDB) in the catalog service |
| Frontend | Text chat; cards parsed from model replies | A2UI 1.0 surfaces built by the gateway from tool results, rendered with CopilotKit; clickable checkout; secure payment form |
| Cross-agent notifications | Direct in-process calls into CustomerCommunicationAgent | Transactional outbox in `notifications`, dispatched by the communication service on demand (`POST /dispatch`) and by a background loop |
| Service-to-service security | Not applicable (single process) | Private Cloud Run services; Google-signed ID tokens and `roles/run.invoker` |
| Observability and quality | Per-agent log files, manual testing | Langfuse tracing (one trace per turn, PII masked), UI feedback scores, golden evals with real Gemini synced to Langfuse |

## Problem Definitions & Business Context

### Problem Statement

**Business problems (unchanged by the rewrite):**

- **Slow, fragmented B2B sales cycles.** Qualifying a business prospect, checking address serviceability, pricing a multi-product bundle, and booking installation normally span several teams and systems: CRM, GIS, pricing engine, order management, scheduling and billing.
- **Hallucination risk in LLM sales assistants.** A single general-purpose LLM invents prices, speeds, ZIP codes and order IDs, but sales commitments must be exact.
- **Monolithic prompts do not scale.** One agent holding every tool suffers from prompt bloat and poor intent separation. Each domain, such as pricing or fulfillment, needs its own rules and owners.

**Why the rewrite was needed (baseline limitations):**

- **Monolith scaling limits.** All ten agents were loaded into one Python process and shipped as one image. No agent could be deployed or scaled on its own, and Cloud Run was pinned to a single instance.
- **A single database file as the shared store.** Nineteen tables in one file had cross-domain writes (Payment to `orders`, Fulfillment to `orders`/`accounts`, Order to `quotes`). The file was persisted by periodic GCS sync, which is last-writer-wins, loses data on crash, and cannot support more than one instance.
- **`importlib` coupling.** Isolation wrappers and seven `sys.modules` cross-calls tied agents together at import time. When a module was absent the calls failed silently, and Payment and Fulfillment fell back to in-memory simulation.
- **In-memory sessions.** `InMemorySessionService`, the token registry and journey state were lost on every restart and could not be shared across instances.
- **Fragile orchestration.** An LLM-only coordinator plus three `after_agent_callback` handoff hacks and a synthetic server-side "Proceed to payment" re-run made handoffs non-deterministic.
- **Duplicated reference data.** The 16-SKU catalog was copied in three agents, and the coverage data lived in a Python dict. No non-agent client could reuse either.
- **No visibility across agents.** A turn that crossed agents could be followed only by reading several log files side by side.

### Business Context

- **Primary Users**
  - Business buyers (SMB and enterprise IT or operations contacts) self-serving via web chat
  - Inside-sales reps using generated phone scripts (`greeting_agent`) and the journey sidebar
  - Demo and evaluation audiences (the academic "Game Day" demo, which uses mock data only)
  - Internal systems that can reuse the catalog and serviceability REST/MCP services
- **Use Cases**
  - Identify or register a company, save its contact, and qualify it with a BANT score
  - Validate a service address and show available infrastructure, speeds and SKUs
  - Browse and compare products (Fiber 1G/5G/10G, Coax, Voice, SD-WAN, Mobile) and search product knowledge
  - Ask policy and support questions answered from the FAQ corpus
  - Generate a discounted quote, build a cart, place an order, and generate a contract, by chat or by clicking cards
  - Pick an installation slot, pay through a secure form, provision, activate and test service, and receive email confirmations
  - Resume as a returning customer: the open quote is restored and a recent coverage check is reused
  - Resume a conversation after a gateway restart or on another instance, and recall a returning browser's company
- **Non-Functional Requirements**
  - **Accuracy:** zero hallucination for deterministic data (tools plus structured JSON; temperature 0.0 for the router and transactional agents; cards built from tool results)
  - **Streaming UX:** SSE events `token`, `activity_update`, `structured_card`, `a2ui`, `progress`, `cart_update`, `suggestions`, `done` and `error`; a status line shows what the turn is doing until `done`
  - **Durability:** sessions, A2A tasks, memory and business data live in PostgreSQL, and any gateway instance can serve any session
  - **Scalability:** every service is stateless apart from PostgreSQL and scales independently on Cloud Run (scale-to-zero by default; at most 3 instances each); one database connection budget of about 22 connections is shared by all instances
  - **Security:** only the gateway is public; tools and agents require Google ID tokens; secrets are held in Secret Manager; card and bank details go through a model-free endpoint and are masked in chat and in traces; Gemini safety settings are `BLOCK_MEDIUM_AND_ABOVE`; the rate limit is 20 req/min and 200 req/hr per session
  - **Observability:** one Langfuse trace per chat turn across services, tagged with session, customer, environment and release
  - **Cost:** Cloud SQL `db-f1-micro`, services scale to zero, and `shutdown_cloud.sh` pauses the stack
  - **Compliance:** not PCI-DSS compliant; mock PII and demo payment data only
- **Integration Points** (implemented programmatic integrations only)
  - **Google Gemini API** via ADK / `google-genai` (`GOOGLE_API_KEY`, `GEMINI_MODEL` with no default; `gemini-3-flash-preview` in scripts), called by the gateway router, the suggestion generator, and all 10 agents
  - **Langfuse Cloud** (`https://us.cloud.langfuse.com`): OTLP/HTTP span export from every service; `POST /api/public/scores` for UI feedback; eval results via the Langfuse SDK
  - **SMTP** (default `smtp.gmail.com:587`, STARTTLS) from the communication service's outbox dispatcher when `SMTP_ENABLED=true`; otherwise delivery is simulated
  - **Cloud SQL for PostgreSQL 16** through the `/cloudsql/<connection>` Unix socket, used by all 13 services and the `csa-db-init` job
  - **Optional upstream GIS API** (`POST {GIS_API_URL}/serviceability/check`, Bearer `GIS_API_KEY`) from the serviceability service when `USE_MOCK_DATA=false`; the default is the seeded `coverage_zones` table
  - **Google metadata server / IAM** to mint ID tokens for service-to-service calls (`SERVICE_AUTH=gcp_id_token`)

### Architectural Drivers

| Driver | Design response |
|---|---|
| Exact business data | Deterministic tools returning JSON dicts; REST and MCP share one `core.py` per tool service |
| Facts in the UI must not come from a model | A2UI surfaces built in the gateway (`server/api/a2ui.py`) from tool results and journey state |
| Card data must never reach a model | `SecurePaymentForm` → `POST /api/payment-methods` → payment service `POST /payment-methods` (model-free tokenization); card, CVV and account numbers typed into chat are masked before routing |
| Independent deploy and scale per domain | One A2A service per agent (`create_a2a_app`), one Dockerfile each, `scripts/services.conf` manifest |
| Deterministic handoffs | `HandoffPolicyNode` rules evaluated on gateway state; the LLM is used only for intent classification |
| Remote agents cannot return state | `_context_update` envelopes on tool results, merged by `ContextBridgePlugin` |
| Durable, horizontally scalable state | PostgreSQL for sessions (`DatabaseSessionService`), tasks (`DatabaseTaskStore`) and memory |
| One source of truth for SKUs, coverage and policies | `products` and `coverage_zones` tables and the product/FAQ corpora behind the catalog and serviceability services |
| No cross-service imports | Notification outbox and `sales_common.repositories` replace the `sys.modules` calls |
| Multi-service turns must be debuggable | OpenTelemetry in every process (`sales_common.telemetry`), one Langfuse trace per turn |
| Least-privilege cloud access | Three service accounts, `roles/run.invoker` graph, per-secret `secretAccessor` |

## C4 System Context Diagram

```mermaid
graph TD
    subgraph Users ["👥 Users"]
        BUYER["👤 Business Buyer<br/>Web browser"]
        REP["👤 Sales Rep<br/>Phone scripts + journey view"]
    end

    subgraph CSA ["📦 ConversationalSalesAgent - 13 Cloud Run services"]
        GW["🎯 Gateway csa-gateway<br/>React UI + SSE chat + sales_journey Workflow"]
        AGENTS["🤖 10 A2A Agent Services<br/>discovery ... faq"]
        TOOLS["🧰 Catalog + Serviceability<br/>REST + MCP tool services, RAG"]
        PG[("💾 Cloud SQL PostgreSQL 16<br/>csa-db")]
    end

    GEMINI(("🌐 Google Gemini API<br/>gemini-3-flash-preview"))
    LANGFUSE(("📈 Langfuse Cloud<br/>traces, feedback scores, evals"))
    SMTP(("📧 SMTP Server<br/>smtp.gmail.com:587"))
    GIS(("🌐 GIS Coverage API<br/>optional, mock by default"))
    IAM(("🔐 Google IAM + Secret Manager<br/>ID tokens, secrets"))

    BUYER -->|HTTPS POST /api/chat SSE| GW
    REP -->|HTTPS POST /api/chat SSE| GW
    GW -->|A2A JSON-RPC over HTTPS| AGENTS
    AGENTS -->|MCP streamable HTTP| TOOLS
    GW -->|asyncpg + psycopg| PG
    AGENTS -->|asyncpg + psycopg| PG
    TOOLS -->|psycopg| PG
    GW -->|HTTPS generateContent| GEMINI
    AGENTS -->|HTTPS generateContent| GEMINI
    AGENTS -->|SMTP STARTTLS outbox dispatch| SMTP
    TOOLS -.->|HTTPS POST serviceability check| GIS
    GW -->|ID token mint, secret env| IAM
    GW -->|OTLP spans, feedback scores| LANGFUSE
    AGENTS -->|OTLP spans| LANGFUSE
    TOOLS -->|OTLP spans| LANGFUSE

    classDef user fill:#fff3e0,stroke:#ef6c00,color:#4e342e
    classDef system fill:#e3f2fd,stroke:#1e88e5,color:#0d47a1
    classDef database fill:#fce4ec,stroke:#ad1457,color:#880e4f
    classDef external fill:#eceff1,stroke:#546e7a,color:#263238
    class BUYER,REP user
    class GW,AGENTS,TOOLS system
    class PG database
    class GEMINI,LANGFUSE,SMTP,GIS,IAM external
```

**Legend:** orange = people, blue = this system's services, pink = datastore, grey = external services. The dashed edge is disabled by default (`USE_MOCK_DATA=true`). Only the gateway is reachable from the internet; agents and tools require a Google-signed ID token. Langfuse edges exist only when both Langfuse keys are set.

## System Overview

### C4 Container Diagram

```mermaid
graph TD
    BROWSER["👤 Browser<br/>React 19 SPA, CopilotKit A2UI renderer"]

    subgraph GWBOX ["🎯 Gateway csa-gateway :8000 - SuperAgent/"]
        API["FastAPI server<br/>/api/session, /api/chat SSE, /api/feedback,<br/>/api/payment-methods, /health"]
        WF["sales_journey Workflow<br/>prepare_turn, dispatch, finish_turn"]
        ROUTER["route_intent<br/>LlmAgent, RouteDecision schema"]
        HP["HandoffPolicyNode<br/>5 deterministic handoff rules"]
        CB["ContextBridgePlugin<br/>merges _context_update"]
        UI["A2UI builder + suggestions<br/>cards from tool results, 3 reply chips"]
    end

    subgraph AGENTBOX ["🤖 A2A Agent Services :8201-8210 - to_a2a + DatabaseSessionService, each calls Gemini"]
        DISC["discovery_agent :8201"]
        SVCA["serviceability_agent :8202"]
        PROD["product_agent :8203"]
        OFFER["offer_management_agent :8204"]
        ORDER["order_agent :8205"]
        PAY["payment_agent :8206<br/>+ POST /payment-methods"]
        FUL["service_fulfillment_agent :8207"]
        COMM["customer_communication_agent :8208<br/>+ POST /dispatch, outbox loop"]
        GREET["greeting_agent :8209"]
        FAQ["faq_agent :8210"]
    end

    subgraph TOOLBOX ["🧰 REST + MCP Tool Services"]
        CAT["catalog :8101<br/>/api/v1 + /mcp/, product + FAQ RAG in ChromaDB"]
        SVC["serviceability :8102<br/>/api/v1 + /mcp/, address + coverage"]
    end

    PG[("💾 PostgreSQL 16<br/>business tables, products, coverage_zones,<br/>serviceability_checks, notifications,<br/>sessions, events, a2a_tasks, adk_memories")]
    GEMINI(("🌐 Gemini API"))
    LANGFUSE(("📈 Langfuse Cloud"))
    SMTP(("📧 SMTP"))
    GIS(("🌐 GIS API<br/>optional"))

    BROWSER -->|HTTPS POST /api/chat, SSE stream| API
    API -->|Runner.run_async| WF
    WF -->|router input| ROUTER
    ROUTER -->|HTTPS generateContent| GEMINI
    WF -->|A2A JSON-RPC| DISC & SVCA & PROD & OFFER & ORDER
    WF -->|A2A JSON-RPC| PAY & FUL & COMM & GREET & FAQ
    WF -->|agent reply| HP
    CB -->|state_delta| WF
    WF -->|tool results, journey state| UI
    UI -->|a2ui, suggestions events| API
    API -->|secure form REST| PAY
    API -->|background POST /dispatch| COMM
    SVCA -->|MCP streamable HTTP| SVC
    PROD -->|MCP streamable HTTP| CAT
    FAQ -->|MCP search_faq| CAT
    SVC -.->|HTTPS| GIS
    COMM -->|SMTP STARTTLS| SMTP
    API -->|asyncpg sessions, psycopg tokens| PG
    DISC & OFFER & ORDER & PAY & FUL & COMM -->|psycopg tools, asyncpg sessions| PG
    SVCA & PROD & GREET & FAQ -->|asyncpg sessions, a2a_tasks| PG
    CAT & SVC -->|psycopg| PG
    API -->|OTLP from every service| LANGFUSE

    classDef user fill:#fff3e0,stroke:#ef6c00,color:#4e342e
    classDef gateway fill:#e3f2fd,stroke:#1e88e5,color:#0d47a1
    classDef agent fill:#ede7f6,stroke:#5e35b1,color:#311b92
    classDef tool fill:#e0f2f1,stroke:#00897b,color:#004d40
    classDef database fill:#fce4ec,stroke:#ad1457,color:#880e4f
    classDef external fill:#eceff1,stroke:#546e7a,color:#263238
    class BROWSER user
    class API,WF,ROUTER,HP,CB,UI gateway
    class DISC,SVCA,PROD,OFFER,ORDER,PAY,FUL,COMM,GREET,FAQ agent
    class CAT,SVC tool
    class PG database
    class GEMINI,LANGFUSE,SMTP,GIS external
```

**Legend:** orange = user, blue = gateway components, violet = A2A agent services, teal = REST + MCP tool services, pink = PostgreSQL, grey = external. The dashed edge is used only when `USE_MOCK_DATA=false`. Every service exports spans to Langfuse; one edge stands for all of them.

### C4 Container Diagram Explanation

**Gateway (`SuperAgent/`, Cloud Run `csa-gateway`, the only public service)**

- `server/main.py` serves the built React client from `client/dist`, the session, chat, feedback, payment-method and client-log APIs, and `/health`. On startup it fails fast when `GEMINI_MODEL` or `SESSION_SECRET_KEY` is missing, initializes tracing, runs migrations when `RUN_MIGRATIONS=true`, and starts an hourly `sales_common.maintenance.cleanup_stale_records()` task (expire quotes and carts, cancel timed-out orders, escalate stuck paid orders).
- `server/runtime.py` builds one ADK `Runner` with the gateway `App`, a `DatabaseSessionService` (`postgresql+asyncpg://`) and a `PostgresMemoryService`.
- `super_agent/workflow.py` defines the `sales_journey` graph: `START -> prepare_turn -> (fast: dispatch | llm: route_intent -> dispatch) -> <agent node> -> handoff_policy -> (next agent node, at most 2 hops | finish_turn)`.
  - `prepare_turn` records the message (card, CVV and account numbers masked), resets `handoff_hops`, loads a quote the customer names (`OFF-…`) into `offer_context`, searches memory, and builds a compact router input (`last_agent`, a 400-character reply excerpt, journey flags, memories, company name). Pure greetings take the fast path with no LLM call.
  - `route_intent` is an `Agent(mode="single_turn", output_schema=RouteDecision, include_contents="none")` at temperature 0 with a cache-friendly `static_instruction` and minimal thinking on `gemini-3*`.
  - `dispatch` validates the target against `registry.AGENTS` (unknown targets fall back to `faq_agent`) and writes `last_agent` and `a2a_outbound_message`.
  - `HandoffPolicyNode` (a `google.adk.workflow.Node` subclass) applies five data rules, at most 2 hops per turn:
    1. discovery → serviceability when the customer has a ZIP that has not been checked (not in the turn a returning customer is first welcomed back, and not while a new registration waits for its contact card);
    2. discovery → order when an order waited for a contact email that is now saved;
    3. order → fulfillment when an order was just created and no installation is scheduled (fulfillment shows the slots);
    4. fulfillment → payment when an appointment was just confirmed and the order is unpaid;
    5. payment → fulfillment when payment succeeded and the installation is scheduled (provision equipment, dispatch technician).
  - `finish_turn` stores `user:customer_id` and `user:company_name` for returning browsers.
- `super_agent/agent.py` wraps the graph in an ADK `App` (`sales_common.adk_app.build_app`). It enables `EventsCompactionConfig` and `ContextCacheConfig` and registers the `ContextBridgePlugin`.
- The domain nodes are `RemoteA2aAgent`s built by `sales_common.a2a_client.remote_agent`. Each resolves its card from `AGENT_URL_<NAME>` + `/.well-known/agent-card.json`, forwards the gateway session id as the A2A context id, and sends only `a2a_outbound_message` as the message. Journey context, transcript and user profile travel as A2A request metadata; trace context travels as headers (see [Observability](#observability-langfuse)).
- `server/api/` around the workflow:
  - `sse.py` (`EventMapper`) turns workflow events into SSE events;
  - `a2ui.py` builds A2UI surfaces from tool results ([Generative UI and Checkout](#generative-ui-and-checkout));
  - `suggestions.py` + `suggestion_playbook.py` generate three customer-voice reply chips with Gemini from the journey stage;
  - `background.py` runs the warm-up at session start and the on-demand email dispatch;
  - `feedback.py` turns UI thumbs into Langfuse scores;
  - `payment_methods.py` forwards the secure payment form to the payment service.

**A2A agent services (10 private Cloud Run services `csa-agent-*`)**

- Every `server.py` is `app = create_a2a_app(root_agent, ...)`. That call builds the ADK `App` (compaction + cache), a `Runner` with `DatabaseSessionService`, an a2a-sdk `DatabaseTaskStore` (table `a2a_tasks`), the `to_a2a(...)` Starlette app with the agent card derived from `PUBLIC_URL`, `GET /healthz`, tracing (`TraceContextMiddleware`, `TelemetryFlushPlugin`) and any `extra_routes`. At startup it sends a background `GET` to each MCP dependency so a scaled-to-zero tool service starts with its agent.
- Every agent attaches `before_agent_callback=import_forwarded_context`, which copies the forwarded journey keys, `journey_transcript`, `user_profile` and today's date into its own session state. It also attaches `after_tool_callback=export_context_delta`, which appends `_context_update` to tool results that changed a journey key.
- **Tool placement:**
  - Six agents run deterministic tools in-process against PostgreSQL through `sales_common.db` (psycopg pool): discovery, offer management, order, payment, service fulfillment, and customer communication.
  - `serviceability_agent`, `product_agent` and `faq_agent` hold no in-process tools. They consume the tool services through `McpToolset` (streamable HTTP, service ID tokens): serviceability uses the serviceability service; product uses its 8 catalog tools; `faq_agent` uses only the catalog service's `search_faq` (RAG over `services/catalog/data/faq_docs`) and answers only from retrieved passages.
  - `greeting_agent` is prompt-only.
- `serviceability_agent` stores each check in `serviceability_checks` (after-tool callback), so a returning customer's recent check is reused.
- `payment_agent` also serves `POST /payment-methods` (model-free tokenization for the secure form). It never asks for card data in chat.
- `customer_communication_agent` delivers the notification outbox: `POST /dispatch` (no model, called by the gateway when a turn queues a notification) and a background loop every `NOTIFY_POLL_SECONDS` (default 10). Both claim `pending` rows in `seq` order with `FOR UPDATE SKIP LOCKED`, de-duplicate via `dedup_cache`, and send email by SMTP or simulate delivery.

**REST + MCP tool services (private `csa-catalog`, `csa-serviceability`)**

- Each service has the layers `app.py` (FastAPI `/api/v1`), `mcp_server.py` (`MCPServer` mounted at `/mcp` with `stateless_http=True`, `json_response=True`), `core.py` (pure functions returning pydantic models), and `repository.py` (psycopg).
- **catalog:** 9 MCP tools: 7 over the `products` table, `search_product_knowledge` and `search_faq`. RAG uses ChromaDB with one shared `all-MiniLM-L6-v2` embedder on CPU over two collections, `product_knowledge` and `faq_knowledge`. Both are built into the image and rebuilt on start when empty.
- **serviceability:** 6 MCP tools over `coverage_zones`, address validation and normalization, and an optional GIS client.

**PostgreSQL 16** is the single system of record: migration-managed business tables, ADK-created session tables, and a2a-sdk task storage. Table ownership is documented in `db/README.md`.

### Request Flow Sequence

Critical use case: **company registration with an automatic serviceability handoff in one turn.**

```mermaid
sequenceDiagram
    autonumber
    participant B as Browser
    participant GW as Gateway /api/chat
    participant WF as sales_journey Workflow
    participant R as route_intent + Gemini
    participant D as discovery_agent A2A
    participant CB as ContextBridgePlugin
    participant HP as HandoffPolicyNode
    participant S as serviceability_agent A2A
    participant MCP as serviceability MCP /mcp/
    participant PG as PostgreSQL 16

    B->>GW: POST /api/chat Bearer token, message Register Acme Corp at 100 Congress Ave Austin TX 78701
    GW->>PG: verify itsdangerous token, check revoked_sessions
    GW-->>B: SSE progress routing
    GW->>WF: Runner.run_async with DatabaseSessionService session, chat_turn root span
    WF->>PG: prepare_turn search_memory in adk_memories
    WF->>R: router input with journey flags and memories
    R-->>WF: RouteDecision target discovery_agent
    WF->>D: dispatch, A2A SendMessage with journey metadata, x-csa trace headers and ID token
    D->>D: import_forwarded_context into agent session state
    D->>PG: add_new_company INSERT accounts and contacts
    D-->>WF: function_response with _context_update customer_context, then reply text
    WF->>CB: on_event_callback for each remote event
    CB->>PG: persist event with state_delta customer_context
    GW-->>B: SSE activity_update, a2ui contact card and token events
    WF->>HP: discovery reply
    HP->>HP: customer has zip_code, contact saved, no serviceability_context, hops 0
    HP->>S: A2A SendMessage Check service availability for this address
    GW-->>B: SSE progress agent serviceability_agent
    S->>MCP: McpToolset tools/call check_service_availability
    MCP->>PG: SELECT coverage_zones WHERE zip_code 78701
    MCP-->>S: structuredContent serviceable, available_products
    S->>PG: after-tool callback INSERT serviceability_checks
    S-->>WF: function_response with _context_update serviceability_context, reply text
    WF->>CB: merge serviceability_context into gateway state
    WF->>HP: serviceability reply, no rule matches
    HP->>WF: route to finish_turn, store user:customer_id and user:company_name
    GW-->>B: SSE a2ui serviceability card, token, progress suggestions, suggestions, done with trace_id
    GW->>PG: background add_session_to_memory into adk_memories
```

**Flow notes:**

- Steps 8 and 17 are separate A2A calls. The remote context id is the gateway session id, so each agent keeps one stable remote session per gateway session.
- Remote agents cannot return `state_delta` across A2A. Their `function_response` parts carry `_context_update`, and `ContextBridgePlugin` writes it into the gateway event's `state_delta` before `HandoffPolicyNode` reads state.
- `api/sse.py` (`EventMapper`) emits `token` only for events authored by domain agents and de-duplicates repeated final texts per author. `activity_update`, `cart_update`, `structured_card` and `a2ui` payloads are derived from tool responses; payment tokens are stripped from every payload.
- When a new company is registered without a contact email, the coverage handoff waits until the customer saves the contact card.
- Retryable Gemini errors (`429`, `503`) are retried up to 3 times (2 s, 5 s, 10 s) when no domain event has been seen yet. Otherwise the client receives a service-specific `error` event followed by `done`.

### Generative UI and Checkout

The gateway renders the journey as **A2UI 1.0 surfaces**: UI described as data, rendered in the browser by CopilotKit's standard catalog. No model writes a card.

- **Built from tool results.** `server/api/a2ui.py` maps tool results and journey state to surfaces: contact, serviceability, products, quote, cart, order, installation slots and appointment, payment methods (with `SecurePaymentForm`), and receipt. Each is streamed as an `a2ui{surface_id, kind, tool, author, operations}` event.
- **Buttons are messages.** A button calls `sendChatMessage({message, surface, button})`, which sends the customer's next message. The UI then marks that surface as done (`client/src/a2ui/actedSurface.js`): the chosen button is highlighted, the rest are disabled, and a status badge says what happened. A click while a reply is streaming is queued until the reply ends. Placing an order or booking an installation without a click closes the open cart, quote, contact or scheduling cards.
- **Guided checkout.** Quote → cart → order → installation slots (shown automatically by the order → fulfillment handoff) → payment (fulfillment → payment handoff) → provisioning (payment → fulfillment handoff) → activation, in one conversation.
- **Secure payment.** The payment card's form posts to `POST /api/payment-methods`. The gateway takes `customer_id` from session state and forwards the request to the payment service's model-free `POST /payment-methods`, which tokenizes the method and returns only masked details. The model sees only the saved token's masked summary.
- **Suggestions and progress.** After each turn, three customer-voice reply chips (`suggestions`) are generated from the journey stage. During a turn, `progress{stage: routing|agent|retrying|suggestions, agent?}` drives a status line with the elapsed time and a cold-start note after 10 s.
- **Warm-up and email.** `POST /api/session` starts a background warm-up of every agent (at most once per `WARMUP_INTERVAL_S`, 300 s). When a turn queues a notification, the gateway calls `POST /dispatch` on the communication service and reports delivery status in the activity panel.

### Observability (Langfuse)

Tracing is opt-in: it is on in every service when `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` are set. Local runs, docker compose, Cloud Run and eval runs all report to the same Langfuse Cloud project, separated by the `langfuse.environment` tag (`local`, `docker`, `gcp`, `eval`).

```mermaid
graph LR
    subgraph SVCS ["Our services"]
        GW["Gateway<br/>chat_turn root span, router, suggestions"]
        AG["10 agent services<br/>agent, LLM and tool spans"]
        TS["catalog, serviceability<br/>tools/call spans"]
    end

    subgraph PIPE ["sales_common.telemetry, in every process"]
        P1["GoogleADKInstrumentor<br/>OpenInference"]
        P2["LangfuseAttributesProcessor<br/>session, user, env, release"]
        P3["FilteringMaskingExporter<br/>mask card, CVV, account; drop noise"]
        P4["BatchSpanProcessor + OTLP/HTTP<br/>flush before each response"]
    end

    subgraph LF ["Langfuse Cloud (managed)"]
        WEB["Langfuse Web<br/>/api/public/otel/v1/traces, UI, APIs"]
        S3[("S3 / blob<br/>raw event batches")]
        REDIS[("Redis / Valkey<br/>ingest queue, cache")]
        WORKER["Langfuse Worker<br/>async processing, evals"]
        CH[("ClickHouse<br/>traces, observations, scores")]
        LPG[("PostgreSQL<br/>projects, keys, prompts, datasets")]
    end

    GW -->|A2A, x-csa-traceparent + baggage| AG
    AG -->|MCP, context in _meta| TS
    GW & AG & TS --> P1 --> P2 --> P3 --> P4
    P4 -->|OTLP over HTTPS, Basic auth| WEB
    WEB -->|1 store batch| S3
    WEB -->|2 queue reference| REDIS
    REDIS -->|3 job| WORKER
    S3 -->|4 read batch| WORKER
    WORKER -->|5 write| CH
    WEB -->|read| CH
    WEB -->|read, write| LPG
```

- **One trace per turn.** The gateway's `chat_turn` span is a true root (input, output, answering agents as tags, hops and retries as metadata). On each A2A call the gateway sends the trace context as `traceparent`/`baggage` plus private copies `x-csa-traceparent`, `x-csa-tracestate` and `x-csa-baggage`; agents extract only the private copies. Cloud Run's front end adds or rewrites `traceparent` on every request and usually marks it unsampled, so trusting it would drop spans. For the same reason the sampler records every span whatever an incoming context says (`ALWAYS_RECORD`). Agents pass the context on to tool services in the MCP request's `_meta`.
- **What is recorded.** ADK agent runs, workflow nodes, Gemini generations (model, tokens), tool calls and MCP `tools/call` spans, plus the gateway's suggestion generation. MCP protocol chatter and a2a-sdk internals are dropped before export.
- **Privacy.** Card numbers (Luhn-checked), CVVs and account/routing numbers are replaced with `[REDACTED_…]` before export; `LANGFUSE_CAPTURE_CONTENT=false` drops all prompts, replies and tool arguments.
- **Delivery on Cloud Run.** `TELEMETRY_FLUSH_PER_REQUEST=true` flushes pending spans before the final response chunk (bounded by `TELEMETRY_FLUSH_TIMEOUT_MS`), and agents also flush after every agent run, because Cloud Run throttles CPU once a response is sent. Export failures are logged as warnings, never raised.
- **Feedback and evals.** UI thumbs become a Langfuse `user_feedback` score on the turn's trace (`done` carries `trace_id` and a signed `feedback_token`). `scripts/eval.sh --langfuse` syncs golden-eval runs into Langfuse datasets and experiments.
- **Inside Langfuse.** Langfuse runs as a managed service. Its Web container receives the OTLP batch, stores it in S3 and queues a reference in Redis; the Worker processes it and writes traces, observations and scores to ClickHouse. The UI and APIs read ClickHouse and PostgreSQL (projects, users, API keys, prompts, datasets).

### Technology Stack

**Runtime & Languages:**

- Python 3.12 (`python:3.12-slim` images; `requires-python >=3.11`)
- Google ADK 2.10.0 (`google-adk[a2a,mcp,db]==2.10.0`): `Workflow`, `Node`, `App`, `RemoteA2aAgent`, `to_a2a`, `McpToolset`, `DatabaseSessionService`
- a2a-sdk 1.2 (JSON-RPC server/client, `DatabaseTaskStore`)
- mcp 2.2 (`mcp.server.mcpserver.MCPServer`, streamable HTTP transport)
- FastAPI (>=0.115) with uvicorn, and pydantic 2
- google-genai 2.x (router and suggestion generation), httpx
- React 19, Vite 6, Tailwind CSS 3.4, CopilotKit 1.85 with the A2UI 1.0 standard catalog (built in a Node 20 stage of the gateway image)

**Data Storage:**

- PostgreSQL 16 (`postgres:16` locally; Cloud SQL `POSTGRES_16`, `db-f1-micro`, instance `csa-db`)
- SQLAlchemy 2.1 + asyncpg 0.31 + greenlet 3 for ADK sessions, A2A tasks and memory (one async engine per process, `NullPool` by default)
- psycopg 3.3 + psycopg_pool for deterministic tools, migrations and token revocation (pool 0–2 per process)
- ChromaDB 1.x persistent index at `CHROMA_PATH` (catalog service only; collections `product_knowledge` and `faq_knowledge`)

**Infrastructure:**

- Docker: one image per service, built from the repository root; non-root user `10001`
- Google Cloud Run (gen2, 1 vCPU; 1 GiB, or 2 GiB for catalog; min 0, max 3 instances), 13 services + Cloud Run job `csa-db-init`
- Cloud SQL, Secret Manager, Artifact Registry (`sales-agent-repo`), Cloud Build (`E2_HIGHCPU_8`)
- Docker Compose (local), `scripts/*.sh` driven by `scripts/services.conf`

**AI/ML Services:**

- Google Gemini (`GEMINI_MODEL`, `gemini-3-flash-preview` in scripts) for the router, suggestions and all 10 agents (`ResilientGemini` retries an empty response once)
- sentence-transformers `all-MiniLM-L6-v2` embeddings on CPU-only PyTorch (catalog image only)
- ADK context compaction, Gemini context caching, and `PostgresMemoryService` full-text memory
- Golden evals (`scripts/eval.sh`) with real Gemini as model and judge

**Monitoring & Security:**

- OpenTelemetry SDK + `openinference-instrumentation-google-adk` 1.1.6, OTLP/HTTP to Langfuse Cloud ([Observability](#observability-langfuse))
- Python logging to stdout (Cloud Logging) with a `[service]` prefix; masked DB URLs; delegation audit log in `ContextBridgePlugin`
- `/health` and `/healthz` endpoints (503 when PostgreSQL is unreachable) used by compose health checks
- Browser sessions: `itsdangerous.URLSafeTimedSerializer` signed tokens (`{sid, uid}`, 60 min default) and a `revoked_sessions` table
- Service-to-service: Google-signed ID tokens (`SERVICE_AUTH=gcp_id_token`, cached 55 min) with Cloud Run `roles/run.invoker`
- Per-session in-memory token-bucket rate limit (20/min, 200/h, burst 5), CORS allow-list, Gemini safety settings, payment-data masking in chat, SSE payloads and traces

## System Data Models

### Data Model ER Diagram

One PostgreSQL 16 database (`csa`) holds the tables of six migrations:

- the sales schema (`001_sales_schema.sql`, 19 tables)
- the catalog (`002_catalog.sql`)
- platform tables (`003_platform.sql`: `adk_memories`, `revoked_sessions`)
- coverage (`004_coverage.sql`)
- the outbox order column (`005_notifications_seq.sql`: `notifications.seq`)
- stored serviceability checks (`006_serviceability_checks.sql`)

Library-created tables sit beside them: ADK `sessions`, `events`, `app_states`, `user_states` and `adk_internal_metadata`, plus a2a-sdk `a2a_tasks`. The diagram shows the core entities. `spend`, `insights`, `actions`, `payment_rate_limit`, `app_states` and `adk_internal_metadata` are omitted for readability.

```mermaid
erDiagram
    accounts {
        text company_name PK "column Company Name"
        text customer_id "CUST id, indexed"
        text zip_code
        text industry "column Industry"
        text existing_customer
        text created_at "ISO-8601 TEXT"
    }
    contacts {
        text company_name FK "column Company Name"
        text name
        text email
        text role_in_decision_making
    }
    opportunities {
        text company_name FK
        text stage
        float bant_score_0to100
        text bant_priority_bucket
    }
    quotes {
        text offer_id PK
        text customer_id
        text items_json "JSON line items"
        float total_price
        float monthly_total
        text status "active, ordered, expired"
        text expires_at "created plus 30 days"
    }
    carts {
        text cart_id PK
        text customer_id
        float total_amount
        text status
        text expires_at "created plus 24 h"
    }
    cart_items {
        bigint id PK
        text cart_id FK
        text service_type "SKU id"
        float price
        int quantity
    }
    orders {
        text order_id PK
        text customer_id
        text offer_id FK
        text status "draft, pending_payment, paid, cancelled, escalated"
        float total_amount
        text expires_at "created plus 48 h"
    }
    order_items {
        bigint id PK
        text order_id FK
        text service_type
        float subtotal
    }
    payments {
        text payment_id PK
        text order_id FK
        text idempotency_key UK
        float amount
        text status "initiated, processing, completed, failed"
        int credit_score
    }
    payment_events {
        text event_id PK
        text payment_id FK
        text from_status
        text to_status
    }
    customer_payment_methods {
        text method_id PK
        text customer_id
        text token UK "tokenized, no PAN"
        text last_four
    }
    fulfillments {
        text fulfillment_id PK
        text order_id FK
        text appointment_date
        text circuit_id
        text status "scheduled, dispatched, activated"
    }
    customer_master {
        text customer_id PK
        text company_name
        text first_order_id FK
        text contracted_products "JSON list"
        float monthly_revenue
    }
    notifications {
        text notification_id PK "NTF id"
        bigint seq "insertion order"
        text notification_type
        text recipient_email
        text metadata_json "JSON template and args"
        text customer_id
        text order_id
        text status "pending, sent, simulated, failed"
        int attempts
    }
    dedup_cache {
        text dedup_key PK
        text sent_at
    }
    products {
        text product_id PK "uppercase SKU"
        text product_name
        text category
        text technology
        text speeds "JSONB"
        text features "JSONB"
        boolean available
        float unit_price "NUMERIC 10,2 internal only"
        text family
    }
    coverage_zones {
        text zip_code PK "5 digits"
        text city
        text state
        boolean serviceable
        text infrastructure_type
        text infrastructure "JSONB"
        int max_speed_mbps
        text available_products "JSONB SKU ids"
    }
    serviceability_checks {
        bigint id PK
        text customer_id
        text zip_code
        boolean is_serviceable
        text result_json "full check result"
        text checked_at "ISO-8601 TEXT"
    }
    sessions {
        varchar app_name PK
        varchar user_id PK "web:uuid4"
        varchar id PK
        text state "JSON session state"
        datetime update_time
    }
    events {
        varchar id PK
        varchar app_name FK
        varchar user_id FK
        varchar session_id FK
        varchar invocation_id
        text event_data "JSON content and actions"
        datetime timestamp
    }
    user_states {
        varchar app_name PK
        varchar user_id PK
        text state "JSON user scope keys"
    }
    adk_memories {
        bigint id PK
        text app_name
        text user_id
        text session_id
        text event_id "unique per app and user"
        text text
        text tsv "TSVECTOR, GIN index"
    }
    revoked_sessions {
        text session_id PK
        datetime revoked_at
    }
    a2a_tasks {
        varchar id PK
        varchar context_id "gateway session id"
        text status "JSON TaskStatus"
        text history "JSON messages"
        text artifacts "JSON"
    }

    accounts ||--o{ contacts : "has"
    accounts ||--o{ opportunities : "qualified by"
    accounts ||--o{ quotes : "customer_id logical ref"
    accounts ||--o{ serviceability_checks : "customer_id logical ref"
    quotes ||--o{ orders : "converted to"
    carts ||--o{ cart_items : "contains"
    orders ||--o{ order_items : "contains"
    orders ||--o{ payments : "paid by"
    payments ||--o{ payment_events : "audited by"
    accounts ||--o{ customer_payment_methods : "customer_id logical ref"
    orders ||--o{ fulfillments : "fulfilled by"
    orders ||--o| customer_master : "first order activates"
    orders ||--o{ notifications : "order_id outbox rows"
    products }o--o{ coverage_zones : "SKU ids in available_products"
    products }o--o{ quotes : "SKU ids in items_json"
    sessions ||--o{ events : "has"
    sessions }o--|| user_states : "shares user scope"
    sessions ||--o{ adk_memories : "saved to memory"
    sessions ||--o| revoked_sessions : "revoked by"
    sessions ||--o{ a2a_tasks : "context_id per agent"
```

### Data Model Explanation

**Table ownership (writer services, from `db/README.md`):**

| Tables | Owner | Other writers (intentional; `mcp-remaining-domains` was decided against) |
|---|---|---|
| `accounts`, `contacts`, `spend`, `opportunities`, `insights`, `actions` | `discovery_agent` | `service_fulfillment_agent` (`accounts`) |
| `quotes` | `offer_management_agent` | `order_agent` (status via `sales_common.repositories.quotes.mark_ordered`), gateway maintenance (expiry) |
| `carts`, `cart_items`, `orders`, `order_items` | `order_agent` | `payment_agent`, `service_fulfillment_agent` (`orders.status`), gateway maintenance |
| `payments`, `payment_events`, `payment_rate_limit`, `customer_payment_methods` | `payment_agent` (including `POST /payment-methods`) | none |
| `fulfillments`, `customer_master` | `service_fulfillment_agent` | none |
| `notifications`, `dedup_cache` | `customer_communication_agent` (dispatcher) | all producers insert `pending` rows (outbox) |
| `serviceability_checks` | `serviceability_agent` (after-tool callback) | none (read by discovery through `customer_state`) |
| `products` | catalog service | none |
| `coverage_zones` | serviceability service | none |
| `adk_memories`, `revoked_sessions` | gateway | none |
| `sessions`, `events`, `app_states`, `user_states`, `a2a_tasks` | every agent service + gateway | rows keyed by app name |

**Data flow and formats:**

- **Sales schema conventions:**
  - `%s` placeholders (psycopg 3)
  - upserts with `ON CONFLICT`
  - identity columns for generated ids
  - timestamps as ISO-8601 `TEXT`
  - Discovery uses quoted column names such as `"Company Name"`

  Most cross-domain links are logical (`customer_id`, `company_name`). The declared foreign keys are: `cart_items`/`order_items` to their parents, `orders.offer_id` to `quotes`, `payments`/`fulfillments` to `orders`, `payment_events` to `payments`, and `customer_master.first_order_id` to `orders`. A partial unique index (`uq_payments_order`) allows only one `processing`/`completed` payment per order.
- **Notification outbox.** Offer, order, payment, fulfillment and gateway maintenance call `sales_common.notifications.enqueue(...)` inside their own business transaction. It inserts a `notifications` row with `status='pending'` and `metadata_json = {"template": <type>, "args": {...}}`. Producer tools return the `notification_id`. The communication service claims pending rows in `seq` order with `FOR UPDATE SKIP LOCKED`, renders them with its own templates, and marks them `sent`, `simulated` or `failed`. This runs on demand (`POST /dispatch`, called by the gateway) and in a background loop. `dedup_cache` suppresses duplicate sends.
- **Catalog and coverage.** `products` (16 SKUs) and `coverage_zones` (38 ZIPs) are seeded from `db/seed/002_catalog.sql` and `db/seed/003_coverage.sql`. JSONB holds speeds, features, infrastructure, and available SKU lists. `unit_price` and `family` are internal and are never disclosed by the catalog API.
- **Serviceability checks.** Every `check_service_availability` result is stored in `serviceability_checks`. For a returning customer, discovery reuses a check of the account address made within `SERVICEABILITY_REUSE_DAYS` (default 30) instead of running a new one.
- **Vector data.** Two markdown corpora in git are embedded with `all-MiniLM-L6-v2` into a persistent ChromaDB index owned by the catalog service: product documents (`services/catalog/data/product_docs/`, served by `search_product_knowledge` and `GET /api/v1/knowledge/search`) and FAQ/policy documents (`services/catalog/data/faq_docs/`, served by `search_faq` and `GET /api/v1/faq/search`). The FAQ corpus holds the only facts the FAQ agent may state. The index is built into the image, read-only at runtime, and rebuilt on start when a collection is empty.
- **ADK sessions and state.** Each service's `DatabaseSessionService` keys sessions by `(app_name, user_id, id)`. In the gateway, `user_id` is `web:<csa_uid>` from the browser's localStorage, and `id` is the server-generated session id. Agent services key their own sessions by A2A context id, which is the gateway session id.
- **Journey context state keys (gateway session scope):**
  - the six journey keys `customer_context` (including the saved `contact`), `serviceability_context`, `offer_context`, `order_context`, `payment_context` and `returning_customer_context`, forwarded to agents as A2A metadata and returned through `_context_update`
  - workflow bookkeeping keys such as `turn_user_message`, `handoff_hops`, `last_agent`, `last_reply`, `transcript` (at most 2,000 characters), `a2a_outbound_message`, and the handoff triggers `registration_waiting_for_contact`, `order_waiting_for_contact`, `order_created_order`, `appointment_confirmed_order`, `installation_scheduled_order`, `payment_completed_order` and `returning_acknowledged_customer`
  - user-scope keys `user:customer_id` and `user:company_name` (stored in `user_states`, visible to later sessions of the same browser)
  - agent-side keys `journey_transcript`, `user_profile`, `gateway_session_id` and `current_date`, written by `import_forwarded_context`
- **Long-term memory.** After each completed turn the gateway calls `PostgresMemoryService.add_session_to_memory` in the background. It upserts non-partial text events into `adk_memories`, de-duplicated on `(app_name, user_id, event_id)`. `prepare_turn` searches memory with `websearch_to_tsquery` ranking over the generated `tsv` column (GIN index), always filtered by `(app_name, user_id)` and limited to 5 results.
- **Migrations.** `python -m sales_common.migrate --seed` applies `db/migrations/*.sql` and `db/seed/*.sql` in lexical order, one transaction per file, under a PostgreSQL advisory lock. Applied files are recorded in `schema_migrations` and `seed_versions`.

## API Endpoints

### Core API Routes

**Public API Endpoints (gateway `csa-gateway`, `--allow-unauthenticated`):**

- `POST /api/session` - Create a session. Optional body `{"client_id": "<uuid4>"}`; returns `{session_id, token}`, creates the ADK session, and starts the background agent warm-up (USER_FACING)
- `DELETE /api/session` - Revoke the caller's session (`Authorization: Bearer <token>`); inserts into `revoked_sessions` (USER_FACING)
- `POST /api/chat` - SSE chat turn. Body `{"message": "..."}` with a maximum of 4,000 characters, plus the Bearer token; streams `token`, `activity_update`, `structured_card`, `a2ui`, `progress`, `cart_update`, `suggestions`, `done` (with `trace_id` and `feedback_token` when tracing is on) and `error` events. Returns 401 on a bad token and 429 on rate limit (USER_FACING)
- `POST /api/feedback` - `{trace_id, feedback_token, value: up|down}` → Langfuse score `user_feedback` on the turn's trace; 404 when tracing is off (USER_FACING)
- `POST /api/payment-methods` - Secure payment form → payment service `POST /payment-methods`; `customer_id` comes from session state; masked response (USER_FACING)
- `GET /health` (alias `GET /healthz`) - Liveness plus a PostgreSQL ping; 503 when degraded (USER_FACING / ops)
- `GET /api/session/health` - Session API liveness (USER_FACING / ops)
- `GET /api/debug/session` - The caller's own ADK session state; available only when `DEBUG=true` and requires the Bearer token (developer only)
- `POST /api/client-log` - Browser console forwarding to `logs/frontend.log` (Bearer token required, rate-limited, control characters stripped; `LOG_DIR` overrides the directory)
- `GET /assets/*`, `GET /{path}` - Built React SPA (`client/dist`)

**Internal API Endpoints: A2A agent services (private, `roles/run.invoker` for `csa-gateway` SA):**

Every agent service built by `create_a2a_app` exposes the same three routes:

- `GET /.well-known/agent-card.json` - Agent Card: name, description, skills, and the RPC URL derived from `PUBLIC_URL` (SYSTEM_INTERNAL)
- `POST /` - A2A JSON-RPC 2.0 endpoint (`SendMessage` / `SendStreamingMessage` / `GetTask`, plus the legacy `message/send` aliases). Request metadata carries `journey.context`, `journey.session_ref`, `journey.transcript` and `journey.user_profile`; headers carry service auth and `x-csa-traceparent` / `x-csa-baggage` (SYSTEM_INTERNAL)
- `GET /healthz` - 200 or 503 depending on the PostgreSQL ping (SYSTEM_INTERNAL)

Two agents add a model-free REST route: `POST /payment-methods` (payment) and `POST /dispatch` (customer communication; returns `{processed, sent, simulated, deduped, retrying, failed}`).

| A2A agent name | Service | Local port | Tool surface |
|---|---|---|---|
| `discovery_agent` | `csa-agent-discovery` | 8201 | In-process PostgreSQL tools: company search and profile, registration, contacts, insights, BANT opportunity, `check_customer_state` (13 tools) |
| `serviceability_agent` | `csa-agent-serviceability` | 8202 | `McpToolset` from `SERVICEABILITY_MCP_URL` (6 tools) |
| `product_agent` | `csa-agent-product` | 8203 | `McpToolset` from `CATALOG_MCP_URL`, filtered to its 8 tools |
| `offer_management_agent` | `csa-agent-offer` | 8204 | In-process pricing tools (`generate_offer_quote`, `find_best_bundle_offer`, `get_quote_details`, `get_existing_quotes`) |
| `order_agent` | `csa-agent-order` | 8205 | Cart, order and contract tools (11 tools) |
| `payment_agent` | `csa-agent-payment` | 8206 | Credit, payment-method, payment and billing tools (10 tools) + `POST /payment-methods` |
| `service_fulfillment_agent` | `csa-agent-fulfillment` | 8207 | Scheduling, equipment, installation, activation and test tools (13 tools) |
| `customer_communication_agent` | `csa-agent-communication` | 8208 | Notification tools (8 tools) + outbox dispatcher, `POST /dispatch` |
| `greeting_agent` | `csa-agent-greeting` | 8209 | None (prompt-only) |
| `faq_agent` | `csa-agent-faq` | 8210 | `McpToolset` from `CATALOG_MCP_URL`, `search_faq` only |

**Data Processing: catalog service (`csa-catalog`, private, invoker `csa-agents` SA):**

- `GET /api/v1/products?category=` - List available products (category aliases accepted)
- `GET /api/v1/products/search?speed=&technology=` - Numeric speed and technology search
- `GET /api/v1/products/best-value?category=` - Highest-throughput product in a category (no budget parameter: pricing is not disclosed by the catalog)
- `GET /api/v1/categories` - Product categories
- `POST /api/v1/products/compare` - Compare 2 to 5 products; names the fastest
- `GET /api/v1/products/ID` - Product detail by case-insensitive id; never includes price fields
- `GET /api/v1/products/ID/alternatives?criteria=` - Alternative products
- `GET /api/v1/knowledge/search?q=&top_k=` - Product RAG passages (`available: false` when the index is down)
- `GET /api/v1/faq/search?q=&top_k=` - FAQ/policy RAG passages
- `POST /mcp/` - MCP streamable HTTP (stateless, JSON responses) with 9 tools: `list_available_products`, `get_product_by_id`, `search_products_by_criteria`, `get_product_categories`, `compare_products`, `suggest_alternatives`, `get_best_value_product`, `search_product_knowledge`, `search_faq`
- `GET /healthz`

**Data Processing: serviceability service (`csa-serviceability`, private, invoker `csa-agents` SA):**

- `POST /api/v1/addresses/validate` - Parse and validate a free-form US address
- `POST /api/v1/addresses/normalize` - Normalize a structured address
- `POST /api/v1/serviceability/check` - Coverage lookup from `coverage_zones`, or the GIS API when `USE_MOCK_DATA=false`; returns `serviceable`, infrastructure, `max_speed_mbps` and `available_products`
- `GET /api/v1/infrastructure/TECHNOLOGY?zone=` - Infrastructure details by technology (`zone` is documented as ignored)
- `GET /api/v1/coverage-zones` - Coverage zone summary
- `POST /mcp/` - MCP streamable HTTP with 6 tools: `validate_and_parse_address`, `normalize_address`, `extract_zip_code`, `check_service_availability`, `get_infrastructure_by_technology`, `get_coverage_zones`
- `GET /healthz`

**Authentication & User Management:**

- **Browser to gateway:** `Authorization: Bearer <itsdangerous URLSafeTimedSerializer token>` over `{sid, uid}` with salt `csa-session-v1` and a maximum age of `SESSION_TOKEN_EXPIRY_MIN` (default 60). The token is verifiable by any gateway instance and is rejected when its `sid` is in `revoked_sessions`.
- **Service to service:** with `SERVICE_AUTH=gcp_id_token`, `sales_common.auth` attaches a Google-signed ID token whose audience is the target base URL. It is applied through the `ServiceAuth` httpx auth flow on `RemoteA2aAgent` (card fetch and JSON-RPC), `sales_common.auth.service_headers` on the gateway's REST calls (`/payment-methods`, `/dispatch`, warm-up) and the `header_provider` on `McpToolset`. With `SERVICE_AUTH=none` (local compose), no credentials are sent.

**AI/ML and Observability Integration:**

- `POST https://generativelanguage.googleapis.com/.../models/GEMINI_MODEL:generateContent` (and streaming) - Router, suggestions and all agents via ADK / google-genai, with HTTP retries of 3 attempts and a 2 s initial delay (EXTERNAL)
- Gemini context caching (`cachedContents`) for stable `static_instruction` prefixes of at least 4,096 tokens (EXTERNAL)
- `POST {LANGFUSE_BASE_URL}/api/public/otel/v1/traces` - OTLP/HTTP span export from every service, Basic auth, `x-langfuse-ingestion-version: 4` (EXTERNAL)
- `POST {LANGFUSE_BASE_URL}/api/public/scores` - UI feedback scores from the gateway (EXTERNAL)

## Deployment Architecture

`scripts/services.conf` is the single service manifest (`name|dir|module|port|kind|cloud_run_name|a2a_name|mcp_deps`). `start_local.sh`, `stop_local.sh` and `deploy_cloud.sh` iterate it in dependency order (tools, then agents, then gateway), and `docker-compose.yml` mirrors it. Every image builds from the repository root on `python:3.12-slim` with `pip install ./libs/sales_common ./<ServiceDir>`, runs as non-root user `10001`, and starts `uvicorn <module>:app --port ${PORT}`. The gateway image adds a Node 20 stage for the React build and bundles `db/` so it can run migrations. The catalog image adds CPU-only PyTorch, pre-stages `all-MiniLM-L6-v2`, and builds the Chroma index for both corpora at build time.

### Local Deployment

| Mode | Command | Topology |
|---|---|---|
| Containers | `cp .env.example .env && docker compose up --build` | `postgres:16` (volume `pgdata`), one-shot `db-init` (`python -m sales_common.migrate --seed` in the gateway image), `catalog` :8101, `serviceability` :8102, 10 agents :8201-8210, `gateway` :8000. All run on the private bridge network `csa` with `SERVICE_AUTH=none`; only the gateway port is published. Health checks poll `/healthz`, and the gateway waits for all agents to be healthy. Traces are tagged `docker`. |
| Native processes | `scripts/setup_local.sh`, `scripts/db.sh up`, then `scripts/start_local.sh [--only ...]` | venv with editable installs, PostgreSQL in Docker (container `csa-postgres`), migrations + seed, services started in manifest order against `DATABASE_URL`, Vite dev UI on :3000. Logs go to `logs/<name>.log` and PIDs to `logs/pids/`. `stop_local.sh` kills only recorded PIDs. Traces are tagged `local`. |
| Database ops | `scripts/db.sh up / down / migrate / seed / reset --yes` | `reset` requires `--yes` |
| Verification | `pytest tests/integration` with `TEST_DATABASE_URL`; `python scripts/e2e_test.py --base-url <gateway>` | `test_local_stack.py` starts 2 tools + 10 agents + gateway as processes on ports 18xxx with real PostgreSQL, A2A and MCP, and a scripted fake LLM. `e2e_test.py` runs a 5-step journey against a live gateway. |

### GCP Cloud Run Deployment

```mermaid
graph TD
    USER["👤 Browser<br/>public internet"]

    subgraph BUILD ["🏗️ Build and Registry"]
        CBUILD["Cloud Build<br/>E2_HIGHCPU_8, parallel image builds"]
        AR["Artifact Registry<br/>sales-agent-repo"]
    end

    subgraph RUN ["☁️ Cloud Run us-central1 - gen2, 1 vCPU, min 0, max 3"]
        GW["csa-gateway<br/>SA csa-gateway, public, 1Gi"]
        AGENTS["csa-agent-* x10<br/>SA csa-agents, private, 1Gi"]
        CAT["csa-catalog<br/>SA csa-tools, private, 2Gi"]
        SVC["csa-serviceability<br/>SA csa-tools, private, 1Gi"]
        JOB["Job csa-db-init<br/>gateway image, migrate --seed"]
    end

    SQL[("💾 Cloud SQL csa-db<br/>POSTGRES_16, db-f1-micro, database csa")]
    SM["🔐 Secret Manager<br/>DB_PASSWORD, GOOGLE_API_KEY, SESSION_SECRET_KEY,<br/>SMTP_USER, SMTP_PASSWORD,<br/>LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY"]
    GEMINI(("🌐 Gemini API"))
    LANGFUSE(("📈 Langfuse Cloud"))
    SMTP(("📧 SMTP"))

    CBUILD -->|docker push| AR
    AR -->|image pull| GW
    AR -->|image pull| AGENTS
    AR -->|image pull| CAT
    USER -->|HTTPS, allUsers invoker| GW
    GW -->|A2A + REST HTTPS + ID token, run.invoker csa-gateway| AGENTS
    AGENTS -->|MCP HTTPS + ID token, run.invoker csa-agents| CAT
    AGENTS -->|MCP HTTPS + ID token, run.invoker csa-agents| SVC
    GW -->|unix socket /cloudsql| SQL
    AGENTS -->|unix socket /cloudsql| SQL
    CAT -->|unix socket /cloudsql| SQL
    SVC -->|unix socket /cloudsql| SQL
    JOB -->|unix socket /cloudsql| SQL
    SM -->|secretAccessor per SA| GW
    SM -->|secretAccessor per SA| AGENTS
    SM -->|secretAccessor per SA| CAT
    GW -->|HTTPS| GEMINI
    AGENTS -->|HTTPS| GEMINI
    AGENTS -->|SMTP 587| SMTP
    GW -->|OTLP HTTPS| LANGFUSE
    AGENTS -->|OTLP HTTPS| LANGFUSE
    CAT -->|OTLP HTTPS| LANGFUSE

    classDef user fill:#fff3e0,stroke:#ef6c00,color:#4e342e
    classDef service fill:#e3f2fd,stroke:#1e88e5,color:#0d47a1
    classDef tool fill:#e0f2f1,stroke:#00897b,color:#004d40
    classDef database fill:#fce4ec,stroke:#ad1457,color:#880e4f
    classDef platform fill:#ede7f6,stroke:#5e35b1,color:#311b92
    classDef external fill:#eceff1,stroke:#546e7a,color:#263238
    class USER user
    class GW,AGENTS,JOB service
    class CAT,SVC tool
    class SQL database
    class CBUILD,AR,SM platform
    class GEMINI,LANGFUSE,SMTP external
```

**One-time setup (`scripts/setup_gcp.sh [--dry-run]`):**

- Enables the run, artifactregistry, secretmanager, sqladmin, cloudbuild and iam APIs.
- Creates the Artifact Registry repo `sales-agent-repo` and the Cloud SQL PostgreSQL 16 instance `csa-db` (`db-f1-micro`, ENTERPRISE edition) with database and user `csa`.
- Creates secrets:
  - `DB_PASSWORD` and `SESSION_SECRET_KEY` are generated
  - `GOOGLE_API_KEY` is prompted with hidden input
  - `SMTP_USER`, `SMTP_PASSWORD`, `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` are optional (empty input skips them)
- Creates the service accounts `csa-gateway`, `csa-agents` and `csa-tools`.

**Deploy (`scripts/deploy_cloud.sh [--only ...] [--dry-run] [--tag ...]`):**

1. One parallel Cloud Build pushes every selected image to Artifact Registry, tagged `<git short sha>-<UTC timestamp>` by default.
2. The Cloud Run job `csa-db-init` runs `python -m sales_common.migrate --seed` (gateway image, 600 s timeout, no retries) when the gateway is selected.
3. The tool services deploy first; their URLs are read back with `gcloud run services describe`.
4. The agents deploy with `CATALOG_MCP_URL` / `SERVICEABILITY_MCP_URL` (`<url>/mcp/`), `GEMINI_MODEL` and `PUBLIC_URL`; the communication agent also gets the SMTP settings. New services get a second `services update` pass once their URL is known.
5. The gateway deploys with `AGENT_URL_<NAME>` for each agent, `ALLOWED_ORIGINS`, `RUN_MIGRATIONS=false` and `GATEWAY_MIN_INSTANCES` (default 0).

All services get `--add-cloudsql-instances`, `DATABASE_URL` on the `/cloudsql/<conn>` socket without a password (libpq and asyncpg read `PGPASSWORD`, injected from secret `DB_PASSWORD`), `SERVICE_AUTH=gcp_id_token`, `--timeout=300`, `--min-instances=0` and `--max-instances=3`. When both Langfuse secrets exist, every service also gets them plus `LANGFUSE_HOST`, `LANGFUSE_TRACING_ENVIRONMENT=gcp`, `LANGFUSE_RELEASE=<image tag>` and `TELEMETRY_FLUSH_PER_REQUEST=true`.

**IAM invoker graph and secrets:**

| Principal | `roles/run.invoker` on | `roles/cloudsql.client` | Secrets (`secretAccessor`) |
|---|---|---|---|
| `allUsers` | `csa-gateway` (removed by `shutdown_cloud.sh`) | none | none |
| `csa-gateway` SA | 10 `csa-agent-*` services | yes | `DB_PASSWORD`, `GOOGLE_API_KEY`, `SESSION_SECRET_KEY`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` |
| `csa-agents` SA | `csa-catalog`, `csa-serviceability` | yes | `DB_PASSWORD`, `GOOGLE_API_KEY`, `SMTP_USER`, `SMTP_PASSWORD`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` |
| `csa-tools` SA | none | yes | `DB_PASSWORD`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` |

**Pause and resume:** `scripts/shutdown_cloud.sh` removes the public `allUsers` invoker from the gateway and sets the Cloud SQL activation policy to `NEVER`. `scripts/start_cloud.sh` reverses both. Cloud Run services scale to zero on their own.

## Known Architectural Risks

| # | Risk | Impact | Mitigation / follow-up |
|---|---|---|---|
| 1 | **Shared database schema.** One PostgreSQL database; cross-domain writes remain (Payment and Fulfillment update `orders`, Fulfillment updates `accounts`, Order updates `quotes`) | Schema changes couple services; no per-service isolation or independent scaling of data | Ownership is documented in `db/README.md`; single-writer APIs (`mcp-remaining-domains`) were decided against |
| 2 | **Connection budget.** `db-f1-micro` allows about 22 usable connections shared by every instance of 13 services | Bursts or more instances can exhaust connections | `NullPool` async engines, psycopg pools of 0–2, `--max-instances=3`; a larger Cloud SQL tier if traffic grows |
| 3 | **Per-instance rate limit.** The token bucket in `middleware/rate_limiter.py` is in memory | The effective limit multiplies with gateway instances, and counters reset on restart | Move to a shared store (PostgreSQL or Memorystore) or Cloud Armor rate limiting |
| 4 | **RAG model download at build time.** The catalog image pulls CPU PyTorch and `all-MiniLM-L6-v2` from external indexes during `docker build` | Builds depend on PyPI, the PyTorch index and Hugging Face availability; the image is large and needs 2 GiB | Vendor the model into an internal artifact or bucket (`EMBEDDING_MODEL_PATH` already supports pre-staged files) |
| 5 | **Experimental ADK 2.x features.** The design relies on `Workflow`/`Node`, event compaction, context caching, `to_a2a`, and the `RemoteA2aAgent` `context_builder` and metadata provider | Upgrades may change behaviour; `RemoteA2aAgent` ignores node input, which required the `a2a_outbound_message` workaround | Pin `google-adk==2.10.0`; unit and integration tests cover the workflow, `App` config and the A2A round trip |
| 6 | **Remaining in-process domain tools.** Discovery, offer, order, payment, fulfillment and communication tools still run inside LLM agent containers; OfferManagement keeps its own `PRODUCT_PRICE_BOOK` | No reuse by non-agent clients; price drift versus `products.unit_price` | Accepted as-is; moving them to separate REST + MCP services (`mcp-remaining-domains`) was decided against |
| 7 | **Latency and cold starts.** Each turn adds a router LLM call and one to three A2A hops, and each step can reach a different scaled-to-zero service (15–60 s cold starts were measured) | Slow first turns and multi-hop turns | Warm-up of every agent at session start, agents warm their MCP services at startup, `progress` status line, greeting fast path, context caching, `min-instances` configurable for the gateway |
| 8 | **Langfuse Cloud API changes.** Langfuse Cloud removed its v1/v2 public read endpoints (traces, sessions, scores, metrics) on 2026-11-16; span ingestion (OTLP) is unaffected | The UI feedback path (`POST /api/public/scores`) has not been re-verified since; ad-hoc trace queries must use `GET /api/public/v2/observations` | Verify a thumbs vote reaches Langfuse; move `sales_common.langfuse_api` to the current scores API if needed |
| 9 | **Trace nesting.** Each agent's spans are in the turn's trace, but their direct parent (the a2a-sdk client span) is not exported | Langfuse shows `invocation [<agent>]` beside the gateway's `agent_run [<agent>]` rather than under it; nothing is lost | Follow-up recorded in `openspec/changes/archive/2026-11-29-trace-context-behind-cloud-run/tasks.md` |
| 10 | **Context envelope.** `_context_update` is visible to the agent's model | Slight prompt noise | The key is documented as internal in agent instructions |
| 11 | **Resolved: ID generation, `POST /api/client-log`, lost traces on Cloud Run.** Salted `hash()` ids; unauthenticated log writes; Cloud Run's unsampled `traceparent` dropped most turns' spans | Fixed by `sales_common.ids.new_id`; session token and rate limit on client logs; private trace headers and an always-record sampler | Regression tests in `OrderAgent/tests`, `PaymentAgent/tests`, `SuperAgent/tests/test_api.py`, `libs/sales_common/tests/test_telemetry.py` |

## Document Metadata

| Field | Value |
|---|---|
| Document | ConversationalSalesAgent Architecture Brief |
| Scope | Current architecture as deployed on 2026-11-29 (release `b21b310` + `trace-context-behind-cloud-run`), after the ADK 2.x / A2A / MCP rewrite and every archived change through `2026-11-29-trace-context-behind-cloud-run` |
| Baseline | Single container, one shared database file, `importlib` isolation, ADK 1.x (commit `b3cb18a`); see [Architecture Evolution](#architecture-evolution) |
| Sources analysed | `openspec/BASELINE.md`, `openspec/specs/*`, `openspec/changes/archive/*`, `libs/sales_common/`, `SuperAgent/super_agent/`, `SuperAgent/server/`, `services/catalog/`, `services/serviceability/`, the 10 agent directories, `db/migrations/001-006`, `db/README.md`, `scripts/` (`setup_gcp.sh`, `deploy_cloud.sh`), `docker-compose.yml`, Dockerfiles; Langfuse self-hosting architecture (langfuse.com/self-hosting, v4) |
| Generated with | `architecture-brief` skill v0.5.2 (2026-09-30); refreshed by OpenSpec change `refresh-architecture-brief` |
| Date | 2026-11-29 |
| Related | `openspec/BASELINE.md` (authoritative system map), `AGENTS.md`, `GCP_DEPLOY.md`, `db/README.md`, README "Agent Service Guide", `openspec/changes/archive/2026-11-16-mcp-remaining-domains/` (declined) |
