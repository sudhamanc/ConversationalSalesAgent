"""A customer's existing services, derived from their orders (spec: agent-services "Existing services are known").

Every open or fulfilled order counts: its products come from the order's quote
(``orders.offer_id`` -> ``quotes.items_json``), or from its ``order_items`` lines when
the order has no quote. Used by the offer service for add-on quotes and by the
returning-customer summary. Read-only; no table of its own.
"""

from __future__ import annotations

import json
from typing import Any, Iterable, Optional

from psycopg import Connection

from ..db import transaction

#: Order statuses whose products the customer has (ordered, paid, installed).
EXISTING_ORDER_STATUSES = ("pending_payment", "payment_approved", "paid", "confirmed", "fulfilled")


def _money(value: Any) -> float:
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return 0.0


def _quote_items(items_json: Any) -> list[dict]:
    try:
        items = json.loads(items_json or "[]")
    except (TypeError, ValueError):
        return []
    return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []


def summarize_services(orders: Iterable[dict], lines_by_order: Optional[dict[str, list[dict]]] = None) -> dict[str, Any]:
    """Aggregate order rows (with the joined quote columns) into the existing-services view.

    ``orders`` rows carry ``order_id``, ``status``, ``total_amount``, ``created_at`` and,
    for orders made from a quote, ``items_json`` and ``term_months``. Each service carries
    its order's ``ordered_at`` (``created_at``) and ``term_months`` (the contract of that order). ``lines_by_order``
    holds the ``order_items`` rows of orders without quote items.
    """
    lines_by_order = lines_by_order or {}
    services: list[dict[str, Any]] = []
    monthly_total = 0.0
    term_months: Optional[int] = None
    for order in sorted(orders, key=lambda o: str(o.get("created_at") or "")):
        order_id = order.get("order_id")
        status = order.get("status")
        ordered_at = str(order.get("created_at") or "") or None
        order_term = int(order["term_months"]) if order.get("term_months") else None
        items = _quote_items(order.get("items_json"))
        if items:
            for item in items:
                services.append({
                    "product_id": item.get("product_id"),
                    "product_name": item.get("product_name") or item.get("product_id"),
                    "quantity": int(item.get("quantity") or 1),
                    "monthly_price": _money(item.get("final_price", item.get("price"))),
                    "order_id": order_id,
                    "order_status": status,
                    "ordered_at": ordered_at,
                    "term_months": order_term,
                })
            if order_term:
                term_months = order_term
        else:
            for line in lines_by_order.get(order_id, []):
                services.append({
                    "product_id": None,
                    "product_name": line.get("service_type"),
                    "quantity": int(line.get("quantity") or 1),
                    "monthly_price": _money(line.get("subtotal", line.get("price"))),
                    "order_id": order_id,
                    "order_status": status,
                    "ordered_at": ordered_at,
                    "term_months": order_term,
                })
        monthly_total += _money(order.get("total_amount"))
    return {
        "services": services,
        "product_ids": sorted({s["product_id"] for s in services if s["product_id"]}),
        "monthly_total": round(monthly_total, 2),
        "term_months": term_months,
        "order_ids": [o.get("order_id") for o in orders],
    }


def existing_services(customer_id: Optional[str], conn: Optional[Connection] = None) -> dict[str, Any]:
    """The customer's existing services (``services``, ``product_ids``, ``monthly_total``, ``term_months``)."""
    if not customer_id:
        return summarize_services([])

    def _load(c: Connection) -> dict[str, Any]:
        orders = list(
            c.execute(
                "SELECT o.order_id, o.status, o.total_amount, o.created_at, q.items_json, q.term_months "
                "FROM orders o LEFT JOIN quotes q ON q.offer_id = o.offer_id "
                "WHERE o.customer_id = %s AND o.status = ANY(%s) ORDER BY o.created_at",
                (customer_id, list(EXISTING_ORDER_STATUSES)),
            ).fetchall()
        )
        without_quote = [o["order_id"] for o in orders if not _quote_items(o.get("items_json"))]
        lines: dict[str, list[dict]] = {}
        if without_quote:
            for row in c.execute(
                "SELECT order_id, service_type, price, quantity, subtotal FROM order_items "
                "WHERE order_id = ANY(%s) ORDER BY id",
                (without_quote,),
            ).fetchall():
                lines.setdefault(row["order_id"], []).append(row)
        return summarize_services(orders, lines)

    if conn is not None:
        return _load(conn)
    with transaction() as own:
        return _load(own)
