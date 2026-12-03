## Context

The order agent owns orders and already reads the customer's existing services when it creates add-on orders (`existing-customer-add-on`). A removal request has to carry the facts the customer needs before they decide: which service, which contract, and what ending it early costs. The request must then reach the people who act on it, the retention team. The system has no ticketing service. The notification outbox (`sales_common.notifications`) is how every producer reaches the customer today.

## Goals / Non-Goals

**Goals:** a deterministic terms lookup and a recorded, visible request (ticket id plus email) for a service the customer already has. Correct routing, also for a customer who has not identified themselves yet.

**Non-Goals:** see the proposal. Nothing is disconnected, re-billed or removed from an order.

## Decisions

### 1. Two tools on the order agent, not one

- `get_service_removal_terms(service, order_id=None)` is read-only.
- `request_service_removal(service, request_type="disconnect", reason=None, preferred_contact_time=None, order_id=None)` writes.

Both live in `OrderAgent/order_agent/tools/service_change_tools.py` and are registered in `build_agent()` as plain functions, which ADK wraps in `google.adk.tools.FunctionTool`. Both take `tool_context: google.adk.tools.tool_context.ToolContext` for `customer_context`.

Why two tools: the early termination fee is a financial consequence. The customer sees it, and a card with two buttons, before anything is recorded. A retention callback has no fee consequence, so a customer who asks only for a call can go straight to `request_service_removal(request_type="retention_callback")`.

Rejected alternatives:
- One tool with a `confirm` flag. The model would have to hold the fee across turns.
- A new agent. That means a new service, port, A2A card and registry entry for two tools on a table next to `orders`.

### 2. Matching a named service

The pure function `match_services(services, query, order_id)`:

1. Normalizes the query: lower case, no punctuation, filler words dropped (`my`, `our`, `the`, `service`, `services`, `plan`, `line`, `lines`, `please`).
2. An exact `product_id` match wins.
3. Otherwise a service matches when every query token appears in the normalized product name or id. Spacing is ignored, so "sdwan" matches "SD-WAN Pro".
4. `order_id` narrows the candidates.

The result for one match is the terms. Several matches give `ambiguous_service` with candidates, and none gives `service_not_found` with the customer's service names. The same product in two orders counts as two candidates, each named by its `order_id`.

### 3. Terms (pure `removal_terms(service, term_months, today)`)

- `contract_start` is the order's `created_at` date, which `summarize_services` now returns as `ordered_at`.
- `contract_end` is the start plus `term_months` (calendar months, day clamped to the month's length).
- `months_elapsed` counts whole months between start and today. `months_remaining = max(term_months - months_elapsed, 0)`.
- `service_active = order_status == "fulfilled"`.
- `early_termination_fee`:
  - for an active service: `round(0.5 * monthly_price * months_remaining, 2)`. The rate is `EARLY_TERMINATION_RATE = 0.5`, from FAQ `cancellation_and_changes.md`.
  - for a service not active yet: `0.0`, with `fee_policy` saying the order can be cancelled at no charge before activation.
  - with no term (an order without a quote): `None`, with `fee_policy` "term not on file; the retention team confirms any fee".
- `order_services` lists the other services on the same order, so the agent knows whether `cancel_order` would cancel more than the one service.

### 4. Storage (`db/migrations/007_service_change_requests.sql`, owner order_agent)

```sql
service_change_requests(request_id TEXT PK, customer_id TEXT NOT NULL, order_id TEXT,
  product_id TEXT, product_name TEXT NOT NULL,
  request_type TEXT NOT NULL CHECK (request_type IN ('disconnect','retention_callback')),
  status TEXT NOT NULL DEFAULT 'open', reason TEXT, preferred_contact_time TEXT,
  contact_email TEXT, monthly_price DOUBLE PRECISION, term_months INTEGER,
  months_remaining INTEGER, early_termination_fee DOUBLE PRECISION, contract_end TEXT,
  notification_id TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)
-- index (customer_id, status)
```

- `request_id = sales_common.ids.new_id("SCR")`.
- Duplicate guard: an `open` row for the same customer and product (`product_id`, else `product_name`) and the same order is returned with `already_requested: true`. It is the same ticket, with no new email and the type unchanged.
- Insert and `notifications.enqueue("service_change_request", ..., conn=conn)` run in one `sales_common.db.transaction()` (outbox pattern).
- The recipient is `customer_context.contact.email`, else the order's `contact_email`.

Status values `open | in_progress | completed | withdrawn` are documented. Only `open` is written by this change.

### 5. Email

- `sales_common.notifications.NOTIFICATION_TYPES` gains `service_change_request`.
- `customer_communication_agent/templates.py` gains `_service_change_request`, which reads `request_id, customer_name, request_type, product_name, term_months, contract_end, months_remaining, early_termination_fee, service_active`.
- The dispatcher's `_REFERENCE_KEYS` gains `request_id`, so each ticket gets its own dedup key.
- The gateway already dispatches on `email_notification_id` in a tool result (`api.background.request_dispatch`), so delivery status shows in the panel with no gateway change.

### 6. Routing

```mermaid
flowchart LR
  U["remove my SD-WAN service"] --> R{router}
  R -->|order_agent| G{gate_dispatch}
  G -->|removal + customer known| O[order_agent: get_service_removal_terms]
  G -->|removal + no customer_id| D["discovery_agent + REMOVAL_NOTE<br/>pending_request{target: order_agent, kind: service_removal}"]
  D -->|customer_context.customer_id set| H[handoff_policy: discovery → order_agent]
  H --> O
  O -->|"card: Submit disconnect request / Have retention call me first"| U2[customer choice]
  U2 --> O2[order_agent: request_service_removal]
  O2 --> N[(service_change_requests + notifications outbox)]
```

- `super_agent/workflow.py`:
  - `is_service_removal_request(message)` (regex): a removal verb (`remove|disconnect|terminate|cancel|discontinue|drop|end|stop|get rid of`) followed within a few words by `my|our`, and not followed by `order|cart|quote|appointment|installation|payment`.
  - `gate_dispatch`: a removal request routed to `order_agent` is exempt from the location gate. With no `customer_context.customer_id`, it goes to discovery with `REMOVAL_NOTE` and `pending_request.kind = "service_removal"`.
  - `evaluate_handoff`: the new discovery → order_agent rule runs right after the `order_waiting_for_contact` rule, so the coverage handoff never runs first. `_resume_pending` ignores `service_removal` requests.
- `super_agent/prompts.py`: the order_agent scope names removing one of the customer's services, and a new rule 5 sits ahead of short follow-ups. Cancellation-policy questions stay with faq_agent.
- The router (ADK `google.adk.Agent`, `output_schema=RouteDecision`) is unchanged otherwise.

### 7. Cards (`SuperAgent/server/api/a2ui.py`)

- `get_service_removal_terms` → kind `service_change`. Title "Remove <service>?". Rows: monthly price, contract term, contract ends, months remaining, early termination fee (or "None (not active yet)"). Then the fee policy caption, and two buttons whose messages name the service. When the result has `open_request`, the card shows the open ticket and has no buttons.
- `request_service_removal` → kind `service_change`, entity id `service-request-<request_id>`. It shows the title with a status badge, the ticket, request type, service, fee estimate and "Confirmation sent to <email>". No buttons.
- Neither tool is in `_ERROR_BUILDERS`, so an error result shows no card. The agent's reply handles it.

## Risks / Trade-offs

- **The regex misses phrasing** such as "we no longer need the SD-WAN". The router rule still sends it to order_agent, and only the gate exemption depends on the regex. For an identified customer the location is known anyway, so the gate does not apply.
- **"cancel my order" must stay order cancellation.** The negative lookahead keeps it out of the removal path, and the tests cover it.
- **The contract start is the order date, not the activation date.** The fee estimate can be off by the install lead time, about a month at most. It is labelled an estimate, and the retention team confirms it.
- **The model may still answer without a tool.** The prompt makes the tool call mandatory, a ScriptLlm agent test covers the call, and the billed router and order goldens are left to a later eval run.

## Migration Plan

Migration 007 is additive. `python -m sales_common.migrate` applies it on start (`scripts/db.sh up`, `start_local.sh`, Cloud Run start-up). Rollback: drop the table. Nothing else references it.
