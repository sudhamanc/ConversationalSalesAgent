## Why

A live walkthrough (session mMxEC27BNAXwyUwcreZzNBJd, 2026-11-30, Mouseboy Inc, 123 Main Street, Philadelphia PA 19103) showed three problems after the location-first journey shipped.

1. **The cart showed three times.**
   - For "I'll take quote OFF-… Please place my order" the order agent built a cart item by item: it invented a cart id first (three failed calls), then added three items.
   - Each `add_to_cart` result became a new "Your cart" card, because surface ids hash the whole payload.
   - The order was created in the same turn, so the cart card was useless anyway.
2. **An add-on re-quoted and re-ordered everything.**
   - After Fiber, Voice and UCaaS were ordered, paid and activated, the customer asked for SD-WAN.
   - The offer agent added SD-WAN to the ordered quote (all four plans), and the quote card showed twice.
   - The order agent reused the old cart (Fiber quantity 2) and ordered all four plans again ($575.91).
   - Nothing in the system knows what a customer already has: `create_order` stores one free-text line priced at the whole quote, bundle discounts look only at the new quote, and `customer_master.contracted_products` is overwritten by each activation.
3. **Paying for the second order failed.**
   - After the second installation was scheduled, the gateway skipped the payment handoff, because `payment_context.status` was still "completed" from the first order. The payment form with the saved bank account never appeared.
   - The customer typed "use my saved payment method". The payment agent, told to match a method by type and last four, called `get_payment_methods` 149 times over 20 minutes.
   - The next message failed with `StaleSessionError`.

## What Changes

- **Existing services (shared repository).** `sales_common.repositories.customer_services.existing_services(customer_id)` lists the products of the customer's open and fulfilled orders, from each order's quote items: product, monthly price, order and status, plus the monthly total and the latest term. The returning-customer summary uses it for `active_services`.
- **Add-on quotes (offer agent).** For a customer with existing services, `generate_offer_quote`:
  - drops plans they already have (reported in `already_has`);
  - computes the bundle rate over existing plus new product families, applied to the new lines only;
  - defaults the term to the existing term;
  - returns `quote_type: "add_on"`, `existing_services`, `existing_monthly_total` and `combined_monthly_total`.
  The prompt quotes only the new plans once the session quote has been ordered.
- **Order straight from the quote (order agent).**
  - `create_order` with a known quote writes one order line per quoted product, priced from the quote, with the quote's monthly total. It refuses a quote that is already ordered.
  - It marks `offer_context.status = "ordered"`.
  - "Place my order" for a quote calls `create_order` directly, with no cart.
  - `create_cart` reuses the customer's active cart, and a cart is marked converted when its order is created.
- **One surface per cart, quote and order (gateway A2UI).**
  - Surface ids for cart, quote and order results are keyed on the entity id (`cart-<id>`, `quote-<id>`, `order-<id>`), so repeated results update one card in place.
  - The cart card is held until the end of the turn and dropped when an order was created in that turn.
  - The quote card of an add-on shows the current services total and the new monthly total.
- **Payment per order (gateway).** Payment counts as done only for the order it paid (`payment_context.order_id`), both in the fulfillment → payment handoff and in the journey flags. Every new order therefore gets the payment form with its saved methods.
- **Saved method (payment agent).** "Use my saved / same method" pays with the only saved method, or asks which one when there are several. `get_payment_methods` is called at most once per turn.
- **Tool loop guard (all agents).** A shared ADK plugin, registered by `create_a2a_app` for every agent, works per invocation:
  - it refuses a third identical tool call;
  - it refuses any tool call after `AGENT_MAX_TOOL_CALLS` (default 12);
  - it ends the run after `AGENT_MAX_MODEL_CALLS` model calls (default 20) with a short apology.
- **Busy session (gateway).** A turn that hits `StaleSessionError` gets the error message "I'm still finishing your previous request. Please try again in a moment." instead of a failure.

## Capabilities

### New Capabilities
- none

### Modified Capabilities
- `agent-services`: add-on quotes, order from quote, saved payment method, tool loop guard.
- `conversation-orchestration`: payment handoff per order, busy-session message.
- `generative-ui`: stable cart, quote and order surfaces; cart held until the turn ends; add-on quote card.

## Non-goals

- No change, disconnect or move orders (the rest of MACD). Only "add" is covered.
- No merge of an add-on into a pending order's installation visit: the add-on is its own order with its own scheduling and payment.
- No schema change. Existing services are derived from `orders` and `quotes`; `customer_master` keeps its current writer.
- No co-terming or proration of existing contracts. Existing services keep their contracted prices.
- Golden evals are not re-recorded (billed runs are skipped; see tasks).

## Impact

- **Shared library:** new `repositories/customer_services.py` and `plugins.py` (`ToolLoopGuardPlugin`); `repositories/customer_state.py`; `a2a_server.py` registers the guard.
- **Agents:**
  - OfferManagement: `generate_offer_quote` add-on fields and term default (tool signature: `term_months` becomes optional), plus prompt.
  - OrderAgent: `create_order` from quote, `create_cart` reuse, prompt.
  - PaymentAgent: prompt.
- **Gateway:**
  - `super_agent/workflow.py`: payment handoff per order, journey flags.
  - `server/api/a2ui.py`: surface ids, add-on quote card.
  - `server/api/sse.py`: deferred cart surface.
  - `server/api/chat.py`: busy-session message.
- **Config:** `AGENT_MAX_TOOL_CALLS`, `AGENT_MAX_MODEL_CALLS` (optional, with defaults), in `.env.example`.
- **Docs:** `openspec/BASELINE.md` (§ journey context, handoffs, A2UI, shared library, env), `AGENTS.md` handoff table, OfferManagement / OrderAgent / PaymentAgent AGENTS.md.
- **BASELINE sections affected:** journey-context keys (`offer_context.status`), handoff rules, A2UI surfaces, shared library, environment variables.
- **Data / scripts / MCP servers / ports:** none.
