## 1. Shared library and data (libs/sales_common, db)

- [x] 1.1 `summarize_services` adds `ordered_at` and the order's `term_months` per service; verify: `pytest libs/sales_common/tests/test_customer_services.py -q` — verified: test_each_service_carries_its_order_date_and_term (5 passed, 1 DB-backed skipped)
- [x] 1.2 `NOTIFICATION_TYPES` gains `service_change_request`; verify: unit test — verified: test_service_change_request_is_a_notification_type; CustomerCommunicationAgent test_every_outbox_type_has_a_template and test_templates_render_with_and_without_args[service_change_request] pass
- [x] 1.3 `db/migrations/007_service_change_requests.sql` (table, request_type/status check constraints, `(customer_id, status)` index); verify: DB-backed test — written: OrderAgent test_request_round_trip_in_postgres (applies migrations, round-trips a request, rejects request_type `upgrade`); SKIPPED here, no local Postgres (Docker daemon not running, `TEST_DATABASE_URL` unset)

## 2. Order agent (OrderAgent)

- [x] 2.1 `tools/service_change_tools.py`: `match_services`, `removal_terms` (pure), `get_service_removal_terms`, `request_service_removal` (insert + outbox in one transaction, duplicate guard, order-email fallback); verify: `pytest OrderAgent/tests/test_service_change_tools.py -q` — verified: 9 matching cases, terms (30 months / $2,250.00, partial month, day clamp, not active → 0, no term → null, past term → 0), errors (customer_not_identified, ambiguous_service, service_not_found, no_existing_services), open request reported, disconnect recorded + emailed in the same conn, callback falls back to the order email, duplicate not re-created, invalid type refused (25 passed; DB round trip skipped)
- [x] 2.2 Register both tools in `build_agent()` and `tools/__init__.py`; verify: agent tool list test — verified: test_construction now expects 13 tools (passes)
- [x] 2.3 Prompt: "Removing an Existing Service" flow; cancel_order guidance continues with the removal flow instead of "handled separately"; verify: prompt content test + ScriptLlm agent test — verified: test_prompt_never_hands_removal_off, test_agent_calls_the_terms_tool_for_a_removal ("I would like to remove my SDWAN service." → get_service_removal_terms → SDWAN-PRO)

## 3. Customer communication (CustomerCommunicationAgent)

- [x] 3.1 `service_change_request` template + `TEMPLATE_ARGS`, `request_id` first in `_REFERENCE_KEYS`; verify: `pytest CustomerCommunicationAgent/tests -q` — verified: test_service_change_request_email_states_the_ticket_and_terms, test_retention_callback_email_for_a_service_not_active_yet, test_each_request_has_its_own_dedup_key (32 passed, 20 DB-backed skipped)

## 4. Gateway (SuperAgent)

- [x] 4.1 `is_service_removal_request`, location-gate exemption, `REMOVAL_NOTE` + `pending_request.kind`, discovery → order_agent resume, `_resume_pending` skips removal; verify: `pytest SuperAgent/tests/test_handoff_rules.py -q` — verified: test_removal_requests_are_recognized (6 positive, 9 negative incl. "cancel my order", "remove … from my cart"), test_identified_customer_removal_skips_the_location_gate, test_unidentified_removal_goes_to_discovery_to_find_the_account, test_removal_resumes_with_order_once_discovery_identifies_the_customer (also for a first-identified returning customer), test_removal_request_never_resumes_after_a_coverage_check (47 passed)
- [x] 4.2 Router prompt: order_agent scope + rule 5 (removal → order_agent, policy questions → faq_agent); verify: prompt content test — verified: test_router_sends_removal_to_order_and_policy_questions_to_faq
- [x] 4.3 A2UI `service_change` surfaces for terms and request; verify: `pytest SuperAgent/tests/test_a2ui.py -q` — verified: terms card (catalog-valid, figures, both buttons and their messages), open-request card without buttons, not-active fee text, request card keyed `service-request-<id>`, errors give no card (SuperAgent suite 217 passed, 13 skipped)

## 5. Docs, corpus and evals

- [x] 5.1 FAQ `cancellation_and_changes.md` "How do I remove a service I already have?"; verify: review — verified: states terms, the two choices, request number by email, service active until disconnect, no charge before activation; consistent with the 50% rule above it. FAQ golden eval not run (billed)
- [x] 5.2 `evals/golden/tool_schemas.json` order_agent gains both tools (edited by hand: `--snapshot-tools` needs the MCP services running); verify: `pytest evals -q` — verified: 65 passed, 16 skipped
- [x] 5.3 BASELINE §3–§6, §9; OrderAgent/AGENTS.md; db/README.md (ownership + migration 007); SuperAgent/README.md (dispatch + handoff); verify: `pytest tests/test_baseline_doc.py -q` — verified: 23 passed
- [x] 5.4 Full suites; verify: per-service pytest — verified: OrderAgent 31 passed/13 skipped; CustomerCommunicationAgent 32/20; SuperAgent 217/13; evals 65/16; baseline 23; OfferManagement, DiscoveryAgent, PaymentAgent, ServiceFulfillmentAgent, FAQAgent pass. libs/sales_common 101 passed, 1 failed: test_mcp_client_sends_id_token_without_request_context, which also fails on a clean checkout of HEAD and is unrelated (mcp_client untouched). Billed golden evals (`scripts/eval.sh`) NOT run (project rule); order_agent, router and faq goldens may need re-recording in a later eval run
