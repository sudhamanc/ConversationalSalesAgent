## Why

A live test session on 2026-11-30 continued after the add-on flow (`existing-customer-add-on`) had activated the customer's services. The customer then wrote "I would like to remove my SDWAN service."

- The router sent the turn to `order_agent`.
- `order_agent` called no tool. It replied that the service is active and that termination is "handled separately by our customer loyalty team".
- The conversation stopped there. The customer got no ticket, no email, no contract facts and no way to reach that team.

Nothing in the system handles the "D" (disconnect) of MACD. `cancel_order` refuses fulfilled orders, and its prompt tells the agent to say termination is handled elsewhere. No tool records a disconnect or a retention callback, and no tool states the contract term or the early termination fee. The FAQ corpus sets that fee: 50% of the remaining monthly charges for the term.

## What Changes

- **Removal terms (order agent, new tool `get_service_removal_terms`).** The tool finds the named service among the customer's existing services (`sales_common.repositories.customer_services.existing_services`). It returns:
  - the service, its monthly price, order and order status;
  - the contract term, start date (the order date), end date and months remaining;
  - the early termination fee: 50% of the remaining monthly charges for an active (`fulfilled`) service, or no fee for a service not active yet;
  - any open request for the same service.
  It returns a structured error when the customer is not identified (`customer_not_identified`), has no services (`no_existing_services`), when the service is not among their services (`service_not_found`, with the services they do have), or when the name matches several (`ambiguous_service`, with the candidates).
- **Removal request (order agent, new tool `request_service_removal`).** The tool records a `disconnect` or `retention_callback` request in a new table `service_change_requests`, with ticket id `SCR-YYYYMMDD-XXXXXXXX`, status `open`, and the term and fee figures. In the same transaction it enqueues a `service_change_request` email through the notification outbox. An open request for the same customer and service is returned as it is (`already_requested: true`); it is not duplicated and no second email is sent. The tool never changes an order or a service.
- **Order agent prompt.** A new "Removing an existing service" flow:
  1. Call `get_service_removal_terms` right away, and never answer that removal is "handled separately".
  2. State the term and the fee briefly, then ask whether to submit a disconnect request or have the retention team call first.
  3. On the customer's choice, call `request_service_removal` and give the ticket id and the email it was sent to. Say that the service stays active until the disconnect is completed.
  A service still in the cart is removed from the cart as before. For an order that is not active yet and holds only that service, the agent offers `cancel_order` (no charge).
- **Email template (customer communication).** The new `service_change_request` template states the ticket, the request type, the service, the term, the fee estimate and what happens next. `request_id` becomes a dedup reference key.
- **Gateway routing.**
  - The router sends a request to remove, disconnect or terminate one of the customer's own services to `order_agent`. A general question about cancellation policy or fees still goes to `faq_agent`.
  - A removal request (`is_service_removal_request`) skips the location gate, because no service location is needed.
  - When the customer is not identified yet, the gateway sends the turn to discovery with a note to identify the account, and records `pending_request {target: order_agent, kind: "service_removal"}`.
  - New handoff: discovery → order_agent once `customer_context.customer_id` is set and such a request is pending. It resumes the request without a coverage check.
- **Cards (gateway A2UI).**
  - A `service_change` surface for the terms shows the service, price, term, contract end, months remaining and fee. Its buttons are "Submit disconnect request" and "Have retention call me first".
  - A request surface (`service-request-<request_id>`) shows the ticket, its type and status, and the email it was sent to.
- **FAQ corpus.** `cancellation_and_changes.md` gets a "How do I remove a service?" answer that matches this flow.
- **Shared library.** `summarize_services` adds `ordered_at` (the order's `created_at`) to each service. The new notification type is added to `NOTIFICATION_TYPES`.

## Capabilities

### New Capabilities
- (none; requirements are added to existing capabilities)

### Modified Capabilities
- `agent-services`: the order agent states removal terms and records removal requests; the communication service renders the request email.
- `conversation-orchestration`: removal requests route to the order agent and skip the location gate; a new discovery → order resume.
- `sales-data-store`: the `service_change_requests` table (migration 007).
- `generative-ui`: the removal-terms and removal-request surfaces.

## Non-goals

- Actually disconnecting a service. That means changing orders, fulfillments, `customer_master` or billing, or removing a line from an order. The retention team works the ticket outside this system. Trimming one line from a pending order is also out of scope; a single-service pending order can still be cancelled with `cancel_order`.
- Moves and changes (the "M" and "C" of MACD), plan downgrades and retention offers made in chat.
- A ticket-tracking UI, request status updates, or tools to withdraw a request.
- Exact contract dates from activation records. The contract start is the order date.

## Impact

- **BASELINE.md sections:** §3 (order_agent tools and owned tables, flow note), §4 (`pending_request.kind`), §5 (location gate exception, discovery → order resume, A2UI surfaces), §6 (migration 007, notification type), §9 (capability row).
- **Agents:**
  - order_agent: 2 tools and the prompt.
  - customer_communication_agent: the template and the dedup key.
  - No other agent changes.
- **APIs / MCP servers:** none. The SSE `a2ui` events gain a `service_change` kind.
- **Data:** `db/migrations/007_service_change_requests.sql` (new table, owner order_agent). No seed changes.
- **Golden evals:** `evals/golden/tool_schemas.json` gains the two order_agent tools. The order_agent, router and faq goldens may need re-recording later. Billed evals are not run in this change.
- **Docs:** OrderAgent/AGENTS.md, db/README.md (ownership and migrations), SuperAgent/README.md (handoff), BASELINE.md.
