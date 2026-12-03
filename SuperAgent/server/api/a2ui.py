"""A2UI 1.0 surfaces built from remote tool results (specs: generative-ui, guided-checkout).

The chat UI renders these with CopilotKit's standard catalog plus the app's
``SecurePaymentForm`` (``SuperAgent/client/src/a2ui/salesUI.js``; exported
catalog: ``SuperAgent/server/a2ui/catalog.json``). Everything shown comes from
the tool result or the session's journey state: no model is called here. Every
Button calls the client function ``sendChatMessage`` with a customer-voice
message, so a click becomes the customer's next chat turn.

``build_surface(tool, response, state)`` returns
``{"surface_id", "kind", "operations"}`` or ``None``. ``kind`` (quote,
serviceability, products, cart, order, scheduling, payment, contact, service_change) lets
the UI skip the legacy card of the same kind.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any, Callable, Optional

from sales_common.mcp_client import mcp_result_payload

A2UI_VERSION = "1.0"
ROOT_ID = "root"
SEND_FUNCTION = "sendChatMessage"
PAYMENT_FORM = "SecurePaymentForm"

QUOTE_TOOLS = frozenset({"generate_offer_quote", "find_best_bundle_offer", "get_quote_details"})
SERVICEABILITY_TOOLS = frozenset({"check_service_availability"})
PRODUCT_LIST_TOOLS = frozenset({"list_available_products", "search_products_by_criteria"})
#: Set (in a copy of the state) by the SSE mapper when the turn's plan picker follows the
#: coverage card: the card then drops its buttons (spec: generative-ui, coverage card follows the journey).
PLANS_BELOW_KEY = "_a2ui_plans_below"
COMPARE_TOOLS = frozenset({"compare_products"})
PRODUCT_DETAIL_TOOLS = frozenset({"get_product_by_id"})
CART_TOOLS = frozenset({"add_to_cart", "remove_from_cart", "get_cart"})
ORDER_TOOLS = frozenset({"create_order", "get_order"})
SLOT_TOOLS = frozenset({"check_availability"})
SCHEDULED_TOOLS = frozenset({"schedule_installation"})
PAYMENT_METHOD_TOOLS = frozenset({"get_payment_methods"})
PAYMENT_TOOLS = frozenset({"process_payment"})
#: Removing an existing service (spec: generative-ui, removal terms and request cards).
REMOVAL_TERMS_TOOLS = frozenset({"get_service_removal_terms"})
REMOVAL_REQUEST_TOOLS = frozenset({"request_service_removal"})
#: Most plans in one plan picker (the whole catalog has 16).
MAX_PRODUCTS = 16
MAX_SLOTS = 10
#: Contract terms the offer service prices (pricing_tools: 12, 24 or 36 months).
CONTRACT_TERMS = (12, 24, 36)
WINDOW_NAMES = {"AM": "morning", "PM": "afternoon", "all_day": "all day"}

Node = dict[str, Any]
State = dict[str, Any]


class _Surface:
    """Collects flat A2UI component nodes with generated ids."""

    def __init__(self) -> None:
        self.nodes: list[Node] = []
        self.data_model: dict[str, Any] = {}
        self._count = 0

    def add(self, component: str, node_id: Optional[str] = None, **props: Any) -> str:
        if node_id is None:
            self._count += 1
            node_id = f"{component.lower()}-{self._count}"
        self.nodes.append({"id": node_id, "component": component, **{k: v for k, v in props.items() if v is not None}})
        return node_id

    def text(self, text: str, **props: Any) -> str:
        return self.add("Text", text=text, **props)

    def caption(self, text: str) -> str:
        return self.add("Caption", text=text)

    def title(self, text: str) -> str:
        return self.add("Title", text=text, size="lg")

    def title_badge(self, text: str, badge: str, color: str) -> str:
        return self.add("Row", gap=2, align="center", children=[
            self.title(text), self.add("Badge", label=badge, color=color),
        ])

    def label_value(self, label: str, value: str) -> str:
        return self.add(
            "Row", justify="spaceBetween",
            children=[self.caption(label), self.text(value, fontWeight="medium")],
        )

    def button(self, label: str, message: Any, primary: bool = False, checks: Optional[list] = None) -> str:
        """A Button that sends ``message`` (text, or a ``formatString`` call over the data model)."""
        return self.add(
            "Button",
            label=label,
            variant="primary" if primary else None,
            checks=checks,
            onClick={"functionCall": {"@call": SEND_FUNCTION, "args": {"message": message}}},
        )

    def buttons(self, specs: list[tuple[str, str]], primary_first: bool = True) -> str:
        ids = [self.button(label, message, primary=(primary_first and i == 0)) for i, (label, message) in enumerate(specs)]
        return self.add("Row", gap=2, wrap="wrap", children=ids)

    def card(self, children: list[str]) -> "_Surface":
        self.add("Card", node_id=ROOT_ID, children=children)
        return self


# --- formatting -------------------------------------------------------------


def _num(value: Any) -> str:
    """Numbers as text; whole floats (A2A carries ints as 5000.0) without the decimal part."""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        return f"{value:,.2f}".rstrip("0").rstrip(".")
    return str(value)


def _money(value: Any) -> str:
    try:
        return f"${float(value):,.2f}"
    except (TypeError, ValueError):
        return "-"


def _date(value: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _long_date(day: date) -> str:
    return f"{day.strftime('%A, %B')} {day.day}, {day.year}"


def _short_date(day: date) -> str:
    return f"{day.strftime('%a, %b')} {day.day}"


def _clock(hhmm: Any) -> str:
    """'08:00' -> '8 AM', '13:30' -> '1:30 PM'."""
    try:
        hour, minute = (int(p) for p in str(hhmm).split(":")[:2])
    except ValueError:
        return str(hhmm)
    suffix = "AM" if hour < 12 else "PM"
    hour12 = hour % 12 or 12
    return f"{hour12} {suffix}" if minute == 0 else f"{hour12}:{minute:02d} {suffix}"


def _window_text(slot: dict) -> str:
    start, end = slot.get("start_time"), slot.get("end_time")
    if start and end:
        return f"{_clock(start)}–{_clock(end)}"
    return WINDOW_NAMES.get(str(slot.get("window")), str(slot.get("window") or ""))


def tool_payload(response: Any) -> Optional[dict]:
    """The tool's JSON object: a plain dict (FunctionTool) or an MCP CallToolResult."""
    if not isinstance(response, dict):
        return None
    if "structuredContent" in response or "structured_content" in response or (
        "content" in response and isinstance(response.get("content"), list)
    ):
        return mcp_result_payload(response)
    return response


def _stamp_actions(surface_id: str, surface: _Surface) -> None:
    """Every Button's ``sendChatMessage`` args name its surface and its component id,
    so the UI can show which choice was made (spec: generative-ui, acted surfaces)."""
    for node in surface.nodes:
        call = (node.get("onClick") or {}).get("functionCall") if node.get("component") == "Button" else None
        if isinstance(call, dict) and call.get("@call") == SEND_FUNCTION and isinstance(call.get("args"), dict):
            call["args"] = {**call["args"], "surface": surface_id, "button": node["id"]}


def _operations(surface_id: str, surface: _Surface) -> list[dict]:
    _stamp_actions(surface_id, surface)
    create: dict[str, Any] = {"surfaceId": surface_id, "components": surface.nodes}
    if surface.data_model:
        create["dataModel"] = surface.data_model
    return [{"version": A2UI_VERSION, "createSurface": create}]


def _ctx(state: State, key: str) -> dict:
    value = (state or {}).get(key)
    return value if isinstance(value, dict) else {}


def _offer_id(state: State) -> Optional[str]:
    """The session's open quote id, if any (an ordered quote takes no more plans)."""
    offer = _ctx(state, "offer_context")
    if offer.get("status") == "ordered":
        return None
    offer_id = offer.get("offer_id")
    return str(offer_id) if offer_id else None


def _contact(state: State) -> dict:
    contact = _ctx(state, "customer_context").get("contact")
    return contact if isinstance(contact, dict) else {}


def _formatted(template: str) -> dict:
    """A ``formatString`` call: ``${/path}`` values are filled in by the renderer on click."""
    return {"@call": "formatString", "args": {"value": template}}


# --- quote -----------------------------------------------------------------


def _discount_lines(s: _Surface, quote: dict) -> list[str]:
    """One line per discount of the breakdown, else one "Discount" line (spec: quote card itemizes discounts)."""
    lines = []
    for entry in quote.get("discount_breakdown") or []:
        if isinstance(entry, dict) and entry.get("amount"):
            label = str(entry.get("label") or "Discount")
            if entry.get("rate_display"):
                label += f" ({entry['rate_display']})"
            lines.append(s.label_value(label, f"-{_money(entry['amount'])}"))
    if not lines and quote.get("total_discount"):
        lines.append(s.label_value("Discount", f"-{_money(quote['total_discount'])}"))
    return lines


def _quote(data: dict, state: State) -> Optional[_Surface]:
    quote = data.get("quote") if isinstance(data.get("quote"), dict) else data
    if not quote.get("offer_id"):
        return None
    s = _Surface()
    offer_id = quote["offer_id"]
    items = [i for i in quote.get("items") or [] if isinstance(i, dict)]
    rows = [
        [
            str(i.get("product_name") or i.get("product_id") or "-"),
            _num(i.get("quantity", 1)),
            _money((i.get("price_points") or {}).get("unit_price", i.get("unit_price"))),
            _money(i.get("final_price")),
        ]
        for i in items
    ]
    monthly = quote.get("monthly_total", quote.get("total_price"))
    term = _num(quote["term_months"]) if quote.get("term_months") else None
    add_on = quote.get("quote_type") == "add_on"
    title = "Your add-on quote" if add_on else "Your quote"
    children = [
        s.title(f"{title} for {quote['company_name']}" if quote.get("company_name") else title),
        s.caption(f"Quote {offer_id}" + (f" · valid until {str(quote['expires_at'])[:10]}" if quote.get("expires_at") else "")),
    ]
    if rows:
        children.append(s.add("Table", columns=["Service", "Qty", "Unit price", "Price"], rows=rows))
    children.append(s.add("Divider"))
    if add_on:
        # Existing customer: the add-on, then the account after it (spec: generative-ui
        # "Add-on quote card separates the add-on from the account").
        children.append(s.add("Title", text="This add-on", size="sm"))
    if term:
        same = add_on and str(quote.get("existing_term_months") or "") == term
        children.append(s.label_value("Contract term", f"{term} months" + (" (same as your current services)" if same else "")))
    children.extend(_discount_lines(s, quote))
    if add_on:
        children.append(s.label_value("Add-on monthly total", _money(monthly)))
        if quote.get("yearly_total"):
            children.append(s.label_value("Add-on yearly total", _money(quote["yearly_total"])))
        children.append(s.add("Divider"))
        children.append(s.add("Title", text="Your account after this add-on", size="sm"))
        children.append(s.label_value("Current services", _money(quote.get("existing_monthly_total"))))
        names = [str(x.get("product_name") or x.get("product_id")) for x in quote.get("existing_services") or []
                 if isinstance(x, dict) and (x.get("product_name") or x.get("product_id"))]
        if names:
            children.append(s.caption(", ".join(names)))
        children.append(s.label_value("New monthly total", _money(quote.get("combined_monthly_total"))))
        if quote.get("combined_yearly_total"):
            children.append(s.label_value("New yearly total", _money(quote["combined_yearly_total"])))
        owned = [str(x) for x in quote.get("already_has") or []]
        if owned:
            children.append(s.caption(f"Already on your account: {', '.join(owned)}."))
    else:
        children.append(s.label_value("Monthly total", _money(monthly)))
        if quote.get("yearly_total"):
            children.append(s.label_value("Yearly total", _money(quote["yearly_total"])))
    email = str(_contact(state).get("email") or "").strip()
    if email:
        # The quote is emailed to the contact on file (spec: quote delivery is stated).
        children.append(s.caption(f"We'll email this quote to {email}."))
    which = f"quote {offer_id}" + (f" ({term} months)" if term else "")
    send = (("Send to someone else", f"Please send quote {offer_id} to someone else.") if email
            else ("Email it to me", f"Please email me {which}."))
    children.append(s.buttons([("Accept quote", f"I'll take {which}. Please place my order.")]
                              + [(f"{t} months", f"Please re-quote {offer_id} on a {t}-month term.")
                                 for t in CONTRACT_TERMS if str(t) != term]
                              + [("Add a service", f"I'd like to add another service to {which}."), send]))
    return s.card(children)


# --- serviceability ---------------------------------------------------------


def _address_line(address: Any) -> str:
    if not isinstance(address, dict):
        return ""
    street, city, state, zip_code = (address.get(k) or "" for k in ("street", "city", "state", "zip_code"))
    return ", ".join(p for p in (street, city, f"{state} {zip_code}".strip()) if p)


def _serviceability(data: dict, state: State) -> Optional[_Surface]:
    if "serviceable" not in data:
        return None
    s = _Surface()
    address = _address_line(data.get("address"))
    if data.get("serviceable"):
        children = [s.title_badge("Service is available", "Serviceable", "success")]
        if address:
            children.append(s.caption(address))
        if data.get("infrastructure_type"):
            children.append(s.label_value("Network", str(data["infrastructure_type"])))
        if data.get("max_speed_mbps"):
            children.append(s.label_value("Max speed", f"{_num(data['max_speed_mbps'])} Mbps"))
        if data.get("estimated_install_days") is not None:
            children.append(s.label_value("Installation lead time", f"{_num(data['estimated_install_days'])} days"))
        categories = [str(c) for c in data.get("available_product_categories") or []]
        if categories:
            children.append(s.label_value("Services", ", ".join(categories)))
        offer_id = _offer_id(state)
        if state.get(PLANS_BELOW_KEY) and not offer_id:
            # The plan picker below carries the actions; buttons here would repeat it.
            children.append(s.caption("Plans available at this address are below."))
        elif offer_id:
            # Already quoted: the next step is the order, not another plan list (spec: coverage card follows the journey).
            children.append(s.buttons([
                ("Place my order", f"Please place my order for quote {offer_id}."),
                ("Change my plans", "Show me the plans available at my address"),
            ]))
        else:
            children.append(s.buttons([
                ("Show plans", "Show me the plans available at my address"),
                ("Get a quote", "I'd like a quote for internet service at this address"),
            ]))
    else:
        children = [s.title_badge("Service is not available yet", "Not serviceable", "warning")]
        if address:
            children.append(s.caption(address))
        if data.get("reason"):
            children.append(s.text(str(data["reason"]), color="secondary"))
        children.append(s.buttons([
            ("Other options", "What other options do I have?"),
            ("Try another address", "I'd like to check a different address"),
        ]))
    return s.card(children)


# --- products ---------------------------------------------------------------


def _speeds(product: dict) -> tuple[str, str]:
    speeds = product.get("speeds") if isinstance(product.get("speeds"), dict) else {}
    return str(speeds.get("download") or "-"), str(speeds.get("upload") or "-")


def _is_internet(product: dict) -> bool:
    """Internet plans (category "Fiber Internet", "Coax Internet") depend on the address's network."""
    return "internet" in str(product.get("category") or "").lower()


def _available_ids(state: State) -> set[str]:
    svc = _ctx(state, "serviceability_context")
    if not svc.get("is_serviceable"):
        return set()
    return {str(p) for p in svc.get("available_products") or []}


def _products(data: dict, state: State) -> Optional[_Surface]:
    products = [p for p in data.get("products") or [] if isinstance(p, dict) and p.get("product_name")]
    available = _available_ids(state)
    at_address = False
    if available:
        # Internet plans are sold only where the network supports them; other
        # categories (Voice, SD-WAN, Mobile) ride any access.
        filtered = [p for p in products if p.get("product_id") in available or not _is_internet(p)]
        if filtered:
            at_address = len(filtered) < len(products)
            products = filtered
    if not products:
        return None
    shown = products[:MAX_PRODUCTS]
    s = _Surface()
    categories = list(dict.fromkeys(str(p.get("category")) for p in shown if p.get("category")))
    if data.get("category"):
        title = f"{data['category']} plans"
    elif 1 < len(categories) <= 3:
        title = " & ".join(categories) + " plans"
    else:
        title = "Available plans"
    more = len(products) - len(shown)
    caption = (f"{len(products)} plans" + (" at your address" if at_address else "")
               + (f" · showing {len(shown)}" if more > 0 else "") + " · choose one or more")
    # A multi-select plan picker (spec: generative-ui, plan picker): the customer
    # ticks any number of plans and quotes them together.
    s.data_model = {"plans": []}
    options = [
        {"value": f"{p['product_name']} ({p['product_id']})" if p.get("product_id") else str(p["product_name"]),
         "label": str(p["product_name"]),
         "description": " · ".join(x for x in (
             str(p.get("category") or "") if len(categories) > 1 else "",
             str(p.get("technology") or ""),
             "{} / {}".format(*_speeds(p)) if _speeds(p) != ("-", "-") else "",
         ) if x)}
        for p in shown
    ]
    picker = s.add("ChoicePicker", label="Plans", options=options, value={"@path": "/plans"},
                   variant="multipleSelection", displayStyle="checkbox")
    chosen = [{"condition": {"@call": "required", "args": {"value": {"@path": "/plans"}}},
               "message": "Choose at least one plan"}]
    offer_id = _offer_id(state)
    quote = (("Add selected to my quote", _formatted(f"Please add these plans to my quote {offer_id}: ${{/plans}}."))
             if offer_id else ("Quote selected plans", _formatted("I'd like a quote for these plans: ${/plans}.")))
    buttons = s.add("Row", gap=2, wrap="wrap", children=[
        s.button(quote[0], quote[1], primary=True, checks=chosen),
        s.button("Compare selected", _formatted("Please compare these plans: ${/plans}."), checks=chosen),
        s.button("Help me choose", "Which of these plans would you recommend for my business?"),
    ])
    return s.card([s.title(title), s.caption(caption), picker, buttons])


def merge_product_lists(previous: Optional[dict], data: dict) -> dict:
    """One plan list from the product lists of a turn (spec: generative-ui, plan picker).

    Products are de-duplicated by id in arrival order; ``category`` is kept only
    when every list had the same one.
    """
    if not previous:
        return data
    seen = {p.get("product_id") or p.get("product_name") for p in previous.get("products") or [] if isinstance(p, dict)}
    products = list(previous.get("products") or [])
    for p in data.get("products") or []:
        key = p.get("product_id") or p.get("product_name") if isinstance(p, dict) else None
        if key and key not in seen:
            seen.add(key)
            products.append(p)
    category = previous.get("category") if previous.get("category") == data.get("category") else None
    return {"products": products, "category": category}


def _compare(data: dict, state: State) -> Optional[_Surface]:
    comparison = data.get("comparison") if isinstance(data.get("comparison"), dict) else {}
    table = comparison.get("comparison_table") if isinstance(comparison.get("comparison_table"), dict) else {}
    names = [str(n) for n in table.get("product_name") or []]
    if len(names) < 2:
        return None
    s = _Surface()

    def row(label: str, key: str) -> list[str]:
        values = list(table.get(key) or [])
        cells = []
        for i in range(len(names)):
            v = values[i] if i < len(values) else "-"
            cells.append(", ".join(map(str, v)) if isinstance(v, list) else str(v))
        return [label, *cells]

    rows = [
        row("Technology", "technology"),
        row("Download", "download_speed"),
        row("Upload", "upload_speed"),
        row("Uptime SLA", "uptime_sla"),
        row("Key features", "key_features"),
    ]
    children = [s.title("Plan comparison"), s.add("Table", columns=["", *names], rows=rows)]
    if data.get("recommendation"):
        children.append(s.text(str(data["recommendation"]), color="secondary"))
    ids = list(comparison.get("products") or [])
    fastest = data.get("fastest_product_id")
    pick = names[ids.index(fastest)] if fastest in ids and ids.index(fastest) < len(names) else names[0]
    children.append(s.buttons([(f"Quote {n}", f"I'd like a quote for {n}") for n in [pick] + [n for n in names if n != pick][:1]]))
    return s.card(children)


def _product_detail(data: dict, state: State) -> Optional[_Surface]:
    if not data.get("product_name"):
        return None
    s = _Surface()
    name = str(data["product_name"])
    download, upload = _speeds(data)
    children = [s.title(name), s.caption(" · ".join(str(x) for x in (data.get("category"), data.get("technology")) if x))]
    if data.get("description"):
        children.append(s.text(str(data["description"])))
    if download != "-":
        children.append(s.label_value("Download / upload", f"{download} / {upload}"))
    features = [str(f) for f in data.get("features") or []][:8]
    if features:
        children.append(s.add("Table", columns=["Included"], rows=[[f] for f in features]))
    offer_id = _offer_id(state)
    quote = ((f"Add {name} to my quote", f"Please add {name} to my quote {offer_id}.") if offer_id
             else (f"Quote {name}", f"I'd like a quote for {name}"))
    children.append(s.buttons([quote, ("Compare plans", f"Compare {name} with similar plans")]))
    return s.card(children)


# --- cart and order -----------------------------------------------------------


def _cart(data: dict, state: State) -> Optional[_Surface]:
    cart = data.get("cart") if isinstance(data.get("cart"), dict) else data
    items = [i for i in cart.get("items") or [] if isinstance(i, dict)]
    if not items:
        return None
    s = _Surface()
    rows = [
        [str(i.get("service_type") or i.get("product_name") or "-"), _num(i.get("quantity", 1)),
         _money(i.get("subtotal", i.get("price")))]
        for i in items
    ]
    children = [
        s.title("Your cart"),
        s.add("Table", columns=["Service", "Qty", "Monthly"], rows=rows),
        s.label_value("Monthly total", _money(cart.get("total_amount"))),
        s.buttons([
            ("Place my order", "That's everything. Please place my order."),
            ("Add another service", "I'd like to add another service to my order"),
        ]),
    ]
    return s.card(children)


def _order(data: dict, state: State) -> Optional[_Surface]:
    order = data.get("order") if isinstance(data.get("order"), dict) else data
    if not order.get("order_id"):
        return None
    s = _Surface()
    status = str(order.get("status") or "").replace("_", " ")
    children = [
        s.title_badge("Order created" if order.get("status") == "pending_payment" else "Your order",
                      status.capitalize() or "Order", "info"),
        s.caption(f"Order {order['order_id']}"),
    ]
    if order.get("service_type"):
        children.append(s.label_value("Service", str(order["service_type"])))
    if order.get("service_address"):
        children.append(s.label_value("Address", str(order["service_address"])))
    if order.get("total_amount") is not None:
        children.append(s.label_value("Monthly total", _money(order["total_amount"])))
    if order.get("status") == "pending_payment":
        children.append(s.text("Next: choose an installation time, then pay to confirm your order.", color="secondary"))
    return s.card(children)


# --- removing an existing service --------------------------------------------


def _fee_text(data: dict) -> str:
    if data.get("service_active") is False:
        return "None (not active yet)"
    if data.get("early_termination_fee") is None:
        return "Confirmed by our retention team"
    return _money(data["early_termination_fee"]) + " (estimate)"


def _term_rows(s: _Surface, data: dict) -> list[str]:
    rows = []
    if data.get("monthly_price") is not None:
        rows.append(s.label_value("Monthly price", _money(data["monthly_price"])))
    if data.get("term_months"):
        rows.append(s.label_value("Contract term", f"{_num(data['term_months'])} months"))
    end = _date(data.get("contract_end"))
    if end:
        rows.append(s.label_value("Contract ends", _long_date(end)))
    if data.get("months_remaining") is not None:
        rows.append(s.label_value("Months remaining", _num(data["months_remaining"])))
    rows.append(s.label_value("Early termination fee", _fee_text(data)))
    return rows


def _service_name(data: dict) -> str:
    service = data.get("service") if isinstance(data.get("service"), dict) else {}
    return str(service.get("product_name") or service.get("product_id") or "")


def _removal_terms(data: dict, state: State) -> Optional[_Surface]:
    name = _service_name(data)
    if not name:
        return None
    s = _Surface()
    children = [s.title(f"Remove {name}?"), *_term_rows(s, data)]
    if data.get("fee_policy"):
        children.append(s.caption(str(data["fee_policy"])))
    open_request = data.get("open_request") if isinstance(data.get("open_request"), dict) else None
    if open_request and open_request.get("request_id"):
        children.append(s.text(
            f"Request {open_request['request_id']} for this service is already open; our retention team will "
            "contact you.", color="secondary"))
        return s.card(children)
    children.append(s.buttons([
        ("Submit disconnect request", f"Please submit a disconnect request for my {name}."),
        ("Have retention call me first", f"Please have the retention team call me about my {name} first."),
    ]))
    return s.card(children)


def _removal_request(data: dict, state: State) -> Optional[_Surface]:
    request_id = data.get("request_id")
    name = _service_name(data)
    if not request_id or not name:
        return None
    s = _Surface()
    callback = data.get("request_type") == "retention_callback"
    status = str(data.get("status") or "open").replace("_", " ").capitalize()
    children = [
        s.title_badge("Request received", status, "info"),
        s.caption(f"Request {request_id}"),
        s.label_value("Request", "Call from our retention team" if callback else "Disconnect"),
        s.label_value("Service", name),
        s.label_value("Early termination fee", _fee_text(data)),
    ]
    if data.get("contact_email"):
        children.append(s.label_value("Confirmation sent to", str(data["contact_email"])))
    children.append(s.text(
        "Our retention team will contact you. Your service stays active until the disconnect is completed.",
        color="secondary"))
    return s.card(children)


# --- installation -----------------------------------------------------------


def _slot_message(day: date, slot: dict) -> str:
    window = WINDOW_NAMES.get(str(slot.get("window")))
    return (f"Please book my installation for {_long_date(day)}, {_window_text(slot)}"
            + (f" ({window})." if window else "."))


def _slots(data: dict, state: State) -> Optional[_Surface]:
    slots = [x for x in data.get("available_slots") or [] if isinstance(x, dict) and _date(x.get("date"))][:MAX_SLOTS]
    if not slots:
        return None
    s = _Surface()
    by_day: dict[date, list[dict]] = {}
    for slot in slots:
        by_day.setdefault(_date(slot["date"]), []).append(slot)
    rows = []
    first = True
    for day, day_slots in by_day.items():
        buttons = []
        for slot in day_slots:
            buttons.append(s.button(_window_text(slot), _slot_message(day, slot), primary=first))  # soonest first
            first = False
        rows.append(s.add("Row", justify="spaceBetween", align="center", wrap="wrap", gap=2, children=[
            s.text(_short_date(day), fontWeight="medium"),
            s.add("Row", gap=2, children=buttons),
        ]))
    children = [s.title("Choose an installation time")]
    if data.get("service_address"):
        children.append(s.caption(str(data["service_address"])))
    children.extend(rows)
    return s.card(children)


def _scheduled(data: dict, state: State) -> Optional[_Surface]:
    day = _date(data.get("scheduled_date") or data.get("appointment_date"))
    if not day or not data.get("appointment_id"):
        return None
    s = _Surface()
    children = [
        s.title_badge("Installation scheduled", "Confirmed", "success"),
        s.caption(f"Appointment {data['appointment_id']}"),
        s.label_value("Date", _long_date(day)),
        s.label_value("Time", _window_text(data)),
    ]
    if data.get("service_address"):
        children.append(s.label_value("Address", str(data["service_address"])))
    return s.card(children)


# --- payment ------------------------------------------------------------------


def _method_label(method: dict) -> str:
    if method.get("payment_type") == "ach":
        kind = f"{method.get('account_type') or 'bank'} account".capitalize()
    else:
        kind = str(method.get("card_brand") or "card").capitalize()
        kind = {"Amex": "American Express", "Mastercard": "Mastercard", "Visa": "Visa"}.get(kind, kind)
    return f"{kind} ending {method.get('last_four') or '••••'}"


def _payment_methods(data: dict, state: State) -> Optional[_Surface]:
    if "payment_methods" not in data:
        return None
    order = _ctx(state, "order_context")
    amount = order.get("total_amount", order.get("price"))
    s = _Surface()
    children = [s.title("Pay for your order")]
    if order.get("order_id"):
        children.append(s.caption(f"Order {order['order_id']}"))
    if amount is not None:
        children.append(s.label_value("Amount due", _money(amount)))
    methods = [m for m in data.get("payment_methods") or [] if isinstance(m, dict)][:4]
    if methods:
        children.append(s.text("Pay with a saved method", fontWeight="medium"))
        children.append(s.buttons([
            (f"Pay with {_method_label(m)}", f"Pay for my order with my {_method_label(m)}.") for m in methods
        ]))
        children.append(s.add("Divider"))
    children.append(s.add(PAYMENT_FORM, amount=_money(amount) if amount is not None else None,
                          title="Add a new payment method" if methods else "Add a payment method"))
    return s.card(children)


def _receipt(data: dict, state: State) -> Optional[_Surface]:
    if str(data.get("status") or "").lower() not in ("completed", "approved", "captured"):
        return None
    s = _Surface()
    children = [
        s.title_badge("Payment received", "Paid", "success"),
        s.label_value("Amount", _money(data.get("amount"))),
    ]
    if data.get("order_id"):
        children.append(s.label_value("Order", str(data["order_id"])))
    if data.get("transaction_id"):
        children.append(s.label_value("Transaction", str(data["transaction_id"])))
    if data.get("email_confirmation_queued"):
        children.append(s.caption("A receipt is on its way to your email."))
    return s.card(children)


# --- contact -------------------------------------------------------------------


def _has_contact_email(state: State) -> bool:
    contact = _ctx(state, "customer_context").get("contact")
    return isinstance(contact, dict) and bool(contact.get("email"))


def _contact_card(title: str, note: str, then: str, state: State) -> _Surface:
    """Name / email / phone fields; the Save button sends them as a chat message (spec: guided-checkout)."""
    s = _Surface()
    contact = _contact(state)
    # Pre-filled with what is on file, so nothing the customer already gave is asked again.
    s.data_model = {"contact": {k: str(contact.get(k) or "") for k in ("name", "email", "phone")}}
    email_ok = {"@call": "email", "args": {"value": {"@path": "/contact/email"}}}
    name_ok = {"@call": "required", "args": {"value": {"@path": "/contact/name"}}}
    save = s.add(
        "Button", label="Save contact details", variant="primary",
        checks=[{"condition": name_ok, "message": "Enter your name"},
                {"condition": email_ok, "message": "Enter a valid email address"}],
        onClick={"functionCall": {"@call": SEND_FUNCTION, "args": {"message": {"@call": "formatString", "args": {
            "value": "My contact details: name ${/contact/name}, email ${/contact/email}, phone ${/contact/phone}." + then}}}}},
    )
    children = [
        s.title(title),
        s.caption(note),
        s.add("TextField", label="Your name", value={"@path": "/contact/name"}, placeholder="Jane Doe"),
        # Validation lives on the Save button only: a field check shows its error before anything is typed.
        s.add("TextField", label="Email", value={"@path": "/contact/email"}, placeholder="jane@company.com"),
        s.add("TextField", label="Phone (optional)", value={"@path": "/contact/phone"}, placeholder="215-555-0100"),
        s.add("Row", children=[save]),
    ]
    return s.card(children)


def _registration_contact(data: dict, state: State) -> Optional[_Surface]:
    if not data.get("customer_id") or _has_contact_email(state):
        return None
    return _contact_card(
        "Where should we send your quote and order confirmation?",
        "We email your quote, order confirmation, payment receipt and installation reminders.",
        "", state,
    )


def _order_contact(data: dict, state: State) -> Optional[_Surface]:
    return _contact_card(
        "Who should receive your order confirmation?",
        "An email address is needed to place your order.",
        " Please place my order.", state,
    )


#: Results that are errors but still get a card: create_order without an email.
_ERROR_BUILDERS: dict[tuple[str, str], tuple[str, Callable[[dict, State], Optional[_Surface]]]] = {
    ("create_order", "contact_email_required"): ("contact", _order_contact),
}

_BUILDERS: dict[str, tuple[str, Callable[[dict, State], Optional[_Surface]]]] = {
    "add_new_company": ("contact", _registration_contact),
    **{t: ("quote", _quote) for t in QUOTE_TOOLS},
    **{t: ("serviceability", _serviceability) for t in SERVICEABILITY_TOOLS},
    **{t: ("products", _products) for t in PRODUCT_LIST_TOOLS},
    **{t: ("products", _compare) for t in COMPARE_TOOLS},
    **{t: ("products", _product_detail) for t in PRODUCT_DETAIL_TOOLS},
    **{t: ("cart", _cart) for t in CART_TOOLS},
    **{t: ("order", _order) for t in ORDER_TOOLS},
    **{t: ("scheduling", _slots) for t in SLOT_TOOLS},
    **{t: ("scheduling", _scheduled) for t in SCHEDULED_TOOLS},
    **{t: ("payment", _payment_methods) for t in PAYMENT_METHOD_TOOLS},
    **{t: ("payment", _receipt) for t in PAYMENT_TOOLS},
    **{t: ("service_change", _removal_terms) for t in REMOVAL_TERMS_TOOLS},
    **{t: ("service_change", _removal_request) for t in REMOVAL_REQUEST_TOOLS},
}

SURFACE_TOOLS = frozenset(_BUILDERS)


#: Surfaces keyed on their entity, so a repeated result updates one card (spec: one surface per cart, quote and order).
_ENTITY_KEYS = (
    (QUOTE_TOOLS, ("quote",), "offer_id", "quote"),
    (CART_TOOLS, ("cart",), "cart_id", "cart"),
    (ORDER_TOOLS, ("order",), "order_id", "order"),
    (REMOVAL_REQUEST_TOOLS, (), "request_id", "service-request"),
)


def surface_id_for(tool: str, data: dict) -> str:
    for tools, nested, key, prefix in _ENTITY_KEYS:
        if tool in tools:
            inner = next((data[n] for n in nested if isinstance(data.get(n), dict)), data)
            entity = inner.get(key) or data.get(key)
            if entity:
                return f"{prefix}-{entity}"
    digest = hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()[:12]
    return f"{tool}-{digest}"


def build_surface(tool: str, response: Any, state: Optional[State] = None,
                  surface_id: Optional[str] = None) -> Optional[dict]:
    """The ``a2ui`` SSE payload fields for one tool result, or ``None``.

    ``state`` is the journey state (session state at turn start plus context
    updates seen so far): it filters product lists to the checked address and
    gives the payment surface its amount due. ``surface_id`` replaces the derived
    id, to update a surface already shown (the turn's merged plan picker).
    """
    entry = _BUILDERS.get(tool)
    if entry is None and not any(t == tool for t, _ in _ERROR_BUILDERS):
        return None
    data = tool_payload(response)
    if not data:
        return None
    if data.get("success") is False or data.get("error"):
        entry = _ERROR_BUILDERS.get((tool, str(data.get("error"))))
        if entry is None:
            return None
    kind, builder = entry
    try:
        surface = builder(data, state or {})
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    if surface is None:
        return None
    surface_id = surface_id or surface_id_for(tool, data)
    return {"surface_id": surface_id, "kind": kind, "operations": _operations(surface_id, surface)}
