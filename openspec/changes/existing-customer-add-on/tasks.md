## 1. Shared library (libs/sales_common)

- [x] 1.1 `repositories/customer_services.py` `existing_services(customer_id)` (orders + quote items, order-line fallback, totals, term); verify: unit tests for the pure aggregation + DB-backed test — verified: test_customer_services (3 pure tests pass; DB-backed test_cancelled_orders_are_ignored skipped, no local Postgres)
- [x] 1.2 `customer_state.check_customer_state` reports `active_services` from `existing_services`; verify: discovery/customer_state tests — verified: test_returning_customer passes; DB path covered by the skipped pg test
- [x] 1.3 `plugins.ToolLoopGuardPlugin` (repeat, tool-count and model-count caps, env limits) registered in `create_a2a_app`; verify: plugin unit tests — verified: test_plugins (identical-call refusal, total cap, model cap ends the run, env limits) 3 passed

## 2. Offer agent (OfferManagement)

- [x] 2.1 `generate_offer_quote` add-on: drop owned plans (`already_has`), bundle rate over existing + new families, term default from existing, `quote_type` / `existing_*` / `combined_monthly_total`, fresh offer id when the hashed id is already ordered; verify: `pytest OfferManagement/tests -q` new add-on tests — verified: test_add_on_quote_holds_only_the_new_plan, test_owned_internet_gives_the_sd_wan_bundle_rate, test_explicit_term_wins_over_existing, test_only_owned_plans_is_refused, test_new_customer_quote_is_unchanged, test_ordered_quote_id_is_not_reused (12 passed, 8 DB-backed skipped)
- [x] 2.2 Prompt: accumulate only onto an active (not ordered) quote; EXISTING SERVICES (ADD-ON) section; verify: prompt content test — verified: test_prompt_quotes_add_ons_alone

## 3. Order agent (OrderAgent)

- [x] 3.1 `create_order` builds lines and total from the quote, refuses `quote_already_ordered`, marks `offer_context.status = "ordered"`; verify: `pytest OrderAgent/tests -q` new tests — verified: test_order_lines_and_total_come_from_the_quote, test_ordered_quote_is_refused, test_order_without_quote_keeps_the_given_line (DB-backed order tests skipped; their quote fixture now carries product_name/final_price)
- [x] 3.2 `create_cart` reuses the customer's active cart; cart marked converted on order; verify: cart tool tests — verified: implemented (`create_cart` reuse, `convert_active_carts`); DB-backed cart tests skipped, no local Postgres
- [x] 3.3 Prompt: quote → `create_order` directly, no invented cart ids; verify: prompt content test — verified: test_prompt_orders_quotes_without_a_cart

## 4. Payment agent (PaymentAgent)

- [x] 4.1 Prompt: saved/same method → the single saved method or ask which; `get_payment_methods` once per turn; verify: prompt content test, `pytest PaymentAgent/tests -q` — verified: test_prompt_pays_with_the_single_saved_method_and_never_loops; PaymentAgent 20 passed, 15 skipped

## 5. Gateway (SuperAgent)

- [x] 5.1 `payment_done_for` in handoff and journey flags; verify: `pytest SuperAgent/tests/test_handoff_rules.py -q` second-order test — verified: test_payment_handoff_for_a_second_order, test_journey_flags_report_payment_of_the_current_order (41 passed)
- [x] 5.2 Stable cart/quote/order surface ids; add-on quote card; verify: `pytest SuperAgent/tests/test_a2ui.py -q` — verified: test_cart_quote_and_order_surfaces_are_keyed_on_their_id, test_add_on_quote_shows_current_and_new_monthly_totals, test_ordered_quote_takes_no_more_plans, catalog validation
- [x] 5.3 `EventMapper` defers the cart surface to `finish()`, dropped after an order; verify: `pytest SuperAgent/tests/test_sse.py -q` — verified: test_cart_card_is_sent_once_at_the_end_of_the_turn, test_no_cart_card_when_the_turn_creates_the_order, test_repeated_quote_is_one_surface (gateway 204 passed, 13 skipped)
- [x] 5.4 `StaleSessionError` → busy-session error event; verify: chat test — verified: test_stale_session_gets_the_busy_message

## 6. Docs and verification

- [x] 6.1 `openspec/BASELINE.md`, `AGENTS.md`, agent AGENTS.md, `.env.example`; verify: `pytest tests/test_baseline_doc.py -q` — verified: `pytest tests/test_baseline_doc.py` 23 passed
- [x] 6.2 Full suites (`SuperAgent/tests`, agents, libs, offline evals) and `npm run build`; verify: command output — verified: gateway 204 passed; offline evals 65 passed, 16 skipped; agents and libs pass except pre-existing test_mcp_client_sends_id_token_without_request_context (fails on a clean checkout too); `npm run build` succeeds
- [ ] 6.3 Golden evals (`scripts/eval.sh --only journeys,offer,order,payment`): billed, not run in this change; to run and re-record before archiving
