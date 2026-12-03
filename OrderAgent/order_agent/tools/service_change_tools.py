"""Removing an existing service: terms and recorded requests (the "D" of MACD).

Spec: agent-services "Removal terms for an existing service" and "Removal
requests are recorded". The customer's services come from
``sales_common.repositories.customer_services.existing_services``. A request is a
ticket in ``service_change_requests`` (migration 007) plus a
``service_change_request`` email through the notification outbox, written in one
transaction. Nothing here changes an order, a fulfillment or a service: the
retention team works the ticket.
"""

from __future__ import annotations

import calendar
import re
from datetime import date, datetime
from typing import Any, Dict, Optional

import psycopg
from google.adk.tools.tool_context import ToolContext

from sales_common import db, notifications
from sales_common.ids import new_id
from sales_common.repositories.customer_services import existing_services

from ..utils.logger import get_logger

logger = get_logger(__name__)

#: Early termination fee: this share of the remaining monthly charges for the term
#: (FAQ services/catalog/data/faq_docs/cancellation_and_changes.md).
EARLY_TERMINATION_RATE = 0.5
REQUEST_TYPES = ("disconnect", "retention_callback")
#: An order in this status is installed and active; earlier statuses are not active yet.
ACTIVE_ORDER_STATUS = "fulfilled"
_FILLER = {"my", "our", "the", "a", "service", "services", "plan", "plans", "line", "lines", "please",
           "subscription", "account"}
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ---------------------------------------------------------------------------
# Pure helpers (unit-tested without a database)
# ---------------------------------------------------------------------------


def _norm(text: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower())


def _tokens(query: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", (query or "").lower())
    return [w for w in words if w not in _FILLER]


def _label(service: Dict[str, Any]) -> Dict[str, Any]:
    return {k: service.get(k) for k in ("product_id", "product_name", "monthly_price", "order_id", "order_status")}


def match_services(services: list[Dict[str, Any]], query: str, order_id: Optional[str] = None) -> list[Dict[str, Any]]:
    """The existing services ``query`` names: an exact product id wins, else every query word must match.

    Spacing and punctuation are ignored ("sdwan" matches "SD-WAN Professional"); ``order_id``
    narrows the candidates.
    """
    pool = [s for s in services if not order_id or s.get("order_id") == order_id]
    exact = [s for s in pool if s.get("product_id") and _norm(s["product_id"]) == _norm(query)]
    if exact:
        return exact
    tokens = _tokens(query)
    if not tokens:
        return []
    matches = []
    for service in pool:
        haystack = _norm(service.get("product_name")) + _norm(service.get("product_id"))
        if all(_norm(t) in haystack for t in tokens):
            matches.append(service)
    return matches


def _parse_date(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def _add_months(day: date, months: int) -> date:
    month_index = day.month - 1 + months
    year, month = day.year + month_index // 12, month_index % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def _months_between(start: date, end: date) -> int:
    months = (end.year - start.year) * 12 + (end.month - start.month)
    if end.day < start.day:
        months -= 1
    return max(months, 0)


def removal_terms(service: Dict[str, Any], term_months: Optional[int] = None,
                  today: Optional[date] = None) -> Dict[str, Any]:
    """Contract term, months remaining and early termination fee for removing ``service``."""
    today = today or date.today()
    term = service.get("term_months") or term_months
    term = int(term) if term else None
    monthly = round(float(service.get("monthly_price") or 0.0), 2)
    active = service.get("order_status") == ACTIVE_ORDER_STATUS
    start = _parse_date(service.get("ordered_at"))
    end = _add_months(start, term) if start and term else None
    remaining = max(term - _months_between(start, today), 0) if start and term else None

    if not active:
        fee: Optional[float] = 0.0
        policy = ("This service is not active yet: its order can be cancelled at no charge before the "
                  "service is activated.")
    elif remaining is None:
        fee = None
        policy = ("No contract term is on file for this service; the retention team confirms any early "
                  "termination fee.")
    else:
        fee = round(EARLY_TERMINATION_RATE * monthly * remaining, 2)
        policy = ("Ending an active contract before the end of its term incurs an early termination fee of "
                  "50% of the remaining monthly charges for the term.")
    return {
        "service_active": active,
        "monthly_price": monthly,
        "term_months": term,
        "contract_start": start.isoformat() if start else None,
        "contract_end": end.isoformat() if end else None,
        "months_remaining": remaining,
        "early_termination_fee": fee,
        "fee_is_estimate": True,
        "fee_policy": policy,
    }


# ---------------------------------------------------------------------------
# Lookups
# ---------------------------------------------------------------------------


def _customer(tool_context: Optional[ToolContext]) -> Dict[str, Any]:
    if tool_context is None:
        return {}
    customer = tool_context.state.get("customer_context") or {}
    return customer if isinstance(customer, dict) else {}


def _resolve(service: str, order_id: Optional[str], tool_context: Optional[ToolContext],
             conn=None) -> tuple[Optional[Dict[str, Any]], Dict[str, Any], Dict[str, Any]]:
    """``(matched service, error result, existing services view)``: exactly one of the first two is set."""
    customer_id = _customer(tool_context).get("customer_id")
    if not customer_id:
        return None, {
            "success": False,
            "error": "customer_not_identified",
            "message": "The customer is not identified yet. Ask for their business name so their account "
                       "and services can be found.",
        }, {}
    view = existing_services(customer_id, conn=conn)
    services = view.get("services") or []
    if not services:
        return None, {
            "success": False,
            "error": "no_existing_services",
            "customer_id": customer_id,
            "message": "This customer has no ordered or active services on file. Tell the customer; do not "
                       "record a request.",
        }, view
    matches = match_services(services, service, order_id)
    if not matches:
        return None, {
            "success": False,
            "error": "service_not_found",
            "customer_id": customer_id,
            "requested": service,
            "existing_services": [_label(s) for s in services],
            "message": f"No service named '{service}' is on this customer's account. Tell them which services "
                       "they have and ask which one they mean.",
        }, view
    if len(matches) > 1:
        return None, {
            "success": False,
            "error": "ambiguous_service",
            "customer_id": customer_id,
            "requested": service,
            "candidates": [_label(s) for s in matches],
            "message": "Several services match. Ask the customer which one (name the candidates); then call "
                       "again with that service name (and its order_id when two have the same name).",
        }, view
    return matches[0], {}, view


def _open_request(conn, customer_id: str, matched: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    row = conn.execute(
        "SELECT request_id, request_type, status, created_at, contact_email FROM service_change_requests "
        "WHERE customer_id = %s AND status = 'open' AND COALESCE(order_id, '') = %s "
        "AND (product_id = %s OR (product_id IS NULL AND product_name = %s)) "
        "ORDER BY created_at DESC LIMIT 1",
        (customer_id, matched.get("order_id") or "", matched.get("product_id"), matched.get("product_name")),
    ).fetchone()
    return dict(row) if row else None


def _order_services(view: Dict[str, Any], matched: Dict[str, Any]) -> list[str]:
    return [str(s.get("product_name")) for s in view.get("services") or []
            if s.get("order_id") == matched.get("order_id")]


def _terms_result(customer_id: str, matched: Dict[str, Any], view: Dict[str, Any]) -> Dict[str, Any]:
    terms = removal_terms(matched, view.get("term_months"))
    return {
        "success": True,
        "customer_id": customer_id,
        "service": _label(matched),
        **terms,
        "order_services": _order_services(view, matched),
        "request_types": list(REQUEST_TYPES),
    }


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


def get_service_removal_terms(
    service: str,
    order_id: Optional[str] = None,
    tool_context: Optional[ToolContext] = None,
) -> Dict[str, Any]:
    """
    Terms for removing one of the customer's existing services: call this FIRST when the
    customer asks to remove, disconnect, terminate or cancel a service they already have.

    Finds the service among the customer's ordered and active services and returns its
    monthly price, contract term, contract end, months remaining and early termination fee
    (50% of the remaining monthly charges for an active service; none before activation),
    plus any open removal request for it. Records nothing.

    Args:
        service: The service as the customer named it (e.g. "SD-WAN", "voice", "SDWAN-PRO")
        order_id: Only when two services have the same name: the order of the one meant

    Returns:
        JSON with the terms, or an error: customer_not_identified, no_existing_services,
        service_not_found (with existing_services) or ambiguous_service (with candidates)
    """
    try:
        with db.transaction() as conn:
            matched, error, view = _resolve(service, order_id, tool_context, conn=conn)
            if error:
                return error
            customer_id = _customer(tool_context)["customer_id"]
            result = _terms_result(customer_id, matched, view)
            open_request = _open_request(conn, customer_id, matched)
        if open_request:
            result["open_request"] = open_request
        return result
    except psycopg.Error as exc:
        logger.error("Removal terms lookup failed: %s", exc)
        return {"success": False, "error": f"Removal terms lookup error: {exc}"}


def request_service_removal(
    service: str,
    request_type: str = "disconnect",
    reason: Optional[str] = None,
    preferred_contact_time: Optional[str] = None,
    order_id: Optional[str] = None,
    tool_context: Optional[ToolContext] = None,
) -> Dict[str, Any]:
    """
    Record the customer's request to remove one of their existing services, after they chose
    what they want: a disconnect request, or a call from the retention team first.

    Stores a ticket (request_id SCR-...) with the contract term and early termination fee and
    emails the customer a confirmation. An open request for the same service is returned as it
    is (already_requested: true). Does not change any order or service: the service stays
    active until the retention team completes the disconnect.

    Args:
        service: The service as the customer named it (e.g. "SD-WAN")
        request_type: "disconnect" or "retention_callback"
        reason: The customer's reason, only if they gave one (never ask for it)
        preferred_contact_time: When the customer wants to be called, only if they said
        order_id: Only when two services have the same name: the order of the one meant

    Returns:
        JSON with request_id, request_type, status, the terms and email_notification_id,
        or the same errors as get_service_removal_terms
    """
    request_type = (request_type or "disconnect").strip().lower()
    if request_type not in REQUEST_TYPES:
        return {
            "success": False,
            "error": "invalid_request_type",
            "message": f"request_type must be one of: {', '.join(REQUEST_TYPES)}.",
        }
    customer = _customer(tool_context)
    contact = customer.get("contact") if isinstance(customer.get("contact"), dict) else {}
    try:
        with db.transaction() as conn:
            matched, error, view = _resolve(service, order_id, tool_context, conn=conn)
            if error:
                return error
            customer_id = customer["customer_id"]
            result = _terms_result(customer_id, matched, view)
            result.pop("request_types", None)

            existing = _open_request(conn, customer_id, matched)
            if existing:
                return {
                    **result,
                    "already_requested": True,
                    "request_id": existing["request_id"],
                    "request_type": existing["request_type"],
                    "status": existing["status"],
                    "contact_email": existing.get("contact_email"),
                    "message": f"Request {existing['request_id']} for this service is already open. Give the "
                               "customer that ticket id; no new request was made.",
                }

            email = contact.get("email") if _EMAIL_RE.match(str(contact.get("email") or "")) else None
            if not email and matched.get("order_id"):
                row = conn.execute("SELECT contact_email FROM orders WHERE order_id = %s",
                                   (matched["order_id"],)).fetchone()
                email = (row or {}).get("contact_email")
            request_id = new_id("SCR")
            now = db.now_iso()
            label = result["service"]
            notification_id = notifications.enqueue(
                "service_change_request",
                recipient_email=email,
                customer_id=customer_id,
                order_id=matched.get("order_id"),
                args={
                    "request_id": request_id,
                    "customer_name": customer.get("company_name"),
                    "request_type": request_type,
                    "product_name": label.get("product_name"),
                    "order_id": matched.get("order_id"),
                    "service_active": result["service_active"],
                    "monthly_price": result["monthly_price"],
                    "term_months": result["term_months"],
                    "contract_end": result["contract_end"],
                    "months_remaining": result["months_remaining"],
                    "early_termination_fee": result["early_termination_fee"],
                    "preferred_contact_time": preferred_contact_time,
                },
                conn=conn,
            )
            conn.execute(
                "INSERT INTO service_change_requests (request_id, customer_id, order_id, product_id, product_name, "
                "request_type, status, reason, preferred_contact_time, contact_email, monthly_price, term_months, "
                "months_remaining, early_termination_fee, contract_end, notification_id, created_at, updated_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,'open',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (request_id, customer_id, matched.get("order_id"), matched.get("product_id"),
                 label.get("product_name"), request_type, reason, preferred_contact_time, email,
                 result["monthly_price"], result["term_months"], result["months_remaining"],
                 result["early_termination_fee"], result["contract_end"], notification_id, now, now),
            )
        logger.info("Service change request %s (%s) for %s / %s", request_id, request_type, customer_id,
                    label.get("product_name"))
        return {
            **result,
            "request_id": request_id,
            "request_type": request_type,
            "status": "open",
            "reason": reason,
            "preferred_contact_time": preferred_contact_time,
            "contact_email": email,
            "email_notification_id": notification_id,
            "created_at": now,
            "message": f"Request {request_id} recorded. The retention team contacts the customer; the service "
                       "stays active until the disconnect is completed.",
        }
    except psycopg.Error as exc:
        logger.error("Service change request failed: %s", exc)
        return {"success": False, "error": f"Service change request error: {exc}"}
