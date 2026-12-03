"""A2UI surfaces built from tool results (spec: generative-ui).

Surfaces are checked against the exported catalog
(``server/a2ui/catalog.json``, from ``client/scripts/export_a2ui_catalog.mjs``):
component names, allowed props, required props and enum values.
"""

import json
import re
from pathlib import Path

import pytest

from api.a2ui import ROOT_ID, SEND_FUNCTION, build_surface, surface_id_for

CATALOG = json.loads((Path(__file__).resolve().parents[1] / "server" / "a2ui" / "catalog.json").read_text())
COMPONENTS = CATALOG["components"]

QUOTE = {
    "success": True,
    "offer_id": "OFF-1",
    "company_name": "Beacon Wealth Advisors",
    "term_months": 24,
    "items": [
        {"product_id": "FIB-1G", "product_name": "Fiber 1 Gbps", "quantity": 1,
         "price_points": {"unit_price": 400.0, "extended_price": 400.0}, "final_price": 380.0},
        {"product_id": "VOICE-STD", "product_name": "Business Voice Standard", "quantity": 2,
         "price_points": {"unit_price": 40.0, "extended_price": 80.0}, "final_price": 70.0},
    ],
    "total_discount": 30.0,
    "monthly_total": 450.0,
    "yearly_total": 5400.0,
    "expires_at": "2026-12-23T00:00:00Z",
}
SERVICEABLE = {
    "serviceable": True,
    "address": {"street": "234 Charles Street", "city": "Baltimore", "state": "MD", "zip_code": "21201"},
    "infrastructure_type": "FTTP",
    "max_speed_mbps": 5000,
    "service_zone": "BAL-1",
    "estimated_install_days": 7,
    "available_product_categories": ["Internet", "Voice", "SD-WAN", "Mobile"],
    "available_products": ["FIB-1G", "FIB-5G"],
}
PRODUCTS = {
    "products": [
        {"product_id": "FIB-1G", "product_name": "Fiber 1 Gbps", "category": "Internet", "technology": "FTTP",
         "speeds": {"download": "1 Gbps", "upload": "1 Gbps"}},
        {"product_id": "FIB-5G", "product_name": "Fiber 5 Gbps", "category": "Internet", "technology": "FTTP",
         "speeds": {"download": "5 Gbps", "upload": "5 Gbps"}},
        {"product_id": "COAX-500M", "product_name": "Cable 500 Mbps", "category": "Internet", "technology": "HFC",
         "speeds": {"download": "500 Mbps", "upload": "50 Mbps"}},
    ],
    "count": 3,
    "category": "Internet",
}
COMPARE = {
    "comparison": {
        "products": ["FIB-1G", "FIB-5G"],
        "comparison_table": {
            "product_name": ["Fiber 1 Gbps", "Fiber 5 Gbps"],
            "technology": ["FTTP", "FTTP"],
            "download_speed": ["1 Gbps", "5 Gbps"],
            "upload_speed": ["1 Gbps", "5 Gbps"],
            "uptime_sla": ["99.9%", "99.95%"],
            "key_features": [["Static IP"], ["Static IP", "Priority support"]],
        },
    },
    "products_compared": 2,
    "not_found": [],
    "fastest_product_id": "FIB-5G",
    "recommendation": "Fiber 5 Gbps suits heavy cloud use.",
}


def _mcp(payload):
    """An MCP CallToolResult as it crosses A2A (structuredContent + text)."""
    return {"content": [{"type": "text", "text": json.dumps(payload)}], "structuredContent": payload, "isError": False}


def _nodes(surface):
    ops = surface["operations"]
    assert ops[0]["version"] == "1.0"
    return ops[0]["createSurface"]["components"]


def _enum_ok(schema, value):
    """True unless the prop schema has string enums and ``value`` is a string outside all of them."""
    enums = [opt.get("enum") for opt in schema.get("anyOf", []) if isinstance(opt, dict) and opt.get("enum")]
    if schema.get("enum"):
        enums.append(schema["enum"])
    return not enums or not isinstance(value, str) or any(value in e for e in enums)


def _assert_valid(surface):
    nodes = _nodes(surface)
    ids = [n["id"] for n in nodes]
    assert len(ids) == len(set(ids)), "component ids are unique"
    assert ROOT_ID in ids
    for node in nodes:
        name = node["component"]
        assert name in COMPONENTS, f"{name} is not in the standard catalog"
        schema = COMPONENTS[name]
        props = schema["properties"]
        for key, value in node.items():
            if key == "id":
                continue
            assert key in props, f"{name}.{key} is not a catalog prop"
            assert _enum_ok(props[key], value), f"{name}.{key}={value!r} is not an allowed value"
        for required in schema.get("required", []):
            assert required in node, f"{name} is missing required prop {required}"
        for child in node.get("children", []):
            assert child in ids, f"{name} child {child} does not exist"


def _buttons(surface):
    return [n for n in _nodes(surface) if n["component"] == "Button"]


def _all_text(surface):
    return json.dumps(_nodes(surface))


@pytest.mark.parametrize("tool,response,kind", [
    ("generate_offer_quote", QUOTE, "quote"),
    ("find_best_bundle_offer", QUOTE, "quote"),
    ("get_quote_details", {"success": True, "quote": QUOTE}, "quote"),
    ("check_service_availability", _mcp(SERVICEABLE), "serviceability"),
    ("check_service_availability", _mcp({"serviceable": False, "address": SERVICEABLE["address"],
                                          "reason": "Outside the coverage area"}), "serviceability"),
    ("list_available_products", _mcp(PRODUCTS), "products"),
    ("search_products_by_criteria", _mcp({**PRODUCTS, "criteria": {"technology": "FTTP"}}), "products"),
    ("compare_products", _mcp(COMPARE), "products"),
])
def test_surfaces_are_valid_against_the_catalog(tool, response, kind):
    surface = build_surface(tool, response)
    assert surface is not None and surface["kind"] == kind
    # Carts, quotes and orders are keyed on their id (one surface per entity); others on the tool.
    assert surface["surface_id"].startswith((f"{tool}-", f"{kind}-"))
    assert surface["operations"][0]["createSurface"]["surfaceId"] == surface["surface_id"]
    _assert_valid(surface)
    _assert_buttons(surface)


SEND_ARGS = CATALOG["functions"][SEND_FUNCTION]["properties"]["args"]


def _assert_buttons(surface, required=True):
    buttons = _buttons(surface)
    if required:
        assert buttons, "this surface offers a next step"
    for button in buttons:
        call = button["onClick"]["functionCall"]
        assert call["@call"] == SEND_FUNCTION
        message = call["args"]["message"]
        if isinstance(message, dict):  # filled in from the surface's data model on click
            assert message["@call"] == "formatString" and "${/" in message["args"]["value"]
            message = message["args"]["value"]
        assert message.strip()
        assert "[" not in message, "a click sends immediately, so no placeholders"
        _assert_send_args(surface, button)
    if required:
        assert any(b.get("variant") == "primary" for b in buttons)


def _assert_send_args(surface, button):
    """Args name the surface and the button (spec: generative-ui) and fit the catalog's function schema."""
    args = button["onClick"]["functionCall"]["args"]
    assert args["surface"] == surface["surface_id"]
    assert args["button"] == button["id"]
    assert set(args) <= set(SEND_ARGS["properties"]), "args the renderer would reject"
    assert set(SEND_ARGS["required"]) <= set(args)


def test_quote_shows_items_and_totals():
    text = _all_text(build_surface("generate_offer_quote", QUOTE))
    for expected in ("Fiber 1 Gbps", "Business Voice Standard", "$450.00", "$5,400.00", "24 months", "OFF-1",
                     "I'll take quote OFF-1 (24 months). Please place my order."):
        assert expected in text


def test_serviceability_shows_technology_and_speed():
    text = _all_text(build_surface("check_service_availability", _mcp(SERVICEABLE)))
    assert "Service is available" in text and "FTTP" in text and "5,000 Mbps" in text
    assert "234 Charles Street, Baltimore, MD 21201" in text


def test_product_surfaces_have_no_prices():
    for tool, data in (("list_available_products", PRODUCTS), ("compare_products", COMPARE)):
        text = _all_text(build_surface(tool, _mcp(data)))
        assert not re.search(r"\$\s?\d", text), f"{tool} surface shows a price"
        assert "price" not in text.lower()


def test_compare_quotes_the_fastest_first():
    buttons = _buttons(build_surface("compare_products", _mcp(COMPARE)))
    assert buttons[0]["onClick"]["functionCall"]["args"]["message"] == "I'd like a quote for Fiber 5 Gbps"


def test_surface_id_is_stable_for_the_same_result():
    assert build_surface("generate_offer_quote", QUOTE)["surface_id"] == build_surface("generate_offer_quote", dict(QUOTE))["surface_id"]
    assert build_surface("generate_offer_quote", QUOTE)["surface_id"] != build_surface(
        "generate_offer_quote", {**QUOTE, "offer_id": "OFF-2"})["surface_id"]


@pytest.mark.parametrize("tool,response", [
    ("generate_offer_quote", {"success": False, "error": "quote_not_saved"}),
    ("generate_offer_quote", {"total_price": 10.0}),
    ("get_quote_details", {"success": False, "error": "Quote OFF-9 not found"}),
    ("check_service_availability", {"content": [{"type": "text", "text": "boom"}], "isError": True}),
    ("check_service_availability", _mcp({"valid": False})),
    ("list_available_products", _mcp({"products": [], "count": 0})),
    ("compare_products", _mcp({"comparison": {"products": ["FIB-1G"], "comparison_table": {"product_name": ["x"]}}})),
    ("get_cart", {"success": True, "cart": {"items": []}}),
    ("generate_offer_quote", "not a dict"),
])
def test_unusable_results_give_no_surface(tool, response):
    assert build_surface(tool, response) is None


# --- guided checkout surfaces (spec: guided-checkout) ------------------------

STATE = {
    "serviceability_context": {"is_serviceable": True, "available_products": ["FIB-1G", "FIB-5G"]},
    "order_context": {"order_id": "ORD-1", "total_amount": 224.1, "status": "pending_payment"},
}
CATALOG_16 = {"products": [
    {"product_id": pid, "product_name": name, "category": cat, "technology": tech,
     "speeds": {"download": "1 Gbps", "upload": "1 Gbps"}}
    for pid, name, cat, tech in [
        ("FIB-1G", "Business Fiber 1 Gbps", "Fiber Internet", "FTTP"),
        ("FIB-5G", "Business Fiber 5 Gbps", "Fiber Internet", "FTTP"),
        ("FIB-10G", "Business Fiber 10 Gbps", "Fiber Internet", "FTTP"),
        ("COAX-200M", "Business Internet 200 Mbps", "Coax Internet", "HFC"),
        ("VOICE-STD", "Business Voice Standard", "Voice", "VoIP"),
        ("MOB-UNL", "Business Mobile Unlimited", "Business Mobile", "5G"),
    ]
], "count": 6}
SLOTS = {"success": True, "service_address": "314 Main Street, Philadelphia, PA 19103", "available_slots": [
    {"date": "2026-11-27", "window": "AM", "start_time": "08:00", "end_time": "12:00"},
    {"date": "2026-11-27", "window": "PM", "start_time": "13:00", "end_time": "17:00"},
    {"date": "2026-11-30", "window": "AM", "start_time": "08:00", "end_time": "12:00"},
]}
CART = {"success": True, "cart_id": "CART-1", "cart": {"items": [
    {"service_type": "Business Fiber 1 Gbps", "price": 224.1, "quantity": 1.0, "subtotal": 224.1}],
    "total_amount": 224.1}}
METHODS = {"success": True, "customer_id": "C1", "count": 1, "payment_methods": [
    {"token": "tok_secret", "payment_type": "credit_card", "card_brand": "visa", "last_four": "1111"}]}


@pytest.mark.parametrize("tool,response,kind,needs_buttons", [
    ("add_to_cart", CART, "cart", True),
    ("get_cart", CART, "cart", True),
    ("create_order", {"success": True, "order_id": "ORD-1", "status": "pending_payment",
                      "service_type": "Business Fiber 1 Gbps", "total_amount": 224.1}, "order", False),
    ("get_order", {"success": True, "order": {"order_id": "ORD-1", "status": "paid"}}, "order", False),
    ("check_availability", SLOTS, "scheduling", True),
    ("schedule_installation", {"success": True, "appointment_id": "APT-1", "scheduled_date": "2026-11-27",
                               "window": "AM", "start_time": "08:00", "end_time": "12:00"}, "scheduling", False),
    ("get_payment_methods", METHODS, "payment", True),
    ("get_payment_methods", {"success": True, "payment_methods": [], "count": 0}, "payment", False),
    ("process_payment", {"success": True, "status": "completed", "amount": 224.1, "order_id": "ORD-1",
                         "transaction_id": "TXN-1", "payment_method_token": "tok_secret"}, "payment", False),
    ("get_product_by_id", _mcp({**CATALOG_16["products"][0], "description": "Fiber.", "features": ["SLA"],
                                "available": True, "found": True}), "products", True),
])
def test_checkout_surfaces_are_valid(tool, response, kind, needs_buttons):
    surface = build_surface(tool, response, STATE)
    assert surface is not None and surface["kind"] == kind
    _assert_valid(surface)
    _assert_buttons(surface, required=needs_buttons)
    assert "tok_" not in _all_text(surface), "tokens never reach the browser"


def test_slots_have_one_exact_button_per_slot():
    buttons = _buttons(build_surface("check_availability", SLOTS, STATE))
    messages = [b["onClick"]["functionCall"]["args"]["message"] for b in buttons]
    assert messages == [
        "Please book my installation for Friday, November 27, 2026, 8 AM–12 PM (morning).",
        "Please book my installation for Friday, November 27, 2026, 1 PM–5 PM (afternoon).",
        "Please book my installation for Monday, November 30, 2026, 8 AM–12 PM (morning).",
    ]
    assert [b["label"] for b in buttons] == ["8 AM–12 PM", "1 PM–5 PM", "8 AM–12 PM"]


def test_payment_surface_has_amount_saved_methods_and_secure_form():
    nodes = _nodes(build_surface("get_payment_methods", METHODS, STATE))
    text = json.dumps(nodes)
    assert "$224.10" in text and "ORD-1" in text
    assert [b["label"] for b in nodes if b["component"] == "Button"] == ["Pay with Visa ending 1111"]
    form = [n for n in nodes if n["component"] == "SecurePaymentForm"]
    assert form and form[0]["amount"] == "$224.10"


def test_product_list_is_filtered_to_the_address():
    text = _all_text(build_surface("list_available_products", _mcp(CATALOG_16), STATE))
    assert "Business Fiber 1 Gbps" in text and "Business Fiber 5 Gbps" in text
    assert "Fiber 10 Gbps" not in text and "Internet 200 Mbps" not in text
    assert "Business Voice Standard" in text and "Business Mobile Unlimited" in text
    assert "at your address" in text
    unfiltered = _all_text(build_surface("list_available_products", _mcp(CATALOG_16)))
    assert "Fiber 10 Gbps" in unfiltered


def test_whole_numbers_have_no_decimal_part():
    svc = build_surface("check_service_availability",
                        _mcp({**SERVICEABLE, "max_speed_mbps": 5000.0, "estimated_install_days": 5.0}))
    text = _all_text(svc)
    assert "5,000 Mbps" in text and "5 days" in text and ".0" not in text
    quote = _all_text(build_surface("generate_offer_quote", {**QUOTE, "term_months": 12.0, "items": [
        {**QUOTE["items"][0], "quantity": 1.0}]}))
    assert "12 months" in quote and '"1"' in quote and "1.0" not in quote


def test_quote_offers_the_other_contract_terms():
    buttons = _buttons(build_surface("generate_offer_quote", {**QUOTE, "term_months": 12.0}))
    by_label = {b["label"]: b["onClick"]["functionCall"]["args"]["message"] for b in buttons}
    assert by_label["24 months"] == "Please re-quote OFF-1 on a 24-month term."
    assert by_label["36 months"] == "Please re-quote OFF-1 on a 36-month term."
    assert "12 months" not in by_label and "Adjust" not in by_label
    assert by_label["Add a service"] == "I'd like to add another service to quote OFF-1 (12 months)."
    assert [b["label"] for b in buttons][0] == "Accept quote"


# --- contact card (spec: guided-checkout) ----------------------------------------

def _contact_button(surface):
    [button] = _buttons(surface)
    return button


@pytest.mark.parametrize("tool,response,then", [
    ("add_new_company", {"action": "add_company", "success": True, "customer_id": "C1", "company_name": "Crane"}, ""),
    ("create_order", {"success": False, "error": "contact_email_required", "message": "..."}, " Please place my order."),
])
def test_contact_card(tool, response, then):
    surface = build_surface(tool, response, {"customer_context": {"customer_id": "C1"}})
    assert surface["kind"] == "contact"
    _assert_valid(surface)
    create = surface["operations"][0]["createSurface"]
    assert create["dataModel"] == {"contact": {"name": "", "email": "", "phone": ""}}
    fields = {n["label"]: n["value"] for n in create["components"] if n["component"] == "TextField"}
    assert fields == {"Your name": {"@path": "/contact/name"}, "Email": {"@path": "/contact/email"},
                      "Phone (optional)": {"@path": "/contact/phone"}}
    button = _contact_button(surface)
    message = button["onClick"]["functionCall"]["args"]["message"]
    assert message["@call"] == "formatString"
    assert message["args"]["value"] == (
        "My contact details: name ${/contact/name}, email ${/contact/email}, phone ${/contact/phone}." + then)
    assert [c["condition"]["@call"] for c in button["checks"]] == ["required", "email"]
    _assert_send_args(surface, button)


def test_no_registration_card_when_contact_is_on_file():
    state = {"customer_context": {"customer_id": "C1", "contact": {"email": "jane@crane.io"}}}
    assert build_surface("add_new_company", {"success": True, "customer_id": "C1"}, state) is None
    assert build_surface("create_order", {"success": False, "error": "order_save_failed"}) is None


# --- location-first-journey: plan picker, delivery line, contact once ----------------

def _picker(surface):
    [picker] = [n for n in _nodes(surface) if n["component"] == "ChoicePicker"]
    return picker


def _message(button):
    message = button["onClick"]["functionCall"]["args"]["message"]
    return message["args"]["value"] if isinstance(message, dict) else message


def test_product_list_is_a_multi_select_plan_picker():
    surface = build_surface("list_available_products", _mcp(PRODUCTS))
    picker = _picker(surface)
    assert picker["variant"] == "multipleSelection" and picker["value"] == {"@path": "/plans"}
    assert [o["value"] for o in picker["options"]] == [
        "Fiber 1 Gbps (FIB-1G)", "Fiber 5 Gbps (FIB-5G)", "Cable 500 Mbps (COAX-500M)"]
    assert picker["options"][2]["description"] == "HFC · 500 Mbps / 50 Mbps"
    assert surface["operations"][0]["createSurface"]["dataModel"] == {"plans": []}
    by_label = {b["label"]: b for b in _buttons(surface)}
    assert list(by_label) == ["Quote selected plans", "Compare selected", "Help me choose"]
    assert _message(by_label["Quote selected plans"]) == "I'd like a quote for these plans: ${/plans}."
    assert _message(by_label["Compare selected"]) == "Please compare these plans: ${/plans}."
    for label in ("Quote selected plans", "Compare selected"):
        [check] = by_label[label]["checks"]
        assert check["condition"] == {"@call": "required", "args": {"value": {"@path": "/plans"}}}
    assert "checks" not in by_label["Help me choose"]
    assert "$" not in json.dumps([o for o in picker["options"]]), "no prices"


def test_plan_picker_adds_to_an_existing_quote():
    surface = build_surface("list_available_products", _mcp(PRODUCTS), {"offer_context": {"offer_id": "OFF-9"}})
    [primary] = [b for b in _buttons(surface) if b.get("variant") == "primary"]
    assert primary["label"] == "Add selected to my quote"
    assert _message(primary) == "Please add these plans to my quote OFF-9: ${/plans}."


def test_merged_product_lists_keep_one_surface_id():
    from api.a2ui import merge_product_lists

    voice = {"products": [{"product_id": "VOICE-BAS", "product_name": "Business Voice Basic", "category": "Voice"}],
             "category": "Voice"}
    sdwan = {"products": [{"product_id": "SDWAN-ENT", "product_name": "SD-WAN Enterprise", "category": "SD-WAN"},
                          {"product_id": "VOICE-BAS", "product_name": "Business Voice Basic", "category": "Voice"}],
             "category": "SD-WAN"}
    merged = merge_product_lists(voice, sdwan)
    assert [p["product_id"] for p in merged["products"]] == ["VOICE-BAS", "SDWAN-ENT"]
    assert merged["category"] is None
    surface = build_surface("list_available_products", merged, surface_id="list_available_products-abc")
    assert surface["surface_id"] == "list_available_products-abc"
    assert "Voice & SD-WAN plans" in _all_text(surface)
    _assert_valid(surface)
    _assert_buttons(surface)


def test_product_detail_adds_to_an_existing_quote():
    detail = {"product_id": "SDWAN-ENT", "product_name": "SD-WAN Enterprise", "category": "SD-WAN"}
    labels = [b["label"] for b in _buttons(build_surface("get_product_by_id", detail, {"offer_context": {"offer_id": "OFF-9"}}))]
    assert labels[0] == "Add SD-WAN Enterprise to my quote"
    assert [b["label"] for b in _buttons(build_surface("get_product_by_id", detail))][0] == "Quote SD-WAN Enterprise"


def test_quote_states_the_delivery_email():
    state = {"customer_context": {"customer_id": "C1", "contact": {"name": "Sam", "email": "sam@bhubhu.com"}}}
    surface = build_surface("generate_offer_quote", QUOTE, state)
    text = _all_text(surface)
    assert "We'll email this quote to sam@bhubhu.com." in text
    by_label = {b["label"]: _message(b) for b in _buttons(surface)}
    assert by_label["Send to someone else"] == "Please send quote OFF-1 to someone else."
    assert "Email it to me" not in by_label
    without = {b["label"] for b in _buttons(build_surface("generate_offer_quote", QUOTE))}
    assert "Email it to me" in without and "Send to someone else" not in without


def test_serviceability_buttons_follow_an_existing_quote():
    labels = [b["label"] for b in _buttons(build_surface("check_service_availability", _mcp(SERVICEABLE),
                                                          {"offer_context": {"offer_id": "OFF-D11CDC2620"}}))]
    assert labels == ["Place my order", "Change my plans"]
    surface = build_surface("check_service_availability", _mcp(SERVICEABLE), {"offer_context": {"offer_id": "OFF-1"}})
    assert _message(_buttons(surface)[0]) == "Please place my order for quote OFF-1."
    assert [b["label"] for b in _buttons(build_surface("check_service_availability", _mcp(SERVICEABLE)))] == [
        "Show plans", "Get a quote"]


def test_contact_card_prefills_and_validates_only_on_save():
    state = {"customer_context": {"customer_id": "C1", "contact": {"name": "Sam", "phone": "488-308-3777"}}}
    surface = build_surface("add_new_company", {"success": True, "customer_id": "C1"}, state)
    create = surface["operations"][0]["createSurface"]
    assert create["dataModel"] == {"contact": {"name": "Sam", "email": "", "phone": "488-308-3777"}}
    assert not any("checks" in n for n in create["components"] if n["component"] == "TextField")
    order = build_surface("create_order", {"success": False, "error": "contact_email_required"},
                          {"customer_context": {"contact": {"name": "Sam", "email": "bad"}}})
    assert order["operations"][0]["createSurface"]["dataModel"]["contact"]["email"] == "bad"


# --- one surface per cart, quote and order; add-on quote card (spec: generative-ui) ---------------------


def test_cart_quote_and_order_surfaces_are_keyed_on_their_id():
    assert surface_id_for("generate_offer_quote", {"offer_id": "OFF-1", "total_price": 1}) == "quote-OFF-1"
    assert surface_id_for("get_quote_details", {"quote": {"offer_id": "OFF-1"}}) == "quote-OFF-1"
    assert surface_id_for("add_to_cart", {"cart": {"cart_id": "CART-1"}, "cart_id": "CART-1"}) == "cart-CART-1"
    assert surface_id_for("create_order", {"order_id": "ORD-1"}) == "order-ORD-1"
    assert surface_id_for("check_availability", {"slots": []}).startswith("check_availability-")


_ADD_ON = {
    "offer_id": "OFF-0CD0BECA1B", "company_name": "bigdaddy Inc", "term_months": 36, "quote_type": "add_on",
    "items": [{"product_id": "FIB-1G", "product_name": "Business Fiber 1 Gbps", "quantity": 1,
               "price_points": {"unit_price": 249.0}, "final_price": 201.69}],
    "discount_breakdown": [
        {"type": "bundle", "label": "Bundle Discount (with your current services)", "rate_display": "10%", "amount": 24.9},
        {"type": "term", "label": "36-Month Commitment Discount", "rate_display": "10%", "amount": 22.41},
    ],
    "total_discount": 47.31, "total_price": 201.69, "monthly_total": 201.69, "yearly_total": 2420.28,
    "existing_services": [{"product_id": "FIB-5G", "product_name": "Business Fiber 5 Gbps"},
                          {"product_id": "SDWAN-ENT", "product_name": "SD-WAN Enterprise"}],
    "existing_monthly_total": 1143.72, "combined_monthly_total": 1345.41, "combined_yearly_total": 16144.92,
    "existing_term_months": 36, "already_has": ["VOICE-UCAAS"],
}


def _label_values(surface):
    """(label, value) of every label_value Row, in order."""
    nodes = {n["id"]: n for n in _nodes(surface)}
    out = []
    for n in nodes.values():
        kids = [nodes.get(k, {}) for k in n.get("children", [])] if n.get("component") == "Row" else []
        if len(kids) == 2 and kids[0].get("component") == "Caption" and kids[1].get("component") == "Text":
            out.append((kids[0]["text"], kids[1]["text"]))
    return out


def test_add_on_quote_separates_the_add_on_from_the_account():
    surface = build_surface("generate_offer_quote", _ADD_ON)
    _assert_valid(surface)
    texts = json.dumps(surface["operations"])
    assert "Your add-on quote for bigdaddy Inc" in texts
    assert "This add-on" in texts and "Your account after this add-on" in texts
    assert _label_values(surface) == [
        ("Contract term", "36 months (same as your current services)"),
        ("Bundle Discount (with your current services) (10%)", "-$24.90"),
        ("36-Month Commitment Discount (10%)", "-$22.41"),
        ("Add-on monthly total", "$201.69"),
        ("Add-on yearly total", "$2,420.28"),
        ("Current services", "$1,143.72"),
        ("New monthly total", "$1,345.41"),
        ("New yearly total", "$16,144.92"),
    ]
    assert "Business Fiber 5 Gbps, SD-WAN Enterprise" in texts
    assert "Already on your account: VOICE-UCAAS." in texts
    table = next(n for n in _nodes(surface) if n.get("component") == "Table")
    assert [r[0] for r in table["rows"]] == ["Business Fiber 1 Gbps"]  # only the new product is listed


def test_add_on_on_another_term_has_no_same_term_note():
    surface = build_surface("generate_offer_quote", {**_ADD_ON, "term_months": 12})
    assert ("Contract term", "12 months") in _label_values(surface)


def test_quote_itemizes_discounts_or_falls_back_to_one_line():
    itemized = build_surface("generate_offer_quote", {**QUOTE, "discount_breakdown": [
        {"type": "term", "label": "24-Month Commitment Discount", "rate_display": "5%", "amount": 30.0}]})
    assert ("24-Month Commitment Discount (5%)", "-$30.00") in _label_values(itemized)
    assert not any(label == "Discount" for label, _ in _label_values(itemized))
    plain = _label_values(build_surface("generate_offer_quote", QUOTE))
    assert ("Discount", "-$30.00") in plain and ("Yearly total", "$5,400.00") in plain


def test_ordered_quote_takes_no_more_plans():
    from api.a2ui import _offer_id

    assert _offer_id({"offer_context": {"offer_id": "OFF-1"}}) == "OFF-1"
    assert _offer_id({"offer_context": {"offer_id": "OFF-1", "status": "ordered"}}) is None


# --- removing an existing service (spec: generative-ui, removal terms and request cards)

REMOVAL_TERMS = {
    "success": True, "customer_id": "C1",
    "service": {"product_id": "SDWAN-PRO", "product_name": "SD-WAN Pro", "monthly_price": 150.0,
                "order_id": "ORD-2", "order_status": "fulfilled"},
    "service_active": True, "monthly_price": 150.0, "term_months": 36, "contract_start": "2026-06-02",
    "contract_end": "2029-06-02", "months_remaining": 30, "early_termination_fee": 2250.0,
    "fee_policy": "Ending an active contract early incurs a fee.", "order_services": ["SD-WAN Pro"],
    "request_types": ["disconnect", "retention_callback"],
}
REMOVAL_REQUEST = {**REMOVAL_TERMS, "request_id": "SCR-20261202-ABCD1234", "request_type": "disconnect",
                   "status": "open", "contact_email": "ops@example.com", "email_notification_id": "NTF-1"}


def test_removal_terms_card_states_the_fee_and_offers_both_choices():
    surface = build_surface("get_service_removal_terms", REMOVAL_TERMS)
    _assert_valid(surface)
    assert surface["kind"] == "service_change"
    text = _all_text(surface)
    for expected in ("Remove SD-WAN Pro?", "$150.00", "36 months", "June 2, 2029", "Months remaining", "30",
                     "$2,250.00 (estimate)"):
        assert expected in text, expected
    messages = [b["onClick"]["functionCall"]["args"]["message"] for b in _buttons(surface)]
    assert [b["label"] for b in _buttons(surface)] == ["Submit disconnect request", "Have retention call me first"]
    assert messages == ["Please submit a disconnect request for my SD-WAN Pro.",
                        "Please have the retention team call me about my SD-WAN Pro first."]
    assert all(b["onClick"]["functionCall"]["@call"] == SEND_FUNCTION for b in _buttons(surface))


def test_removal_terms_card_with_an_open_request_has_no_buttons():
    surface = build_surface("get_service_removal_terms",
                            {**REMOVAL_TERMS, "open_request": {"request_id": "SCR-OLD", "status": "open"}})
    _assert_valid(surface)
    assert not _buttons(surface) and "SCR-OLD" in _all_text(surface)


def test_removal_terms_before_activation_show_no_fee():
    surface = build_surface("get_service_removal_terms",
                            {**REMOVAL_TERMS, "service_active": False, "early_termination_fee": 0.0})
    assert "None (not active yet)" in _all_text(surface)


def test_removal_request_card_is_keyed_on_the_ticket():
    surface = build_surface("request_service_removal", REMOVAL_REQUEST)
    _assert_valid(surface)
    assert surface["kind"] == "service_change"
    assert surface["surface_id"] == "service-request-SCR-20261202-ABCD1234"
    text = _all_text(surface)
    assert "Request SCR-20261202-ABCD1234" in text and "ops@example.com" in text and "Disconnect" in text
    assert not _buttons(surface)


def test_removal_errors_get_no_card():
    for tool in ("get_service_removal_terms", "request_service_removal"):
        assert build_surface(tool, {"success": False, "error": "ambiguous_service", "candidates": []}) is None
