## Why

A customer walkthrough (chat export 2026-11-30, Bhubhu Inc, 213 Main Street, Philadelphia PA 19103) showed five problems in the sales journey:

1. **Plans before location.** "What are your current internet, security and voice plans?" went straight to the product agent. National plans were shown (including Business Fiber 10 Gbps, which is not sold at 19103), quotes were made and a cart was built before the system knew who or where the customer was. Plans and prices depend on location, so the first step should be to identify the customer and their service address.
2. **One plan at a time.** Every product card had one "Quote <first plan>" button plus "About …" buttons. A customer who wanted Fiber, SD-WAN and UCaaS together could only quote one plan per click, from separate cards. When they typed all three, UCaaS was dropped from the quote without comment.
3. **Contact asked twice.** The customer gave name, email and phone in the message that introduced the company. Discovery saved them, but the "Where should we send your quote and order confirmation?" form still appeared, with the email field empty and an "Enter a valid email address" error shown before anything was typed. The system should say where it will send the quote and offer to send it to someone else instead.
4. **Serviceability out of place.** The coverage check ran after the quotes and showed "Show plans / Get a quote" buttons when the customer was trying to place an order. The order request was lost, so the customer had to ask again. Nothing stopped a second coverage check of an address already checked.
5. **Other rough edges.** Superseded quote and cart cards stayed clickable next to newer ones, and the activation speed test reported about 940 Mbps on a 5 Gbps plan.

## What Changes

- **Location first (gateway).** When the router picks `product_agent`, `offer_management_agent` or `order_agent` and the session knows no service location (no `serviceability_context` and no `customer_context.address.zip_code`), `dispatch` sends the turn to `discovery_agent` instead. A gateway note asks discovery to collect the business name, service address and contact (name, email, phone) in one message. The original request is kept as `pending_request {target, message}`.
- **Pending request resumes (handoff).** After `serviceability_agent` reports a serviceable address and a `pending_request` exists, the gateway hands off to the pending target in the same turn and passes the original request and the coverage result. The flag is then cleared, and also when the address is not serviceable. The hop limit goes from 2 to 3, so discovery → serviceability → order → scheduling fits in one turn.
- **Serviceability is not repeated.** When the router picks `serviceability_agent` for an address that has already been checked (same ZIP, no new ZIP in the message), the gateway adds a note with the stored result. The serviceability prompt then answers from `serviceability_context` without calling its tools.
- **Plan picker (A2UI).** The product list surface becomes a multi-select `ChoicePicker` (plan name plus technology and speeds), with buttons "Quote selected plans" (or "Add selected to my quote" when a quote exists), "Compare selected" and "Help me choose". Product lists returned in one turn are merged into one picker that updates in place. Product detail cards say "Add <plan> to my quote" when a quote exists.
- **Quote every named plan.** The router sends "I'd like A, B and C" or "Quote these plans: …" to the offer agent. The offer agent quotes every named plan and adds new plans to the active quote (same term) unless the customer asks to replace it.
- **Contact once.** The registration contact card is held until the end of the turn and dropped when discovery saved a contact email in that turn. The contact card pre-fills the known name, email and phone, and validates the email only on Save. Discovery saves contact details given together with the company in the same turn. When a contact email is on file, the quote card says "We'll email this quote to <email>" and offers "Send to someone else" instead of "Email it to me". The offer agent sends to the email on file without asking, and asks for the recipient's name and email only when the customer wants it sent to someone else.
- **Context-aware coverage card.** When a quote already exists, the serviceability card offers "Place my order" / "Change my plans" instead of "Show plans" / "Get a quote".
- **Superseded cards close.** A new quote or cart surface closes earlier open quote or cart surfaces with the badge "Updated below".
- **Speed tests match the plan.** `run_service_tests` measures about 93–98 % of the ordered internet plan's speeds (from `order_context.service_type`), falling back to the old range when the plan is unknown.

## Capabilities

### New Capabilities
- none

### Modified Capabilities
- `conversation-orchestration`: location gate, pending request resume handoff, serviceability reuse note, hop limit 3, router rule for named plans.
- `generative-ui`: plan picker surface, merged product lists per turn, contact card pre-fill and deferral, quote delivery line, context-aware serviceability buttons, superseded surfaces close.
- `agent-services`: discovery asks for location and contact together and saves inline contacts; offer quotes every named plan, accumulates, and sends to the email on file; serviceability answers from stored results; service tests match the plan speed.

## Non-goals

- No new tools, services, ports, tables or journey-context keys shared with agents. `pending_request` is gateway-only state.
- No change to pricing, catalog data, seed data or the serviceability service.
- No cross-turn merging of product surfaces. Selections made on different turns accumulate in the quote instead.
- Suggestion chip wording (placeholder chips such as "$[amount]") is unchanged.
- Golden evals are not re-recorded in this change (billed runs are skipped; see tasks).

## Impact

- **Gateway:** `SuperAgent/super_agent/workflow.py` (dispatch gate, handoff rules, `MAX_HANDOFF_HOPS` 3), `super_agent/prompts.py` (router rule), `server/api/a2ui.py` (picker, contact, quote, serviceability surfaces), `server/api/sse.py` (merged product surface, deferred contact surface), `server/api/chat.py` (flush deferred surfaces).
- **Client:** `SuperAgent/client/src/contexts/ChatContext.jsx` (close superseded quote and cart surfaces).
- **Agents (prompts only):** DiscoveryAgent, OfferManagement, ServiceabilityAgent.
- **Agent tool:** ServiceFulfillmentAgent `run_service_tests` (plan-based speeds; signature gains optional `tool_context`, which models do not see).
- **Tests:** `SuperAgent/tests` (handoff rules, dispatch gate, a2ui, sse), `ServiceFulfillmentAgent/tests`.
- **Docs:** `openspec/BASELINE.md` §4 (gateway-only keys), §5 (dispatch gate, handoffs, hop limit, a2ui surfaces), `SuperAgent/README.md` if it lists handoffs.
- **BASELINE sections affected:** §4, §5.
- **Data / scripts / MCP servers:** none.
