from super_agent.workflow import (
    MAX_HANDOFF_HOPS,
    PENDING_KEY,
    append_transcript,
    evaluate_handoff,
    gate_dispatch,
    is_general_product_question,
    is_pure_greeting,
    is_service_removal_request,
    names_a_plan,
    location_known,
    normalize_target,
    stored_coverage_note,
)

CUSTOMER = {"customer_id": "C1", "company_name": "Crane", "address": {"street": "1 A St", "city": "X", "state": "PA", "zip_code": "19103"}}


def test_greeting_detection():
    assert is_pure_greeting("Hi!")
    assert is_pure_greeting("good morning")
    assert is_pure_greeting("[GREETING] hello")
    assert not is_pure_greeting("hi, we're Crane.io at 1 A St")


def test_unknown_target_falls_back_to_faq():
    assert normalize_target({"target": "order_agent"}) == "order_agent"
    assert normalize_target({"target": "billing_bot"}) == "faq_agent"
    assert normalize_target(None) == "faq_agent"


def test_discovery_to_serviceability_uses_exact_zip():
    h = evaluate_handoff({"customer_context": CUSTOMER}, "discovery_agent", 0)
    assert h.target == "serviceability_agent"
    assert '"zip_code": "19103"' in h.message


def test_no_discovery_handoff_when_already_checked():
    state = {"customer_context": CUSTOMER, "serviceability_context": {"is_serviceable": True, "service_address": {"zip_code": "19103"}}}
    assert evaluate_handoff(state, "discovery_agent", 0) is None


def test_discovery_handoff_when_address_changed():
    state = {"customer_context": CUSTOMER, "serviceability_context": {"service_address": {"zip_code": "10001"}}}
    assert evaluate_handoff(state, "discovery_agent", 0).target == "serviceability_agent"


def test_scheduling_to_payment():
    state = {"appointment_confirmed_order": "ORD-1", "order_context": {"order_id": "ORD-1", "status": "pending_payment", "total_amount": 1250.5}}
    h = evaluate_handoff(state, "service_fulfillment_agent", 0)
    assert h.target == "payment_agent" and "ORD-1" in h.message and "$1,250.50" in h.message
    assert h.clear_keys == ("appointment_confirmed_order",)


def test_no_payment_handoff_when_paid():
    for status in ("completed", "approved"):
        state = {"appointment_confirmed_order": "ORD-1", "order_context": {"status": "pending_payment"}, "payment_context": {"status": status}}
        assert evaluate_handoff(state, "service_fulfillment_agent", 0) is None


def test_payment_handoff_for_a_second_order():
    """Order 1 was paid in this session; order 2 still gets the payment form (spec: payment handoff follows each order)."""
    state = {"appointment_confirmed_order": "ORD-2",
             "order_context": {"order_id": "ORD-2", "status": "pending_payment", "total_amount": 323.19},
             "payment_context": {"order_id": "ORD-1", "status": "completed"}}
    h = evaluate_handoff(state, "service_fulfillment_agent", 0)
    assert h.target == "payment_agent" and "ORD-2" in h.message and "$323.19" in h.message
    paid = {**state, "payment_context": {"order_id": "ORD-2", "status": "completed"}}
    assert evaluate_handoff(paid, "service_fulfillment_agent", 0) is None


def test_journey_flags_report_payment_of_the_current_order():
    from super_agent.workflow import journey_flags

    earlier = {"order_context": {"order_id": "ORD-2"}, "payment_context": {"order_id": "ORD-1", "status": "completed"}}
    assert journey_flags(earlier)["payment_status"] is None
    same = {"order_context": {"order_id": "ORD-2"}, "payment_context": {"order_id": "ORD-2", "status": "completed"}}
    assert journey_flags(same)["payment_status"] == "completed"


def test_hop_cap():
    assert evaluate_handoff({"customer_context": CUSTOMER}, "discovery_agent", MAX_HANDOFF_HOPS) is None


def test_transcript_is_bounded():
    t = ""
    for i in range(500):
        t = append_transcript(t, "user", f"message {i}")
    assert len(t) <= 2000 and t.endswith("message 499")


# --- returning customers (spec: conversation-orchestration) -----------------------

RETURNING = {"customer_id": "C1", "status": "known"}


def test_returning_customer_defers_serviceability_handoff():
    from super_agent.workflow import ACK_KEY, unacknowledged_returning_customer

    state = {"customer_context": CUSTOMER, "returning_customer_context": RETURNING}
    assert unacknowledged_returning_customer(state) == "C1"
    assert evaluate_handoff(state, "discovery_agent", 0) is None
    acknowledged = {**state, ACK_KEY: "C1"}
    assert unacknowledged_returning_customer(acknowledged) is None
    assert evaluate_handoff(acknowledged, "discovery_agent", 0).target == "serviceability_agent"


def test_returning_context_for_another_customer_does_not_defer():
    state = {"customer_context": CUSTOMER, "returning_customer_context": {"customer_id": "OTHER"}}
    assert evaluate_handoff(state, "discovery_agent", 0).target == "serviceability_agent"


def test_handoff_node_records_acknowledgement():
    import asyncio
    from types import SimpleNamespace

    from super_agent.workflow import ACK_KEY, HandoffPolicyNode

    node = HandoffPolicyNode(name="handoff_policy")
    ctx = SimpleNamespace(state={"last_agent": "discovery_agent", "customer_context": CUSTOMER, "returning_customer_context": RETURNING})

    async def run():
        return [e async for e in node.run_node_impl(ctx=ctx, node_input="Welcome back!")]

    (event,) = asyncio.run(run())
    assert event.actions.state_delta[ACK_KEY] == "C1"
    assert "handoff_hops" not in event.actions.state_delta  # no serviceability handoff this turn


# --- order -> scheduling (spec: guided-checkout) ------------------------------

ORDER = {"order_id": "ORD-1", "status": "pending_payment", "service_type": "Business Fiber 1 Gbps",
         "service_address": "314 Main Street, Philadelphia, PA 19103", "total_amount": 224.1}


def test_order_created_hands_off_to_scheduling():
    h = evaluate_handoff({"order_created_order": "ORD-1", "order_context": ORDER}, "order_agent", 0)
    assert h.target == "service_fulfillment_agent"
    assert "ORD-1" in h.message and "check_availability" in h.message and "314 Main Street" in h.message
    assert h.clear_keys == ("order_created_order",)


def test_no_scheduling_handoff_without_new_order_or_when_scheduled():
    assert evaluate_handoff({"order_context": ORDER}, "order_agent", 0) is None
    scheduled = {**ORDER, "installation": {"status": "scheduled"}}
    assert evaluate_handoff({"order_created_order": "ORD-1", "order_context": scheduled}, "order_agent", 0) is None
    assert evaluate_handoff({"order_created_order": "ORD-1", "order_context": ORDER,
                             "installation_scheduled_order": "ORD-1"}, "order_agent", 0) is None
    paid = {**ORDER, "status": "paid"}
    assert evaluate_handoff({"order_created_order": "ORD-1", "order_context": paid}, "order_agent", 0) is None
    assert evaluate_handoff({"order_created_order": "ORD-1", "order_context": ORDER}, "order_agent",
                            MAX_HANDOFF_HOPS) is None


def test_payment_handoff_asks_for_the_secure_form():
    state = {"appointment_confirmed_order": "ORD-1", "order_context": ORDER}
    h = evaluate_handoff(state, "service_fulfillment_agent", 0)
    assert h.target == "payment_agent" and "get_payment_methods" in h.message and "$224.10" in h.message


# --- quote selection ----------------------------------------------------------

import asyncio  # noqa: E402

from super_agent import workflow  # noqa: E402


def _select(state, message, monkeypatch, found=None):
    calls = []

    def fake_load(offer_id, customer_id):
        calls.append((offer_id, customer_id))
        return found

    monkeypatch.setattr(workflow, "_load_offer", fake_load)
    return asyncio.run(workflow._selected_offer(state, message)), calls


def test_named_quote_becomes_offer_context(monkeypatch):
    state = {"customer_context": CUSTOMER, "offer_context": {"offer_id": "OFF-520C223CCB"}}
    chosen = {"offer_id": "OFF-11EB15AA3C", "term_months": 24, "selected": True}
    result, calls = _select(state, "I'll take quote OFF-11EB15AA3C (24 months). Please place my order.",
                            monkeypatch, chosen)
    assert result == chosen and calls == [("OFF-11EB15AA3C", "C1")]


def test_current_or_unknown_quote_is_not_loaded(monkeypatch):
    state = {"customer_context": CUSTOMER, "offer_context": {"offer_id": "OFF-520C223CCB"}}
    assert _select(state, "I'll take quote OFF-520C223CCB", monkeypatch, {"x": 1}) == (None, [])
    assert _select(state, "place my order", monkeypatch, {"x": 1}) == (None, [])
    assert _select({"offer_context": {}}, "quote OFF-11EB15AA3C", monkeypatch, {"x": 1}) == (None, [])
    assert _select(state, "quote OFF-11EB15AA3C", monkeypatch, None)[0] is None


# --- contact before order (spec: guided-checkout) -----------------------------

def test_saved_contact_resumes_the_waiting_order():
    customer = {**CUSTOMER, "contact": {"name": "Jane", "email": "jane@crane.io"}}
    h = evaluate_handoff({"customer_context": customer, "order_waiting_for_contact": True}, "discovery_agent", 0)
    assert h.target == "order_agent" and "create_order" in h.message and "jane@crane.io" in h.message
    assert h.clear_keys == ("order_waiting_for_contact",)


def test_no_order_handoff_without_email_or_waiting_order():
    waiting = {"customer_context": CUSTOMER, "order_waiting_for_contact": True,
               "serviceability_context": {"service_address": {"zip_code": "19103"}}}
    assert evaluate_handoff(waiting, "discovery_agent", 0) is None
    customer = {**CUSTOMER, "contact": {"email": "jane@crane.io"}}
    state = {"customer_context": customer, "serviceability_context": {"service_address": {"zip_code": "19103"}}}
    assert evaluate_handoff(state, "discovery_agent", 0) is None


# --- contact before coverage (spec: conversation-orchestration) ---------------

def test_new_registration_waits_for_the_contact_before_coverage():
    waiting = {"customer_context": CUSTOMER, "registration_waiting_for_contact": True}
    assert evaluate_handoff(waiting, "discovery_agent", 0) is None

    saved = {"customer_context": {**CUSTOMER, "contact": {"name": "Jane", "email": "jane@crane.io"}},
             "registration_waiting_for_contact": True}
    h = evaluate_handoff(saved, "discovery_agent", 0)
    assert h.target == "serviceability_agent" and '"zip_code": "19103"' in h.message
    assert h.clear_keys == ("registration_waiting_for_contact",)

    plain = evaluate_handoff({"customer_context": CUSTOMER}, "discovery_agent", 0)
    assert plain.target == "serviceability_agent" and plain.clear_keys == ()


def _plugin_event(name, response, state=None):
    import asyncio
    from types import SimpleNamespace

    from super_agent.plugins import ContextBridgePlugin

    part = SimpleNamespace(function_response=SimpleNamespace(name=name, response=response))
    event = SimpleNamespace(author="discovery_agent", content=SimpleNamespace(parts=[part]),
                            actions=SimpleNamespace(state_delta={}))
    ctx = SimpleNamespace(session=SimpleNamespace(id="s1", state=state or {}))
    asyncio.run(ContextBridgePlugin().on_event_callback(invocation_context=ctx, event=event))
    return event.actions.state_delta


def test_plugin_flags_registration_without_contact():
    from sales_common.context import CONTEXT_UPDATE_KEY

    registered = {"success": True, "customer_id": "C1", "company_name": "Crane",
                  CONTEXT_UPDATE_KEY: {"customer_context": CUSTOMER}}
    assert _plugin_event("add_new_company", registered)["registration_waiting_for_contact"] is True

    with_contact = {"customer_context": {**CUSTOMER, "contact": {"email": "jane@crane.io"}}}
    assert "registration_waiting_for_contact" not in _plugin_event("add_new_company", {"success": True}, with_contact)
    assert "registration_waiting_for_contact" not in _plugin_event("add_new_company", {"success": False})


# --- provisioning after payment (spec: conversation-orchestration) ------------

def _paid(installation_status):
    order = {"order_id": "ORD-1", "status": "paid"}
    if installation_status:
        order["installation"] = {"appointment_id": "APT-1", "status": installation_status}
    return {"order_context": order, "payment_completed_order": "ORD-1"}


def test_payment_hands_off_to_provisioning():
    h = evaluate_handoff(_paid("scheduled"), "payment_agent", 0)
    assert h.target == "service_fulfillment_agent"
    assert "ORD-1" in h.message and "provision_equipment" in h.message and "dispatch_technician" in h.message
    assert "Do not activate" in h.message
    assert h.clear_keys == ("payment_completed_order",)


def test_no_provisioning_handoff_when_dispatched_or_unscheduled():
    assert evaluate_handoff(_paid("dispatched"), "payment_agent", 0) is None
    assert evaluate_handoff(_paid(None), "payment_agent", 0) is None
    no_payment = {"order_context": {"installation": {"status": "scheduled"}}}
    assert evaluate_handoff(no_payment, "payment_agent", 0) is None
    assert evaluate_handoff(_paid("scheduled"), "payment_agent", MAX_HANDOFF_HOPS) is None  # hop limit


def test_plugin_records_completed_payment():
    paid = {"success": True, "order_id": "ORD-1", "status": "completed", "transaction_id": "TXN-1"}
    assert _plugin_event("process_payment", paid)["payment_completed_order"] == "ORD-1"
    declined = {"success": False, "order_id": "ORD-1", "status": "declined"}
    assert "payment_completed_order" not in _plugin_event("process_payment", declined)


# --- location first (spec: location-first-journey) ----------------------------

SVC = {"is_serviceable": True, "infrastructure_type": "FTTP", "max_speed_mbps": 5000,
       "available_products": ["FIB-1G", "FIB-5G"],
       "service_address": {"street": "213 Main Street", "city": "Philadelphia", "state": "PA", "zip_code": "19103"}}
PLANS_Q = "What are your current internet, security and voice plans?"


def test_hop_limit_is_three():
    assert MAX_HANDOFF_HOPS == 3


def test_location_known():
    assert not location_known({})
    assert not location_known({"customer_context": {"customer_id": "C1", "address": {}}})
    assert location_known({"customer_context": CUSTOMER})
    assert location_known({"serviceability_context": SVC})


def test_plans_without_location_go_to_discovery_first():
    for target in ("product_agent", "offer_management_agent", "order_agent"):
        routed, outbound, extra = gate_dispatch({}, target, PLANS_Q)
        assert routed == "discovery_agent"
        assert outbound.startswith(PLANS_Q) and "business name" in outbound and "email" in outbound
        assert extra == {PENDING_KEY: {"target": target, "message": PLANS_Q}}


def test_no_gate_with_location_or_for_other_agents():
    assert gate_dispatch({"serviceability_context": SVC}, "product_agent", PLANS_Q) == ("product_agent", PLANS_Q, {})
    assert gate_dispatch({}, "faq_agent", "support hours?") == ("faq_agent", "support hours?", {})
    assert gate_dispatch({}, "discovery_agent", "We're Crane") == ("discovery_agent", "We're Crane", {})


def test_general_product_questions_are_recognized():
    for message in (
        "What is SD-WAN?",
        "How does UCaaS work?",
        "What's the difference between fiber and coax?",
        "Explain DOCSIS 3.1",
        "Can you explain what FTTP means?",
        "What does SD-WAN Enterprise include?",
    ):
        assert is_general_product_question(message), message
    for message in (
        PLANS_Q,
        "What security options do you offer?",
        "What is the price of Fiber 5 Gbps?",
        "Is fiber available at my office?",
        "Tell me about your security plans",
        "Show me internet plans",
        "How much is SD-WAN Enterprise?",
        "What internet speeds can I get?",
        "",
    ):
        assert not is_general_product_question(message), message


def test_general_product_question_skips_the_gate_and_keeps_pending():
    assert gate_dispatch({}, "product_agent", "What is SD-WAN?") == ("product_agent", "What is SD-WAN?", {})
    pending = {PENDING_KEY: {"target": "product_agent", "message": PLANS_Q}}
    assert gate_dispatch(pending, "product_agent", "How does UCaaS work?")[2] == {}
    # only product knowledge is exempt: quotes and orders still wait for the address
    assert gate_dispatch({}, "offer_management_agent", "What is a term discount?")[0] == "discovery_agent"


def test_gated_target_with_location_clears_a_stale_pending_request():
    state = {"serviceability_context": SVC, PENDING_KEY: {"target": "product_agent", "message": "x"}}
    assert gate_dispatch(state, "offer_management_agent", "quote FIB-5G")[2] == {PENDING_KEY: None}


def test_pending_request_resumes_after_serviceable_check():
    state = {"customer_context": CUSTOMER, "serviceability_context": SVC,
             PENDING_KEY: {"target": "product_agent", "message": PLANS_Q}}
    h = evaluate_handoff(state, "serviceability_agent", 1)
    assert h.target == "product_agent" and PLANS_Q in h.message
    assert "FIB-5G" in h.message and "FTTP" in h.message
    assert h.clear_keys == (PENDING_KEY,)


def test_names_a_plan():
    for message in ("Quote me Fiber 5 Gbps and UCaaS", "quote for FIB-5G", "I want the 1 Gbps fiber",
                    "SD-WAN Enterprise pricing please", "Business Voice Standard quote", "3 lines of mobile unlimited"):
        assert names_a_plan(message), message
    for message in ("I'd like a quote for business internet for my office", "How much does business internet cost?",
                    "Get me a quote for voice and internet", "place my order", ""):
        assert not names_a_plan(message), message


def test_quote_request_without_a_plan_resumes_with_the_plan_list():
    request = "I'd like a quote for business internet for my office"
    for target in ("offer_management_agent", "order_agent"):
        state = {"customer_context": CUSTOMER, "serviceability_context": SVC,
                 PENDING_KEY: {"target": target, "message": request}}
        h = evaluate_handoff(state, "serviceability_agent", 1)
        assert h.target == "product_agent" and request in h.message and "pick what to quote" in h.message
        assert h.clear_keys == (PENDING_KEY,)


def test_quote_request_naming_plans_resumes_with_the_offer_agent():
    state = {"customer_context": CUSTOMER, "serviceability_context": SVC,
             PENDING_KEY: {"target": "offer_management_agent", "message": "Quote me Fiber 5 Gbps and UCaaS"}}
    assert evaluate_handoff(state, "serviceability_agent", 1).target == "offer_management_agent"


def test_pending_request_waits_when_not_serviceable_or_unchecked():
    pending = {PENDING_KEY: {"target": "order_agent", "message": "place my order"}}
    assert evaluate_handoff({**pending, "serviceability_context": {"is_serviceable": False}}, "serviceability_agent", 1) is None
    assert evaluate_handoff(pending, "serviceability_agent", 1) is None


def test_pending_request_resumes_after_discovery_when_address_already_checked():
    state = {"customer_context": CUSTOMER, "serviceability_context": SVC,
             PENDING_KEY: {"target": "offer_management_agent", "message": "quote FIB-5G"}}
    assert evaluate_handoff(state, "discovery_agent", 0).target == "offer_management_agent"


def test_discovery_still_checks_coverage_before_resuming():
    state = {"customer_context": CUSTOMER, PENDING_KEY: {"target": "product_agent", "message": PLANS_Q}}
    assert evaluate_handoff(state, "discovery_agent", 0).target == "serviceability_agent"


def test_stored_coverage_note_for_the_checked_zip_only():
    state = {"customer_context": CUSTOMER, "serviceability_context": SVC}
    note = stored_coverage_note(state, "is service available at my office?")
    assert note and "already checked" in note and "19103" in note
    assert stored_coverage_note(state, "can you check 100 Pine St, Hartford CT 06103?") is None
    assert stored_coverage_note({"customer_context": CUSTOMER}, "is service available?") is None
    routed, outbound, _ = gate_dispatch(state, "serviceability_agent", "is service available?")
    assert routed == "serviceability_agent" and "already checked" in outbound


# --- removing an existing service (spec: conversation-orchestration, removal requests reach the order agent)

REMOVE_Q = "I would like to remove my SDWAN service."


def test_removal_requests_are_recognized():
    for message in (REMOVE_Q, "Please disconnect our voice service", "cancel my fiber service",
                    "terminate our SD-WAN contract", "I want to get rid of my mobile lines",
                    "Please remove the SD-WAN from my account"):
        assert is_service_removal_request(message), message
    for message in ("cancel my order", "cancel our order ORD-1", "Please remove the SD-WAN from my cart",
                    "cancel my installation appointment", "remove my payment card", "cancel my quote",
                    "Actually, remove the SD-WAN", "What is your cancellation policy?", ""):
        assert not is_service_removal_request(message), message


def test_identified_customer_removal_skips_the_location_gate():
    state = {"customer_context": {"customer_id": "C1", "company_name": "Crane"}}  # no address on file
    assert gate_dispatch(state, "order_agent", REMOVE_Q) == ("order_agent", REMOVE_Q, {})
    stale = {**state, PENDING_KEY: {"target": "product_agent", "message": "x"}}
    assert gate_dispatch(stale, "order_agent", REMOVE_Q)[2] == {PENDING_KEY: None}


def test_unidentified_removal_goes_to_discovery_to_find_the_account():
    routed, outbound, extra = gate_dispatch({}, "order_agent", REMOVE_Q)
    assert routed == "discovery_agent"
    assert outbound.startswith(REMOVE_Q) and "business name" in outbound and "plans and pricing" not in outbound
    assert extra == {PENDING_KEY: {"target": "order_agent", "message": REMOVE_Q, "kind": "service_removal"}}


def test_removal_resumes_with_order_once_discovery_identifies_the_customer():
    pending = {PENDING_KEY: {"target": "order_agent", "message": REMOVE_Q, "kind": "service_removal"}}
    assert evaluate_handoff(pending, "discovery_agent", 0) is None  # still unknown: discovery asked
    state = {**pending, "customer_context": CUSTOMER}  # ZIP not checked: no coverage check first
    h = evaluate_handoff(state, "discovery_agent", 0)
    assert h.target == "order_agent" and REMOVE_Q in h.message and "get_service_removal_terms" in h.message
    assert h.clear_keys == (PENDING_KEY,)
    returning = {**state, "returning_customer_context": {"customer_id": "C1"}}  # first identified this turn
    assert evaluate_handoff(returning, "discovery_agent", 0).target == "order_agent"


def test_removal_request_never_resumes_after_a_coverage_check():
    state = {"customer_context": CUSTOMER, "serviceability_context": SVC,
             PENDING_KEY: {"target": "order_agent", "message": REMOVE_Q, "kind": "service_removal"}}
    assert evaluate_handoff(state, "serviceability_agent", 1) is None


def test_router_sends_removal_to_order_and_policy_questions_to_faq():
    from super_agent.prompts import ROUTER_INSTRUCTION

    assert "remove my SD-WAN service" in ROUTER_INSTRUCTION
    assert "I would like to remove my SDWAN service" in ROUTER_INSTRUCTION
    assert "early termination fee?\") -> faq_agent" in ROUTER_INSTRUCTION
