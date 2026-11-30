import pytest
from google.adk.events import Event, EventActions
from google.genai import types

from api.sse import EventMapper


def _text_event(author, text):
    return Event(author=author, invocation_id="i", content=types.Content(role="model", parts=[types.Part(text=text)]))


def _fr_event(author, name, response):
    return Event(author=author, invocation_id="i", content=types.Content(role="user", parts=[
        types.Part(function_response=types.FunctionResponse(name=name, response=response))]))


def _no_progress(payloads):
    return [p for p in payloads if p["type"] != "progress"]


def test_only_domain_agents_stream_and_duplicates_dropped():
    m = EventMapper()
    assert m.consume(_text_event("route_intent", '{"target": "x"}')) == []
    assert m.consume(_text_event("sales_journey", "internal")) == []
    first = m.consume(_text_event("order_agent", "Order ORD-1 created"))
    dup = m.consume(_text_event("order_agent", "Order ORD-1 created"))
    assert first == [{"type": "progress", "stage": "agent", "agent": "order_agent"},
                     {"type": "token", "content": "Order ORD-1 created", "author": "order_agent"}]
    assert dup == []


def test_separator_between_agents():
    m = EventMapper()
    m.consume(_text_event("discovery_agent", "Welcome"))
    out = _no_progress(m.consume(_text_event("serviceability_agent", "Serviceable")))
    assert out[0]["content"] == "\n\n" and out[1]["author"] == "serviceability_agent"


def test_quote_card_and_context_update_stripped():
    m = EventMapper()
    out = m.consume(_fr_event("offer_management_agent", "generate_offer_quote",
                              {"offer_id": "OFF-1", "total_price": 10.0, "_context_update": {"offer_context": {}}}))
    card = [p for p in out if p["type"] == "structured_card"][0]
    assert card["card_type"] == "quote" and "_context_update" not in card["data"]


def test_payment_completed_updates_order_status():
    m = EventMapper()
    out = m.consume(_fr_event("payment_agent", "process_payment", {"success": True, "status": "completed"}))
    assert {"type": "activity_update", "category": "order", "tool": "payment_update",
            "data": {"payment_status": "paid", "status": "confirmed"}} in out


def test_current_target_tracked_from_route():
    m = EventMapper()
    m.consume(Event(author="sales_journey", invocation_id="i", actions=EventActions(route="payment_agent")))
    assert m.current_target == "payment_agent"


def test_cart_update():
    m = EventMapper()
    out = m.consume(_fr_event("order_agent", "add_to_cart", {"success": True, "cart": {"cart_id": "C1", "items": [1]}}))
    assert out[-1]["type"] == "cart_update" and out[-1]["data"]["cart_id"] == "C1"


_QUOTE = {"offer_id": "OFF-1", "monthly_total": 450.0, "items": [
    {"product_name": "Fiber 1 Gbps", "quantity": 1, "price_points": {"unit_price": 450.0}, "final_price": 450.0}]}


def test_a2ui_surface_emitted_next_to_quote_card():
    m = EventMapper()
    out = m.consume(_fr_event("offer_management_agent", "generate_offer_quote",
                              {**_QUOTE, "_context_update": {"offer_context": {}}}))
    types_ = [p["type"] for p in out]
    assert "structured_card" in types_
    a2ui = [p for p in out if p["type"] == "a2ui"]
    assert len(a2ui) == 1
    event = a2ui[0]
    assert event["tool"] == "generate_offer_quote" and event["author"] == "offer_management_agent"
    assert event["kind"] == "quote"
    assert event["operations"][0]["createSurface"]["surfaceId"] == event["surface_id"]
    assert "_context_update" not in str(event["operations"])


def test_a2ui_repeated_result_sent_once():
    m = EventMapper()
    first = m.consume(_fr_event("offer_management_agent", "generate_offer_quote", _QUOTE))
    again = m.consume(_fr_event("offer_management_agent", "generate_offer_quote", _QUOTE))
    assert [p["type"] for p in first].count("a2ui") == 1
    assert [p["type"] for p in again].count("a2ui") == 0


def test_a2ui_disabled():
    m = EventMapper(a2ui_enabled=False)
    out = m.consume(_fr_event("offer_management_agent", "generate_offer_quote", _QUOTE))
    assert "structured_card" in [p["type"] for p in out]
    assert all(p["type"] != "a2ui" for p in out)


def test_a2ui_from_mcp_serviceability_result():
    payload = {"serviceable": True, "address": {"street": "1 Main St", "city": "Philadelphia", "state": "PA",
                                                 "zip_code": "19103"},
               "infrastructure_type": "FTTP", "max_speed_mbps": 5000}
    m = EventMapper()
    out = m.consume(_fr_event("serviceability_agent", "check_service_availability",
                              {"content": [{"type": "text", "text": "{}"}], "structuredContent": payload}))
    assert [p["kind"] for p in out if p["type"] == "a2ui"] == ["serviceability"]


def test_payment_tokens_never_reach_the_browser():
    m = EventMapper()
    out = m.consume(_fr_event("payment_agent", "process_payment", {
        "success": True, "status": "completed", "amount": 10.0, "order_id": "ORD-1",
        "payment_method_token": "tok_abc", "payment_method": "tok_abc", "transaction_id": "TXN-1"}))
    assert out and "tok_" not in str(out)


def test_selected_quote_updates_the_quote_panel():
    m = EventMapper()
    offer = {"offer_id": "OFF-11EB15AA3C", "term_months": 24, "monthly_total": 236.55, "selected": True}
    out = m.consume(Event(author="prepare_turn", invocation_id="i", actions=EventActions(state_delta={"offer_context": offer})))
    assert out == [{"type": "activity_update", "category": "quote", "tool": "select_quote", "data": offer}]
    assert m.state["offer_context"]["offer_id"] == "OFF-11EB15AA3C"


# --- progress (spec: conversation-orchestration, turn progress events) -------

def _route_event(target):
    return Event(author="sales_journey", invocation_id="i", actions=EventActions(route=target))


def test_progress_once_per_agent_across_a_handoff():
    m = EventMapper()
    out = m.consume(_route_event("discovery_agent"))
    out += m.consume(_text_event("discovery_agent", "Welcome"))
    out += m.consume(_fr_event("discovery_agent", "add_new_company", {"success": True}))
    out += m.consume(_route_event("serviceability_agent"))
    out += m.consume(_text_event("serviceability_agent", "Serviceable"))
    progress = [p for p in out if p["type"] == "progress"]
    assert progress == [
        {"type": "progress", "stage": "agent", "agent": "discovery_agent"},
        {"type": "progress", "stage": "agent", "agent": "serviceability_agent"},
    ]


def test_routing_bookkeeping_gives_no_progress():
    m = EventMapper()
    assert m.consume(_text_event("route_intent", '{"target": "x"}')) == []
    assert m.consume(_route_event("not_an_agent")) == []


# --- queued notifications (spec: conversation-orchestration, email dispatch) -

@pytest.mark.parametrize("tool,response", [
    ("process_payment", {"success": True, "status": "completed", "notification_id": "NTF-1"}),
    ("create_order", {"success": True, "order_id": "ORD-1", "email_notification_id": "NTF-2"}),
    ("schedule_installation", {"success": True, "notification_queued": True}),
    ("process_payment", {"success": True, "email_confirmation_queued": True}),
    ("generate_offer_quote", {"offer_id": "OFF-1", "notification_sent": {"notification_id": "NTF-3"}}),
])
def test_queued_notification_detected(tool, response):
    m = EventMapper()
    m.consume(_fr_event("order_agent", tool, response))
    assert m.notification_queued is True


@pytest.mark.parametrize("response", [
    {"success": True, "notification_queued": False},
    {"success": True, "email_confirmation_queued": False, "notification_id": None},
    {"offer_id": "OFF-1"},
])
def test_no_queued_notification(response):
    m = EventMapper()
    m.consume(_fr_event("order_agent", "create_order", response))
    assert m.notification_queued is False


@pytest.mark.parametrize("tool,response,ids", [
    ("create_order", {"success": True, "email_notification_id": "N-O"}, ["N-O"]),
    ("process_payment", {"success": True, "notification_id": "N-P", "email_confirmation_queued": True}, ["N-P"]),
    ("schedule_installation", {"success": True, "notification_queued": True, "notification_id": "N-S"}, ["N-S"]),
    ("generate_offer_quote", {"offer_id": "OFF-1", "notification_sent": {"notification_id": "N-Q"}}, ["N-Q"]),
    ("create_order", {"success": False, "error": "contact_email_required"}, []),
])
def test_notification_ids_collected(tool, response, ids):
    m = EventMapper(a2ui_enabled=False)
    m.consume(_fr_event("order_agent", tool, response))
    assert m.notification_ids == ids


# --- location-first-journey ----------------------------------------------------------

def _a2ui(payloads):
    return [p for p in payloads if p["type"] == "a2ui"]


def test_product_lists_of_a_turn_merge_into_one_picker():
    m = EventMapper()
    voice = {"products": [{"product_id": "VOICE-BAS", "product_name": "Business Voice Basic", "category": "Voice"}],
             "category": "Voice"}
    sdwan = {"products": [{"product_id": "SDWAN-ENT", "product_name": "SD-WAN Enterprise", "category": "SD-WAN"}],
             "category": "SD-WAN"}
    [first] = _a2ui(m.consume(_fr_event("product_agent", "list_available_products", voice)))
    [second] = _a2ui(m.consume(_fr_event("product_agent", "list_available_products", sdwan)))
    assert second["surface_id"] == first["surface_id"]
    picker = [n for n in second["operations"][0]["createSurface"]["components"] if n["component"] == "ChoicePicker"][0]
    assert [o["label"] for o in picker["options"]] == ["Business Voice Basic", "SD-WAN Enterprise"]
    assert _a2ui(m.consume(_fr_event("product_agent", "list_available_products", sdwan))) == []  # repeat


def test_registration_contact_card_waits_and_is_dropped_once_saved():
    company = {"success": True, "customer_id": "C1", "company_name": "Bhubhu Inc"}
    m = EventMapper()
    assert _a2ui(m.consume(_fr_event("discovery_agent", "add_new_company", company))) == []
    m.consume(_fr_event("discovery_agent", "add_new_contact", {"success": True, "_context_update": {
        "customer_context": {"customer_id": "C1", "contact": {"name": "Sam", "email": "sam@bhubhu.com"}}}}))
    assert m.finish() == []

    m = EventMapper()
    m.consume(_fr_event("discovery_agent", "add_new_company", company))
    [card] = m.finish()
    assert card["type"] == "a2ui" and card["kind"] == "contact"
    assert m.finish() == []


_COVERAGE = {"serviceable": True, "infrastructure_type": "FTTP", "max_speed_mbps": 5000,
             "estimated_install_days": 5, "available_product_categories": ["Internet", "Voice"],
             "available_products": ["FIB-1G", "FIB-5G"]}
_FIBER = {"products": [{"product_id": "FIB-1G", "product_name": "Business Fiber 1 Gbps", "category": "Internet"}],
          "category": "Internet"}


def _components(payload):
    return payload["operations"][0]["createSurface"]["components"]


def _button_labels(payload):
    return [n["label"] for n in _components(payload) if n["component"] == "Button"]


def test_coverage_card_drops_its_buttons_once_plans_follow():
    m = EventMapper()
    [card] = _a2ui(m.consume(_fr_event("serviceability_agent", "check_service_availability", _COVERAGE)))
    assert card["kind"] == "serviceability" and len(_button_labels(card)) == 2
    picker, updated = _a2ui(m.consume(_fr_event("product_agent", "list_available_products", _FIBER)))
    assert picker["kind"] == "products"
    assert updated["surface_id"] == card["surface_id"] and updated["kind"] == "serviceability"
    assert _button_labels(updated) == []
    assert any(n.get("text") == "Plans available at this address are below." for n in _components(updated))
    more = {"products": [{"product_id": "FIB-5G", "product_name": "Business Fiber 5 Gbps", "category": "Internet"}]}
    assert [p["kind"] for p in _a2ui(m.consume(_fr_event("product_agent", "list_available_products", more)))] == [
        "products"]  # the coverage card is re-sent once


def test_coverage_card_keeps_its_buttons_when_no_plans_follow():
    m = EventMapper()
    [card] = _a2ui(m.consume(_fr_event("serviceability_agent", "check_service_availability", _COVERAGE)))
    assert len(_button_labels(card)) == 2
    assert m.finish() == []


# --- one surface per cart, quote and order (spec: generative-ui) ---------------------------------------


def _cart(items):
    return {"success": True, "cart_id": "CART-1",
            "cart": {"cart_id": "CART-1", "items": items, "total_amount": sum(i["subtotal"] for i in items)}}


_FIB_LINE = {"service_type": "Business Fiber 1 Gbps", "price": 212.89, "quantity": 1, "subtotal": 212.89}
_VOICE_LINE = {"service_type": "Business Voice Standard", "price": 20.52, "quantity": 1, "subtotal": 20.52}


def test_cart_card_is_sent_once_at_the_end_of_the_turn():
    m = EventMapper()
    assert _a2ui(m.consume(_fr_event("order_agent", "add_to_cart", _cart([_FIB_LINE])))) == []
    assert _a2ui(m.consume(_fr_event("order_agent", "add_to_cart", _cart([_FIB_LINE, _VOICE_LINE])))) == []
    [card] = m.finish()
    assert card["kind"] == "cart" and card["surface_id"] == "cart-CART-1"
    assert "Business Voice Standard" in str(card["operations"])


def test_no_cart_card_when_the_turn_creates_the_order():
    m = EventMapper()
    m.consume(_fr_event("order_agent", "add_to_cart", _cart([_FIB_LINE])))
    order = {"success": True, "order_id": "ORD-1", "status": "pending_payment", "total_amount": 212.89,
             "service_type": "Business Fiber 1 Gbps"}
    [card] = _a2ui(m.consume(_fr_event("order_agent", "create_order", order)))
    assert card["kind"] == "order" and card["surface_id"] == "order-ORD-1"
    m.consume(_fr_event("order_agent", "get_cart", _cart([_FIB_LINE])))
    assert m.finish() == []


def test_repeated_quote_is_one_surface():
    m = EventMapper()
    quote = {"offer_id": "OFF-1", "items": [], "total_price": 10.0, "monthly_total": 10.0}
    first = _a2ui(m.consume(_fr_event("offer_management_agent", "generate_offer_quote", quote)))
    again = _a2ui(m.consume(_fr_event("offer_management_agent", "generate_offer_quote",
                                      {**quote, "notification_sent": {"notification_id": "N2"}})))
    assert [c["surface_id"] for c in first] == ["quote-OFF-1"] and again == []
