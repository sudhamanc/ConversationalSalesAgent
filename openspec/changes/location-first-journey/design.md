## Context

The gateway workflow `sales_journey` (`super_agent/workflow.py`, ADK 2.x `google.adk.Workflow` with function nodes `prepare_turn` / `dispatch`, the router `google.adk.Agent` node and the custom `google.adk.workflow.Node` subclass `HandoffPolicyNode`) routes each turn to one remote agent (`RemoteA2aAgent`) and chains deterministic handoffs. A2UI surfaces are built from tool results by `server/api/a2ui.py` and streamed by `server/api/sse.py` (`EventMapper`). The React client (`ChatContext.jsx`) keeps surfaces per assistant message and replaces a surface with the same `surface_id` in place.

## Goals / Non-Goals

**Goals:** location before plans, prices and orders; resume the customer's original request after the location is known; pick several plans in one action; never ask for contact details already given; never re-check coverage of a checked address.

**Non-Goals:** see proposal.

## Decisions

### 1. Location gate in `dispatch` (deterministic, after the router)

```mermaid
flowchart LR
  R[route_intent] --> D{dispatch}
  D -- "target in {product, offer, order}\nand no location" --> DI[discovery_agent\n+ gateway note\npending_request saved]
  D -- otherwise --> T[target agent]
  DI --> H1{handoff_policy}
  H1 -- "contact saved, ZIP unchecked" --> S[serviceability_agent]
  S --> H2{handoff_policy}
  H2 -- "serviceable and pending_request" --> P[pending target\n(original request + coverage)]
  P --> H3{handoff_policy}
  H3 -- "order created" --> F[service_fulfillment_agent]
```

`location_known(state)` = `serviceability_context` is set, or `customer_context.address.zip_code` is set. The gate is applied after the router (not in the router prompt), so routing goldens stay comparable and the rule cannot be talked around by phrasing. `dispatch` writes `pending_request = {"target", "message"}` and sends discovery the customer's message plus a bracketed gateway note: plans, prices and availability depend on the service location; ask in one message for business name, service address (street, city, state, ZIP) and contact name, email and phone. `turn_user_message` and the transcript keep the customer's own words.

Alternative considered: a router rule only. Rejected because the router already had the rule "asks for services before identifying themselves → discovery" and still chose product_agent.

### 2. Pending request resume (handoff rule)

In `evaluate_handoff`, when `last_agent == "serviceability_agent"` and `pending_request` is set:
- serviceable → `Handoff(target=pending.target, message="The customer asked earlier: \"<message>\". Their service address is now checked: <network> up to <speed>; internet plans sold there: <ids>. Answer that request now for this address.", clear_keys=("pending_request",))`
- not serviceable → no handoff; `HandoffPolicyNode` clears `pending_request` (the serviceability reply explains the result).

`MAX_HANDOFF_HOPS` becomes 3: discovery → serviceability → order → fulfillment is the longest useful chain. The workflow edge map gains `product_agent` and `offer_management_agent` targets from `handoff_policy`.

### 3. Serviceability reuse note

In `dispatch`, when the target is `serviceability_agent`, `serviceability_context` is set, its `service_address.zip_code` equals the customer's ZIP and the message contains no other five-digit ZIP, the outbound message gets a note with the stored result: "answer from this result; call the tools only for a different address". The serviceability prompt has the same rule for `serviceability_context`. No new state.

### 4. Plan picker surface

`_products` builds a Card with a `ChoicePicker` (`variant: "multipleSelection"`, bound to `/plans`) whose options are `{value: "<name> (<id>)", label: <name>, description: "<technology> · <down> / <up>"}`. The data model starts as `{"plans": []}`. Buttons:
- primary "Quote selected plans" (or "Add selected to my quote" when `offer_context.offer_id` exists), disabled by `checks: [{condition: required(/plans)}]`, message `formatString("I'd like a quote for these plans: ${/plans}.")`, or "Please add these plans to my quote <OFF-…>: ${/plans}.". CopilotKit's `formatString` renders a list as comma-separated values.
- "Compare selected" → "Please compare these plans: ${/plans}." (same check)
- "Help me choose" → "Which of these plans would you recommend for my business?"

The acted-surface logic already disables `ChoicePicker` inputs after a click.

Product lists in one turn are merged: `EventMapper` accumulates product dicts from `list_available_products` / `search_products_by_criteria` (deduplicated by `product_id`) and rebuilds the surface with the first list's `surface_id`. The client replaces the surface in place (same id in the same message). `build_surface(..., surface_id=None)` gains an optional id override.

### 5. Contact once

- `EventMapper` holds the registration contact surface (`add_new_company` → `contact`) and returns it from `finish()` at the end of the turn only if `customer_context.contact.email` is still unset. `chat.py` yields `finish()` payloads before suggestions.
- `_contact_card` pre-fills name, email and phone from `customer_context.contact`. The email `checks` move from the TextField to the Save button only (no error before typing).
- `_quote` with a known contact email: caption "We'll email this quote to <email>." and button "Send to someone else" → "Please send quote <id> to someone else.". Otherwise "Email it to me" as before.
- Offer prompt: "Please email me quote …" uses `customer_context.contact.email` (the tool defaults to it) and never asks; "send … to someone else" → ask for the recipient's name and email, then re-quote the same items and term with `customer_email` = recipient.
- Discovery prompt: contact details in the introduction message → `add_new_contact` in the same turn, then confirm the email and offer another recipient.

### 6. Serviceability card buttons

With `offer_context.offer_id`: "Place my order" → "Please place my order for quote <id>." and "Change my plans" → "Show me the plans available at my address". Otherwise unchanged.

### 7. Superseded surfaces (client)

`onA2UI`: when an incoming surface's kind is `quote` or `cart`, `closeSurfaces([kind], "Updated below")` runs before it is appended, so only earlier surfaces close. Existing `closedEntry` semantics apply (a surface that already shows a choice keeps it).

### 8. Plan-based speed tests

`run_service_tests(circuit_id, test_types=None, tool_context=None)` reads `order_context.service_type` from state. `_plan_speeds` maps plan names found in it to catalog speeds (Fiber 1/5/10 Gbps symmetric; Business Internet 200/20, 500/50, 1 Gbps/100 Mbps). The measured speeds are 93–98 % of the plan's; with no internet plan, the old 900–980 Mbps range applies. ADK hides `tool_context` from the model's function declaration.

## Risks / Trade-offs

- General product questions ("what is SD-WAN?", "how does UCaaS work?") skip the gate: `is_general_product_question(message)` (deterministic: starts like a knowledge question such as "what is", "how does", "explain", "difference between", and names no plan, price, cost, offer, option, package, quote or availability word) lets a `product_agent` turn through and keeps any `pending_request`. Questions it misses still get the location question first, which is the safe side; plan lists, quotes and orders always wait for the address. The FAQ agent is not gated: its corpus is policy content that does not vary by location.
- Hop limit 3 lengthens the worst-case turn by one agent call.
- Golden journeys that start with a product question before identification will change; billed evals are not run here (tasks note it).
