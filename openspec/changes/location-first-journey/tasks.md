## 1. Gateway orchestration (SuperAgent/super_agent)

- [x] 1.1 `location_known` + location gate in `dispatch` (redirect product/offer/order to discovery with a note, record `pending_request`); verify: `pytest SuperAgent/tests/test_handoff_rules.py -q` — verified: test_plans_without_location_go_to_discovery_first, test_location_known (188 gateway tests pass)
- [x] 1.2 Pending-request resume handoff after serviceability (serviceable → pending target, not serviceable → clear); workflow edges for product/offer targets; verify: handoff rule tests — verified: test_pending_request_* and test_plans_wait_for_location_then_resume_in_the_registration_turn (discovery → serviceability → product in one turn)
- [x] 1.3 `MAX_HANDOFF_HOPS` = 3; verify: hop-limit tests updated and passing — verified: test_hop_limit_is_three, hop-cap tests use MAX_HANDOFF_HOPS
- [x] 1.4 Stored-coverage note when serviceability is re-targeted for the checked ZIP; verify: dispatch tests (same ZIP adds note, different ZIP does not) — verified: test_stored_coverage_note_for_the_checked_zip_only
- [x] 1.5 Router rule: named plans → offer_management_agent; verify: `pytest SuperAgent/tests -q` (prompt content test) — verified: router prompt rules 4 + offer scope; gateway suite passes (router golden eval not run, see 5.3)

## 2. Gateway A2UI (SuperAgent/server/api)

- [x] 2.1 Plan picker product surface (ChoicePicker multipleSelection, Quote/Add selected, Compare selected, Help me choose); verify: `pytest SuperAgent/tests/test_a2ui.py -q` incl. catalog validation — verified: test_product_list_is_a_multi_select_plan_picker, test_plan_picker_adds_to_an_existing_quote, catalog validation
- [x] 2.2 Merge product lists of one turn into one surface id in `EventMapper`; verify: `pytest SuperAgent/tests/test_sse.py -q` — verified: test_product_lists_of_a_turn_merge_into_one_picker, test_merged_product_lists_keep_one_surface_id
- [x] 2.3 Defer registration contact surface to `finish()`, drop when an email was saved; `chat.py` yields it; verify: sse tests — verified: test_registration_contact_card_waits_and_is_dropped_once_saved
- [x] 2.4 Contact card pre-fills email/phone; email check only on Save; verify: a2ui tests — verified: test_contact_card_prefills_and_validates_only_on_save
- [x] 2.5 Quote surface states the delivery email and offers "Send to someone else"; verify: a2ui tests — verified: test_quote_states_the_delivery_email
- [x] 2.6 Serviceability surface buttons follow an existing quote; verify: a2ui tests — verified: test_serviceability_buttons_follow_an_existing_quote

## 3. Client (SuperAgent/client)

- [x] 3.1 Close earlier open quote/cart surfaces with "Updated below" when a new one arrives; verify: `npm run build` and `node --test src/a2ui/actedSurface.test.js` — verified: `npm run build` succeeds, `node --test src/a2ui/actedSurface.test.js` 0 failures (not clicked through in a browser)

## 4. Agents (prompts and one tool)

- [x] 4.1 Discovery: location-needed note handling; contact in the introduction saved in the same turn; verify: `pytest DiscoveryAgent/tests -q` — verified: `pytest DiscoveryAgent/tests` 3 passed, 20 skipped (DB-backed, no local Postgres)
- [x] 4.2 Offer: quote every named plan, accumulate onto the active quote, email on file / someone else; verify: `pytest OfferManagement/tests -q` — verified: `pytest OfferManagement/tests` 5 passed, 8 skipped (DB-backed)
- [x] 4.3 Serviceability: answer from stored result; verify: `pytest ServiceabilityAgent/tests -q` — verified: `pytest ServiceabilityAgent/tests` 10 passed
- [x] 4.4 Fulfillment: `run_service_tests` speeds from the ordered plan; verify: new test in `ServiceFulfillmentAgent/tests` — verified: test_speed_test_matches_the_ordered_plan

## 5. Docs and verification

- [x] 5.1 `openspec/BASELINE.md` §4/§5 updated (gateway-only `pending_request`, location gate, resume handoff, hop limit 3, plan picker); verify: `pytest tests/test_baseline_doc.py -q` — verified: `pytest tests/test_baseline_doc.py` 23 passed
- [x] 5.2 `SuperAgent/README.md` handoff section updated if it lists the rules — SuperAgent/README.md lists no handoff rules; AGENTS.md orchestration section (diagram, dispatch, handoff table, hop limit, state keys) updated instead
- [ ] 5.3 Golden evals (`scripts/eval.sh --only router,journeys,discovery,offer,serviceability`): billed, not run in this change; to run and re-record before archiving

## 6. General product questions skip the gate

- [x] 6.1 `is_general_product_question` exempts knowledge questions routed to product_agent from the location gate (pending_request kept); verify: `pytest SuperAgent/tests/test_handoff_rules.py -q` — verified: test_general_product_questions_are_recognized, test_general_product_question_skips_the_gate_and_keeps_pending (190 gateway tests pass)
- [x] 6.2 BASELINE and AGENTS.md describe the exemption; verify: `pytest tests/test_baseline_doc.py -q` — verified: 23 passed

## 7. Coverage card without buttons when plans follow

- [x] 7.1 `EventMapper` re-sends the turn's serviceable coverage card (same surface id) without buttons and with "Plans available at this address are below." once the plan picker is sent; buttons stay when no plans follow; verify: `pytest SuperAgent/tests/test_sse.py -q` — verified: test_coverage_card_drops_its_buttons_once_plans_follow, test_coverage_card_keeps_its_buttons_when_no_plans_follow (192 gateway tests pass)
- [x] 7.2 Client updates a re-sent surface in place (keeps its position above the picker); verify: `npm run build` and `node --test src/a2ui/actedSurface.test.js` — verified: build succeeds, 7 passed (not clicked through in a browser)
- [x] 7.3 BASELINE §5 describes it; verify: `pytest tests/test_baseline_doc.py -q` — verified: 23 passed

## 8. No plan, no quote

- [x] 8.1 `names_a_plan`; a pending quote/order request naming no plan resumes with product_agent (plan list) instead; verify: `pytest SuperAgent/tests/test_handoff_rules.py -q` — verified: test_names_a_plan, test_quote_request_without_a_plan_resumes_with_the_plan_list, test_quote_request_naming_plans_resumes_with_the_offer_agent (195 gateway tests pass)
- [x] 8.2 Offer prompt: never quote a plan the customer did not name, pick or discuss; ask which plans instead; verify: `pytest OfferManagement/tests -q` — verified: 5 passed, 8 skipped (DB-backed); behaviour covered by golden evals (5.3, not run)
- [x] 8.3 BASELINE §5 and AGENTS.md handoff table; verify: `pytest tests/test_baseline_doc.py -q` — verified: 23 passed
