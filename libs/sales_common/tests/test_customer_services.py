"""Existing services from orders (spec: agent-services "Existing services are known")."""

import json

import pytest

from sales_common.repositories.customer_services import existing_services, summarize_services

FIRST = {
    "order_id": "ORD-1", "status": "fulfilled", "total_amount": 266.75, "created_at": "2026-11-30T06:13:22",
    "term_months": 36,
    "items_json": json.dumps([
        {"product_id": "FIB-1G", "product_name": "Business Fiber 1 Gbps", "quantity": 1, "final_price": 212.89},
        {"product_id": "VOICE-STD", "product_name": "Business Voice Standard", "quantity": 1, "final_price": 20.52},
        {"product_id": "VOICE-UCAAS", "product_name": "Unified Communications (UCaaS)", "quantity": 1, "final_price": 33.34},
    ]),
}
SECOND = {
    "order_id": "ORD-2", "status": "pending_payment", "total_amount": 323.19, "created_at": "2026-11-30T06:19:09",
    "term_months": 24,
    "items_json": json.dumps([{"product_id": "SDWAN-PRO", "product_name": "SD-WAN Professional", "quantity": 1,
                               "final_price": 323.19}]),
}


def test_orders_and_quote_items_add_up():
    out = summarize_services([SECOND, FIRST])
    assert out["product_ids"] == ["FIB-1G", "SDWAN-PRO", "VOICE-STD", "VOICE-UCAAS"]
    assert out["monthly_total"] == 589.94
    assert out["term_months"] == 24  # the latest order's term
    assert [s["order_id"] for s in out["services"]] == ["ORD-1", "ORD-1", "ORD-1", "ORD-2"]
    assert out["services"][0]["monthly_price"] == 212.89


def test_order_without_quote_uses_its_lines():
    legacy = {"order_id": "ORD-0", "status": "fulfilled", "total_amount": 249.0, "created_at": "2026-01-01",
              "items_json": None, "term_months": None}
    out = summarize_services([legacy], {"ORD-0": [{"service_type": "Business Fiber 1 Gbps", "price": 249.0,
                                                    "quantity": 1, "subtotal": 249.0}]})
    assert out["services"][0]["product_name"] == "Business Fiber 1 Gbps"
    assert out["product_ids"] == [] and out["monthly_total"] == 249.0 and out["term_months"] is None


def test_no_customer_has_no_services():
    assert existing_services(None) == {"services": [], "product_ids": [], "monthly_total": 0.0,
                                       "term_months": None, "order_ids": []}


@pytest.mark.pg
def test_cancelled_orders_are_ignored(pg_url):
    from sales_common import db, migrate

    migrate.run(seed=False)
    now = "2026-11-30T06:00:00"
    with db.transaction() as conn:
        conn.execute("DELETE FROM orders WHERE customer_id = 'CUST-ES'")
        conn.execute(
            "INSERT INTO quotes (offer_id, customer_id, items_json, term_months, subtotal, total_price, "
            "monthly_total, yearly_total, full_quote_json, status, created_at, updated_at, expires_at) "
            "VALUES ('OFF-ESTEST0001', 'CUST-ES', %s, 36, 249, 212.89, 212.89, 2554.68, '{}', 'ordered', %s, %s, %s) "
            "ON CONFLICT (offer_id) DO NOTHING",
            (json.dumps([{"product_id": "FIB-1G", "product_name": "Business Fiber 1 Gbps", "quantity": 1,
                          "final_price": 212.89}]), now, now, now),
        )
        for order_id, status in (("ORD-ES-1", "paid"), ("ORD-ES-2", "cancelled")):
            conn.execute(
                "INSERT INTO orders (order_id, customer_name, customer_id, service_address, contact_phone, "
                "offer_id, status, total_amount, created_at, updated_at) "
                "VALUES (%s, 'ES', 'CUST-ES', '1 Main St', '-', 'OFF-ESTEST0001', %s, 212.89, %s, %s)",
                (order_id, status, now, now),
            )
    out = existing_services("CUST-ES")
    assert out["order_ids"] == ["ORD-ES-1"]
    assert out["product_ids"] == ["FIB-1G"] and out["term_months"] == 36


def test_each_service_carries_its_order_date_and_term():
    out = summarize_services([FIRST, SECOND])
    fiber = out["services"][0]
    sdwan = out["services"][-1]
    assert (fiber["ordered_at"], fiber["term_months"]) == ("2026-11-30T06:13:22", 36)
    assert (sdwan["ordered_at"], sdwan["term_months"]) == ("2026-11-30T06:19:09", 24)


def test_service_change_request_is_a_notification_type():
    from sales_common import notifications

    assert "service_change_request" in notifications.NOTIFICATION_TYPES
