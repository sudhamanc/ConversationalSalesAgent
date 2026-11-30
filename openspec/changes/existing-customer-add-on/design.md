## Context

- **Gateway:** the workflow `sales_journey` (`SuperAgent/super_agent/workflow.py`, ADK 2.x `google.adk.Workflow`) routes each turn to one remote agent (`google.adk.agents.RemoteA2aAgent`). `HandoffPolicyNode` then chains deterministic handoffs from journey state, which agents publish through `sales_common.context.export_context_delta`.
- **A2UI surfaces:** built per tool result in `server/api/a2ui.py` and streamed by `server/api/sse.py` (`EventMapper`). The client replaces a surface whose `surface_id` was already shown.
- **Agents:** each agent runs behind `sales_common.a2a_server.create_a2a_app` (`google.adk.a2a.utils.agent_to_a2a.to_a2a` with a `google.adk.runners.Runner`).

## Goals / Non-Goals

**Goals:**
- A customer with ordered services can add a plan: quoted alone, priced with their bundle, ordered alone, and paid with their saved method.
- One card per cart, quote and order.
- No runaway tool loops.

**Non-Goals:** see proposal.

## Decisions

### 1. Existing services come from orders and their quotes

```mermaid
flowchart LR
  O[orders\nstatus pending_payment / paid / confirmed / fulfilled] -- offer_id --> Q[quotes.items_json]
  O -- no quote --> OI[order_items]
  Q --> ES[existing_services(customer_id)]
  OI --> ES
  ES --> GQ[generate_offer_quote\nadd-on]
  ES --> CS[check_customer_state\nactive_services]
```

- `orders.offer_id` links each order to its quote, whose `items_json` holds product ids, quantities and final prices. That makes it the only deterministic per-product record.
- `customer_master.contracted_products` is written once per activation and overwritten, and `order_items` held one free-text line until this change.
- Cancelled, expired and failed orders are excluded.
- The term is the latest order's quote term.
- Alternative considered: a new `customer_services` table written at activation. Rejected: a schema change, and it would miss orders not yet activated (an add-on before the install day must still see the first order).

### 2. Add-on pricing (user decision)

- The bundle discount rate is computed over the families of existing plus new products (Fiber already ordered + SD-WAN → internet+SD-WAN 7 %), and applied only to the new lines.
- The term defaults to the existing term when `term_months` is not passed, so contracts line up. The quote card still offers the other terms.
- Plans the customer already has are dropped and reported.
- Totals:
  - `combined_monthly_total` = `existing_monthly_total` + the new quote's monthly total;
  - `total_price` and `monthly_total` stay the add-on's own amounts, so the order and payment charge only the add-on.

### 3. Orders are built from the quote, not from model-supplied lines

- `create_order(offer_id)` loads the quote (`OfferManagement` writes it, the order agent reads it through `sales_common.repositories.quotes`). It writes one `order_items` row per product and sets the total from the quote.
- The model's `service_type` and `price` arguments are used only for an order without a quote.
- A quote with status `ordered` is refused, so the same quote cannot be ordered twice.
- The tool writes `offer_context` with `status: "ordered"` and the `order_id`. The offer prompt then knows the next plan request is a new (add-on) quote.

### 4. Stable surface ids

- `surface_id_for(tool, data)` returns `cart-<cart_id>`, `quote-<offer_id>` or `order-<order_id>` for those tools. Other tools keep the payload hash.
- A repeated result (two `generate_offer_quote` calls, three `add_to_cart` calls) therefore updates one card.
- `EventMapper` keeps the turn's latest cart payload and emits it from `finish()` unless an order was created in the turn. This is the same mechanism as the deferred registration contact card.

### 5. Payment is per order

- `payment_done_for(state, order_id)` is true only when `payment_context.order_id == order_id` and its status is a done status.
- The fulfillment → payment handoff and `journey_flags.payment_status` use it. A second order in the session therefore gets the payment handoff and the form with saved methods.

### 6. Tool loop guard

```mermaid
flowchart LR
  M[model call] -->|before_model_callback| C{model calls > AGENT_MAX_MODEL_CALLS?}
  C -- yes --> E[LlmResponse: apology, run ends]
  C -- no --> T[tool call]
  T -->|before_tool_callback| G{3rd identical call\nor > AGENT_MAX_TOOL_CALLS?}
  G -- yes --> R["{success: false, error: repeated_call}"]
  G -- no --> X[run tool]
```

- `sales_common.plugins.ToolLoopGuardPlugin(google.adk.plugins.base_plugin.BasePlugin)` counts per `invocation_context.invocation_id`, using:
  - `before_tool_callback(tool, tool_args, tool_context)`;
  - `before_model_callback(callback_context, llm_request)`, which returns a `google.adk.models.llm_response.LlmResponse` to stop.
- Counters are dropped in `after_run_callback`.
- It is registered for every agent by `create_a2a_app`. A plugin needs no change per agent, and the limits are env-tunable.
- Defaults: 12 tool calls and 20 model calls. The largest legitimate turn today (order: cart, three items, order) uses 7 tool calls.

### 7. Busy session

- ADK raises `StaleSessionError` when a second turn appends to a session that a still-running turn changed.
- `chat.py` maps it to an `error` event with a friendly retry message and logs a warning. No session locking is added.

## Risks / Trade-offs

- **Fallback order lines without `product_id`:** existing orders made before this change (one free-text line) are read from their quote when they have one, so `existing_services` is still correct for them.
- **Guard limits too low:** a legitimate long turn could hit them. The defaults are well above today's largest turn and can be raised by env.
- **`term_months` default changes from 12 to `None`:** the tool resolves `None` to the existing term, else 12, so callers that omit it keep today's behaviour for new customers.
