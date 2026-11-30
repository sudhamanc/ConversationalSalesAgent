"""Orders are built from the quote (spec: agent-services "Orders are built from the quote")."""

import contextlib
import json
from types import SimpleNamespace

import pytest

from order_agent import prompts
from order_agent.tools import order_tools

QUOTE_ITEMS = [
    {"product_id": "FIB-1G", "product_name": "Business Fiber 1 Gbps", "quantity": 1, "final_price": 212.89},
    {"product_id": "VOICE-STD", "product_name": "Business Voice Standard", "quantity": 1, "final_price": 20.52},
    {"product_id": "VOICE-UCAAS", "product_name": "Unified Communications (UCaaS)", "quantity": 1,
     "final_price": 33.34},
]


@pytest.fixture
def offline(monkeypatch):
    calls = {"saved": [], "converted": [], "ordered": []}
    quote = {"offer_id": "OFF-57CE2ADDF4", "status": "active", "items_json": json.dumps(QUOTE_ITEMS),
             "monthly_total": 266.75}
    monkeypatch.setattr(order_tools.db, "transaction", lambda: contextlib.nullcontext(object()))
    monkeypatch.setattr(order_tools, "load_quote_for_order", lambda offer_id, conn=None: dict(quote))
    monkeypatch.setattr(order_tools, "save_order", lambda order, conn=None: calls["saved"].append(order))
    monkeypatch.setattr(order_tools, "convert_active_carts", lambda cid, conn=None: calls["converted"].append(cid))
    monkeypatch.setattr(order_tools, "mark_ordered", lambda offer_id, conn=None: calls["ordered"].append(offer_id))
    monkeypatch.setattr(order_tools.notifications, "enqueue", lambda *a, **kw: "NTF-1")
    calls["quote"] = quote
    return calls


def _ctx():
    return SimpleNamespace(state={
        "customer_context": {"customer_id": "CUST-1", "contact": {"email": "a@b.com"}},
        "offer_context": {"offer_id": "OFF-57CE2ADDF4", "total_price": 266.75},
    })


def test_order_lines_and_total_come_from_the_quote(offline):
    ctx = _ctx()
    result = order_tools.create_order(
        customer_name="Mouseboy Inc", service_address="123 Main Street, Philadelphia, PA 19103",
        service_type="Business Fiber 1 Gbps", price=999.0, tool_context=ctx,
    )
    assert result["success"] is True
    assert result["total_amount"] == 266.75
    assert [i["service_type"] for i in result["items"]] == [i["product_name"] for i in QUOTE_ITEMS]
    assert [i["subtotal"] for i in result["items"]] == [212.89, 20.52, 33.34]
    assert result["service_type"] == "Business Fiber 1 Gbps, Business Voice Standard, Unified Communications (UCaaS)"
    assert offline["ordered"] == ["OFF-57CE2ADDF4"] and offline["converted"] == ["CUST-1"]
    assert ctx.state["offer_context"]["status"] == "ordered"
    assert ctx.state["offer_context"]["order_id"] == result["order_id"]
    assert ctx.state["order_context"]["total_amount"] == 266.75


def test_ordered_quote_is_refused(offline, monkeypatch):
    quote = {**offline["quote"], "status": "ordered", "order_id": "ORD-1"}
    monkeypatch.setattr(order_tools, "load_quote_for_order", lambda offer_id, conn=None: quote)
    result = order_tools.create_order(customer_name="Mouseboy Inc", service_address="123 Main Street",
                                      service_type="x", tool_context=_ctx())
    assert result["error"] == "quote_already_ordered" and result["order_id"] == "ORD-1"
    assert offline["saved"] == []


def test_order_without_quote_keeps_the_given_line(offline, monkeypatch):
    monkeypatch.setattr(order_tools, "load_quote_for_order", lambda offer_id, conn=None: None)
    ctx = SimpleNamespace(state={"customer_context": {"customer_id": "CUST-1", "contact": {"email": "a@b.com"}}})
    result = order_tools.create_order(customer_name="Mouseboy Inc", service_address="123 Main Street",
                                      service_type="Business Fiber 1 Gbps", price=249.0, tool_context=ctx)
    assert result["total_amount"] == 249.0 and len(result["items"]) == 1


def test_prompt_orders_quotes_without_a_cart():
    text = prompts.ORDER_AGENT_INSTRUCTION
    assert "ORDER FROM A QUOTE (no cart)" in text
    assert "Do NOT call create_cart or add_to_cart" in text
    assert "never invent, guess or reuse a cart id" in text
    assert "quote_already_ordered" in text
