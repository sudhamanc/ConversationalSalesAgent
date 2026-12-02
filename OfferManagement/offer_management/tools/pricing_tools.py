"""
Deterministic pricing and offer tools.

All prices are controlled here so OfferManagement is the single source of truth.
"""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any, Dict, Iterable, List, Optional

import psycopg
from google.adk.tools.tool_context import ToolContext

from sales_common import db, notifications
from sales_common.repositories.customer_services import existing_services

from ..utils.cache import cache_result, get_cached_result
from ..utils.logger import get_logger
from ..utils.quote_db import save_quote, load_quotes_for_customer, load_quote

logger = get_logger(__name__)

PRODUCT_PRICE_BOOK = {
    "FIB-1G": {"product_name": "Business Fiber 1 Gbps", "unit_price": 249.0, "family": "internet"},
    "FIB-5G": {"product_name": "Business Fiber 5 Gbps", "unit_price": 599.0, "family": "internet"},
    "FIB-10G": {"product_name": "Business Fiber 10 Gbps", "unit_price": 999.0, "family": "internet"},
    "COAX-200M": {"product_name": "Business Internet 200 Mbps", "unit_price": 79.0, "family": "internet"},
    "COAX-500M": {"product_name": "Business Internet 500 Mbps", "unit_price": 149.0, "family": "internet"},
    "COAX-1G": {"product_name": "Business Internet 1 Gbps", "unit_price": 249.0, "family": "internet"},
    "VOICE-BAS": {"product_name": "Business Voice Basic", "unit_price": 29.0, "family": "voice"},
    "VOICE-STD": {"product_name": "Business Voice Standard", "unit_price": 24.0, "family": "voice"},
    "VOICE-ENT": {"product_name": "Business Voice Enterprise", "unit_price": 19.0, "family": "voice"},
    "VOICE-UCAAS": {"product_name": "Unified Communications (UCaaS)", "unit_price": 39.0, "family": "voice"},
    "SDWAN-ESS": {"product_name": "SD-WAN Essentials", "unit_price": 199.0, "family": "sdwan"},
    "SDWAN-PRO": {"product_name": "SD-WAN Professional", "unit_price": 399.0, "family": "sdwan"},
    "SDWAN-ENT": {"product_name": "SD-WAN Enterprise", "unit_price": 699.0, "family": "sdwan"},
    "MOB-BAS": {"product_name": "Business Mobile Basic", "unit_price": 35.0, "family": "mobile"},
    "MOB-UNL": {"product_name": "Business Mobile Unlimited", "unit_price": 55.0, "family": "mobile"},
    "MOB-PREM": {"product_name": "Business Mobile Premium", "unit_price": 75.0, "family": "mobile"},
}

TERM_DISCOUNTS = {
    12: 0.0,
    24: 0.05,
    36: 0.10,
}

BUNDLE_DISCOUNTS = {
    "internet_plus_voice": 0.05,
    "internet_plus_sdwan": 0.07,
    "triple_play": 0.10,
}

# BANT-score tiers → loyalty / readiness discount
# Prospects with higher qualification scores earn better rates.
BANT_DISCOUNTS = {
    "A": {"rate": 0.08, "label": "Preferred Business Discount (Tier A)"},
    "B": {"rate": 0.04, "label": "Business Advantage Discount (Tier B)"},
    "C": {"rate": 0.00, "label": None},  # No BANT discount for low-qualified
}


def _get_bant_discount_rate(bant_score: float) -> tuple[float, str | None]:
    """Return (discount_rate, customer_facing_label) based on BANT score 0-100."""
    if bant_score >= 66.7:
        tier = BANT_DISCOUNTS["A"]
    elif bant_score >= 33.3:
        tier = BANT_DISCOUNTS["B"]
    else:
        tier = BANT_DISCOUNTS["C"]
    return tier["rate"], tier["label"]


def _normalize_items(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    normalized: List[Dict[str, Any]] = []
    for item in items:
        product_id = str(item.get("product_id", "")).strip().upper()
        quantity = item.get("quantity", 1)
        try:
            quantity = int(quantity)
        except (TypeError, ValueError):
            quantity = 1
        if quantity < 1:
            quantity = 1
        if product_id:
            normalized.append({"product_id": product_id, "quantity": quantity})
    normalized.sort(key=lambda x: x["product_id"])
    return normalized


def _get_bundle_discount_rate(product_ids: List[str], existing_ids: Iterable[str] = ()) -> float:
    """Bundle rate over the quoted products plus the customer's existing ones (add-on quotes)."""
    families = {
        PRODUCT_PRICE_BOOK[pid]["family"] for pid in [*product_ids, *existing_ids] if pid in PRODUCT_PRICE_BOOK
    }
    has_internet = "internet" in families
    has_voice = "voice" in families
    has_sdwan = "sdwan" in families

    if has_internet and has_voice and has_sdwan:
        return BUNDLE_DISCOUNTS["triple_play"]
    if has_internet and has_sdwan:
        return BUNDLE_DISCOUNTS["internet_plus_sdwan"]
    if has_internet and has_voice:
        return BUNDLE_DISCOUNTS["internet_plus_voice"]
    return 0.0


def _make_offer_id(payload: Dict[str, Any]) -> str:
    digest = hashlib.sha1(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:10]
    return f"OFF-{digest.upper()}"


def _publish_offer_context(
    tool_context: Optional[ToolContext],
    quote: Dict[str, Any],
    customer_id: Optional[str],
    company_name: Optional[str],
) -> None:
    """Write ``offer_context`` to session state (exported to the gateway as ``_context_update``)."""
    if tool_context is None:
        return
    tool_context.state["offer_context"] = {
        "offer_id": quote["offer_id"],
        "customer_id": customer_id,
        "company_name": company_name,
        "items": quote["items"],
        "term_months": quote["term_months"],
        "total_price": quote["total_price"],
        "monthly_total": quote["monthly_total"],
        "total_discount": quote["total_discount"],
    }
    for key in ("quote_type", "existing_monthly_total", "combined_monthly_total", "combined_yearly_total",
                "existing_term_months", "already_has"):
        if key in quote:
            tool_context.state["offer_context"][key] = quote[key]
    logger.info(
        f"[STATE WRITE] generate_offer_quote -> offer_context offer_id={quote['offer_id']} "
        f"total_price={quote['total_price']}"
    )


def find_best_bundle_offer(items: str, term_months: int = 12, bant_score: float = 0.0) -> Dict[str, Any]:
    """
    Evaluate bundle, term, and BANT-score discount rates for selected products.

    Args:
        items: JSON string of list, e.g. '[{"product_id": "FIBER_1G", "quantity": 1}]'
        term_months: Contract duration (12, 24, or 36)
        bant_score: Prospect's BANT qualification score (0-100). Defaults to 0.

    Returns JSON-like dict with selected discount rates and generated offer id.
    """
    return _bundle_offer(items, term_months, bant_score)


def _bundle_offer(items: Any, term_months: int, bant_score: float, existing_ids: Iterable[str] = ()) -> Dict[str, Any]:
    if isinstance(items, str):
        items = json.loads(items)
    normalized_items = _normalize_items(items)
    existing_ids = sorted(set(existing_ids))
    cache_key = f"bundle:{json.dumps(normalized_items)}:{term_months}:{bant_score}:{','.join(existing_ids)}"
    cached = get_cached_result(cache_key)
    if cached:
        return cached

    invalid_ids = [item["product_id"] for item in normalized_items if item["product_id"] not in PRODUCT_PRICE_BOOK]
    if invalid_ids:
        result = {
            "found": False,
            "error": "unknown_products",
            "unknown_product_ids": sorted(set(invalid_ids)),
            "message": "One or more product ids are not recognized."
        }
        cache_result(cache_key, result)
        return result

    if term_months not in TERM_DISCOUNTS:
        term_months = 12

    product_ids = [item["product_id"] for item in normalized_items]
    bundle_discount_rate = _get_bundle_discount_rate(product_ids, existing_ids)
    term_discount_rate = TERM_DISCOUNTS[term_months]
    bant_discount_rate, bant_discount_label = _get_bant_discount_rate(float(bant_score))

    payload = {
        "items": normalized_items,
        "term_months": term_months,
        "bundle_discount_rate": bundle_discount_rate,
        "term_discount_rate": term_discount_rate,
        "bant_discount_rate": bant_discount_rate,
    }

    result = {
        "found": True,
        "offer_id": _make_offer_id(payload),
        "term_months": term_months,
        "bundle_discount_rate": bundle_discount_rate,
        "term_discount_rate": term_discount_rate,
        "bant_discount_rate": bant_discount_rate,
        "bant_discount_label": bant_discount_label,
    }

    cache_result(cache_key, result)
    return result


def _price_quote(normalized_items: List[Dict[str, Any]], bundle_result: Dict[str, Any], term_months: int) -> Dict[str, Any]:
    """Customer-independent line-item pricing, discounts and totals (cacheable)."""
    bundle_discount_rate = float(bundle_result["bundle_discount_rate"])
    term_discount_rate = float(bundle_result["term_discount_rate"])
    bant_discount_rate = float(bundle_result.get("bant_discount_rate", 0.0))
    bant_discount_label = bundle_result.get("bant_discount_label")

    priced_items: List[Dict[str, Any]] = []
    subtotal = 0.0
    total_bundle_discount = 0.0
    total_term_discount = 0.0
    total_bant_discount = 0.0
    total_discount = 0.0

    for item in normalized_items:
        product_id = item["product_id"]
        quantity = item["quantity"]
        product = PRODUCT_PRICE_BOOK[product_id]

        unit_price = float(product["unit_price"])
        extended_price = round(unit_price * quantity, 2)

        # Layer 1: Bundle discount on base price
        item_bundle_discount = round(extended_price * bundle_discount_rate, 2)
        after_bundle = round(extended_price - item_bundle_discount, 2)

        # Layer 2: Term discount on post-bundle price
        item_term_discount = round(after_bundle * term_discount_rate, 2)
        after_term = round(after_bundle - item_term_discount, 2)

        # Layer 3: BANT qualification discount on post-term price
        item_bant_discount = round(after_term * bant_discount_rate, 2)

        item_total_discount = round(item_bundle_discount + item_term_discount + item_bant_discount, 2)
        final_price = round(extended_price - item_total_discount, 2)

        subtotal = round(subtotal + extended_price, 2)
        total_bundle_discount = round(total_bundle_discount + item_bundle_discount, 2)
        total_term_discount = round(total_term_discount + item_term_discount, 2)
        total_bant_discount = round(total_bant_discount + item_bant_discount, 2)
        total_discount = round(total_discount + item_total_discount, 2)

        priced_items.append({
            "product_id": product_id,
            "product_name": product["product_name"],
            "quantity": quantity,
            "price_points": {
                "unit_price": unit_price,
                "extended_price": extended_price,
            },
            "discount": item_total_discount,
            "discount_detail": {
                "bundle_discount": item_bundle_discount,
                "term_discount": item_term_discount,
                "bant_discount": item_bant_discount,
            },
            "final_price": final_price,
        })

    total_price = round(subtotal - total_discount, 2)
    monthly_total = total_price
    yearly_total = round(monthly_total * 12, 2)

    # Build customer-friendly discount breakdown
    discount_breakdown: List[Dict[str, Any]] = []
    if bundle_discount_rate > 0:
        families = set()
        for item in normalized_items:
            pid = item["product_id"]
            if pid in PRODUCT_PRICE_BOOK:
                families.add(PRODUCT_PRICE_BOOK[pid]["family"])
        family_list = sorted(families)
        label = f"Multi-Product Bundle Discount ({' + '.join(f.title() for f in family_list)})"
        discount_breakdown.append({
            "type": "bundle",
            "label": label,
            "rate": bundle_discount_rate,
            "rate_display": f"{bundle_discount_rate * 100:.0f}%",
            "amount": total_bundle_discount,
        })
    if term_discount_rate > 0:
        discount_breakdown.append({
            "type": "term",
            "label": f"{term_months}-Month Commitment Discount",
            "rate": term_discount_rate,
            "rate_display": f"{term_discount_rate * 100:.0f}%",
            "amount": total_term_discount,
        })
    if bant_discount_rate > 0 and bant_discount_label:
        discount_breakdown.append({
            "type": "bant",
            "label": bant_discount_label,
            "rate": bant_discount_rate,
            "rate_display": f"{bant_discount_rate * 100:.0f}%",
            "amount": total_bant_discount,
        })

    return {
        "term_months": term_months if term_months in TERM_DISCOUNTS else 12,
        "items": priced_items,
        "subtotal": subtotal,
        "discount_breakdown": discount_breakdown,
        "total_discount": total_discount,
        "total_price": total_price,
        "monthly_total": monthly_total,
        "yearly_total": yearly_total,
    }


def _existing(customer_id: Optional[str]) -> Dict[str, Any]:
    """The customer's existing services; empty when unknown or the lookup fails (quote as new)."""
    try:
        return existing_services(customer_id)
    except Exception as exc:  # noqa: BLE001 - context only; never block a quote
        logger.warning("Existing services lookup failed for %s: %s", customer_id, type(exc).__name__)
        return existing_services(None)


def _split_owned(normalized_items: List[Dict[str, Any]], owned: Iterable[str]) -> tuple[List[Dict[str, Any]], List[str]]:
    """(items still to quote, product ids the customer already has)."""
    owned = set(owned)
    keep = [i for i in normalized_items if i["product_id"] not in owned]
    return keep, sorted({i["product_id"] for i in normalized_items if i["product_id"] in owned})


#: Bundle line of an add-on quote: the discount is earned together with the current services.
ADD_ON_BUNDLE_LABEL = "Bundle Discount (with your current services)"


def _add_on_fields(existing: Dict[str, Any], monthly_total: float, already_has: List[str]) -> Dict[str, Any]:
    """Quote fields of an add-on: what the customer has and the combined monthly and yearly totals."""
    combined = round(existing["monthly_total"] + float(monthly_total), 2)
    return {
        "quote_type": "add_on",
        "existing_services": [
            {k: s.get(k) for k in ("product_id", "product_name", "quantity", "monthly_price", "order_id", "order_status")}
            for s in existing["services"]
        ],
        "existing_monthly_total": existing["monthly_total"],
        "combined_monthly_total": combined,
        # Account-wide figures for the add-on card (spec: agent-services "Add-on quotes report account-wide totals").
        "combined_yearly_total": round(combined * 12, 2),
        "existing_term_months": existing.get("term_months"),
        "already_has": already_has,
    }


def _unordered_offer_id(offer_id: str, conn: Any) -> str:
    """``offer_id``, or a fresh id when that quote was already ordered (the upsert must not reopen it)."""
    row = conn.execute("SELECT status FROM quotes WHERE offer_id = %s", (offer_id,)).fetchone()
    if row and row.get("status") not in (None, "active"):
        return _make_offer_id({"reissue": offer_id, "at": db.now_iso()})
    return offer_id


def generate_offer_quote(items: str, term_months: Optional[int] = None, bant_score: float = 0.0, customer_id: str = None, company_name: str = None, customer_email: str = None, tool_context: Optional[ToolContext] = None) -> Dict[str, Any]:
    """
    Generate an itemized quote with price points, discounts, and totals.

    For a customer who already has ordered services the quote is an add-on: products they
    already have are left out (``already_has``), the bundle discount counts their existing
    products, the term defaults to their existing term, and the result adds
    ``existing_services``, ``existing_monthly_total`` and ``combined_monthly_total``.

    Args:
        items: JSON string of list, e.g. '[{"product_id": "FIBER_1G", "quantity": 1}]'
        term_months: Contract duration (12, 24, or 36). Omit to use the customer's existing term, else 12.
        bant_score: Prospect's BANT qualification score (0-100). Defaults to 0.
        customer_id: Customer identifier from Discovery (e.g., CUST-20260415-001). Links quote to customer.
        company_name: Company name from Discovery. Used for quote lookup.
        customer_email: Customer email address for sending quote confirmation notification.

    Returns required JSON payload for downstream order placement.
    """
    # Read customer_context from session state if customer_id / company_name
    # weren't passed by the LLM. Falls through to existing behavior if state
    # isn't populated yet.
    if tool_context is not None:
        cust_ctx = tool_context.state.get("customer_context") or {}
        logger.info(f"[STATE READ] generate_offer_quote <- customer_context = {cust_ctx}")
        state_cid = cust_ctx.get("customer_id")
        state_company = cust_ctx.get("company_name")
        if not customer_id and isinstance(state_cid, str):
            customer_id = state_cid
        if not company_name and isinstance(state_company, str):
            company_name = state_company
        contact = cust_ctx.get("contact") if isinstance(cust_ctx.get("contact"), dict) else {}
        if not customer_email and isinstance(contact.get("email"), str):
            customer_email = contact["email"]  # spec: guided-checkout

    if isinstance(items, str):
        items = json.loads(items)
    normalized_items = _normalize_items(items)

    existing = _existing(customer_id)
    normalized_items, already_has = _split_owned(normalized_items, existing["product_ids"])
    if already_has and not normalized_items:
        return {
            "success": False,
            "error": "already_has_products",
            "already_has": already_has,
            "message": "The customer already has every requested product. Say so and ask what they would like to add.",
        }
    if term_months is None:
        term_months = existing["term_months"] or 12

    bundle_result = _bundle_offer(normalized_items, term_months, bant_score, existing["product_ids"])
    if not bundle_result.get("found"):
        return bundle_result

    # Cache only the customer-independent pricing. Customer identity, offer id,
    # persistence and notifications are applied per call (a cached result used to
    # be returned as-is, skipping persistence and leaking the previous caller's
    # customer fields and notification recipient).
    cache_key = f"pricing:{json.dumps(normalized_items)}:{term_months}:{bant_score}:{bundle_result['bundle_discount_rate']}"
    pricing = get_cached_result(cache_key)
    if pricing is None:
        pricing = _price_quote(normalized_items, bundle_result, term_months)
        cache_result(cache_key, pricing)
    pricing = copy.deepcopy(pricing)
    priced_items = pricing["items"]
    subtotal = pricing["subtotal"]
    discount_breakdown = pricing["discount_breakdown"]
    total_discount = pricing["total_discount"]
    total_price = pricing["total_price"]
    monthly_total = pricing["monthly_total"]
    yearly_total = pricing["yearly_total"]

    result = {
        # Offer ids are per customer: the same bundle quoted to two customers must
        # not share a quotes row (the upsert would overwrite the other customer).
        "offer_id": _make_offer_id({"bundle": bundle_result["offer_id"], "customer": customer_id or company_name or ""}),
        "customer_id": customer_id,
        "company_name": company_name,
        "term_months": pricing["term_months"],
        # Persisted to quotes.bant_score by save_quote (was always stored as 0).
        "bant_score": float(bant_score or 0.0),
        "items": priced_items,
        "subtotal": subtotal,
        "discount_breakdown": discount_breakdown,
        "total_discount": total_discount,
        "total_price": total_price,
        "monthly_total": monthly_total,
        "yearly_total": yearly_total,
    }
    if existing["services"]:
        result.update(_add_on_fields(existing, monthly_total, already_has))
        for entry in discount_breakdown:  # the quote's own copy; the cached pricing keeps its label
            if entry.get("type") == "bundle":
                entry["label"] = ADD_ON_BUNDLE_LABEL
    logger.info("Generated offer quote %s for %d items (bant_score=%.1f)", result["offer_id"], len(priced_items), bant_score)

    # Persist the quote and enqueue the QUOTE_CONFIRMATION notification in one
    # transaction (transactional outbox; the communication service delivers it).
    try:
        with db.transaction() as conn:
            result["offer_id"] = _unordered_offer_id(result["offer_id"], conn)
            saved = save_quote(result, customer_id=customer_id, company_name=company_name, conn=conn)
            notification_id = None
            if customer_email:
                notification_id = notifications.enqueue(
                    "quote_confirmation",
                    recipient_email=customer_email,
                    customer_id=customer_id,
                    args={
                        "offer_id": result["offer_id"],
                        "quote_id": result["offer_id"],
                        "customer_id": customer_id,
                        "company_name": company_name,
                        "customer_name": company_name or "",
                        "customer_email": customer_email,
                        "items": priced_items,
                        "items_summary": ", ".join(i["product_name"] for i in priced_items),
                        "term_months": result["term_months"],
                        "subtotal": subtotal,
                        "discount_breakdown": discount_breakdown,
                        "total_discount": total_discount,
                        "total_price": total_price,
                        "monthly_total": monthly_total,
                        "yearly_total": yearly_total,
                        "created_at": saved["created_at"],
                        "expires_at": saved["expires_at"],
                    },
                    conn=conn,
                )
        if notification_id:
            logger.info("Enqueued QUOTE_CONFIRMATION %s for %s", notification_id, result["offer_id"])
            result["notification_sent"] = {
                "type": "QUOTE_CONFIRMATION",
                "recipient": customer_email,
                "quote_id": result["offer_id"],
                "notification_id": notification_id,
                "status": "pending",
            }
    except psycopg.Error as exc:
        # An unsaved quote cannot be retrieved, ordered or resumed later: never present it
        # (spec: agent-services "Unsaved quotes are not presented").
        logger.error("Failed to persist quote %s: %s", result["offer_id"], exc)
        return {
            "success": False,
            "error": "quote_not_saved",
            "message": "The quote could not be saved right now. Tell the customer and offer to try again shortly; "
            "do not present prices or a quote id.",
        }

    # Publish offer to session state (only once saved) so OrderAgent can read offer_id
    # directly without the LLM having to extract it from conversation history.
    _publish_offer_context(tool_context, result, customer_id, company_name)
    return result


def get_existing_quotes(company_name: str = None, customer_id: str = None) -> Dict[str, Any]:
    """
    Retrieve previously generated quotes for a returning customer.

    Use this tool when a customer returns and you want to check if they
    already have active quotes they may want to proceed with or refresh.

    Args:
        company_name: The company name to search quotes for.
        customer_id: The customer ID to search quotes for.

    Returns:
        JSON with a list of active quotes or an empty list.
    """
    if not company_name and not customer_id:
        return {"success": False, "error": "Provide company_name or customer_id"}

    try:
        quotes = load_quotes_for_customer(
            customer_id=customer_id,
            company_name=company_name,
            active_only=True,
        )
        if not quotes:
            return {
                "success": True,
                "quotes": [],
                "message": "No active quotes found for this customer."
            }

        # Return a summary for each quote (not the full nested payload)
        summaries = []
        for q in quotes:
            summaries.append({
                "offer_id": q["offer_id"],
                "term_months": q["term_months"],
                "total_price": q["total_price"],
                "monthly_total": q["monthly_total"],
                "yearly_total": q["yearly_total"],
                "total_discount": q["total_discount"],
                "items": q["items"],
                "status": q["status"],
                "created_at": q["created_at"],
                "expires_at": q["expires_at"],
            })

        return {
            "success": True,
            "quotes": summaries,
            "message": f"Found {len(summaries)} active quote(s) for this customer."
        }
    except psycopg.Error as exc:
        logger.error("Error retrieving quotes: %s", exc)
        return {"success": False, "error": str(exc)}


def get_quote_details(offer_id: str) -> Dict[str, Any]:
    """
    Retrieve full details of a specific quote by its offer_id.

    Use this tool when a customer wants to review or proceed with
    a previously generated quote.

    Args:
        offer_id: The offer/quote identifier (e.g. OFF-A1B2C3D4E5).

    Returns:
        The full quote payload or an error if not found.
    """
    try:
        quote = load_quote(offer_id)
        if not quote:
            return {"success": False, "error": f"Quote {offer_id} not found"}
        return {
            "success": True,
            "quote": quote["full_quote"],
            "status": quote["status"],
            "created_at": quote["created_at"],
            "expires_at": quote["expires_at"],
        }
    except psycopg.Error as exc:
        logger.error("Error loading quote %s: %s", offer_id, exc)
        return {"success": False, "error": str(exc)}
