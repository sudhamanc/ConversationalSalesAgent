"""Offer Management pricing tools (pure pricing + PostgreSQL persistence)."""

import json
import uuid
from types import SimpleNamespace

from offer_management.tools.pricing_tools import (
    find_best_bundle_offer,
    generate_offer_quote,
    get_existing_quotes,
    get_quote_details,
)


def _ctx(state=None):
    return SimpleNamespace(state=dict(state or {}))


def test_find_best_bundle_offer_success():
    result = find_best_bundle_offer(
        [
            {"product_id": "FIB-5G", "quantity": 1},
            {"product_id": "VOICE-STD", "quantity": 10},
        ],
        term_months=24,
    )
    assert result["found"] is True
    assert result["offer_id"].startswith("OFF-")
    assert result["bundle_discount_rate"] > 0
    assert result["term_discount_rate"] == 0.05


def test_generate_offer_quote_unknown_product():
    result = generate_offer_quote([{"product_id": "NOPE-1", "quantity": 1}])
    assert result["found"] is False
    assert result["error"] == "unknown_products"


def test_generate_offer_quote_persists_and_enqueues(pg):
    from sales_common import db

    cid = f"CUST-T-{uuid.uuid4().hex[:6]}"
    email = f"{cid.lower()}@example.com"
    ctx = _ctx()
    result = generate_offer_quote(
        json.dumps([{"product_id": "FIB-1G"}, {"product_id": "SDWAN-ESS", "quantity": 1}]),
        term_months=36,
        bant_score=80.0,
        customer_id=cid,
        company_name="Test Co",
        customer_email=email,
        tool_context=ctx,
    )
    assert result["offer_id"].startswith("OFF-")
    assert len(result["items"]) == 2
    for key in ("subtotal", "total_discount", "total_price", "monthly_total", "yearly_total",
                "discount_breakdown"):
        assert key in result
    assert {d["type"] for d in result["discount_breakdown"]} == {"bundle", "term", "bant"}

    offer_ctx = ctx.state["offer_context"]
    assert offer_ctx["offer_id"] == result["offer_id"]
    assert offer_ctx["customer_id"] == cid
    assert offer_ctx["total_price"] == result["total_price"]
    assert set(offer_ctx) == {"offer_id", "customer_id", "company_name", "items", "term_months",
                              "total_price", "monthly_total", "total_discount"}

    row = db.fetch_one("SELECT * FROM quotes WHERE offer_id = %s", (result["offer_id"],))
    assert row["customer_id"] == cid and row["status"] == "active"
    assert row["total_price"] == result["total_price"]

    sent = result["notification_sent"]
    assert sent["type"] == "QUOTE_CONFIRMATION" and sent["recipient"] == email
    notif = db.fetch_one("SELECT * FROM notifications WHERE notification_id = %s", (sent["notification_id"],))
    assert notif["status"] == "pending"
    assert notif["notification_type"] == "quote_confirmation"
    args = json.loads(notif["metadata_json"])["args"]
    assert args["offer_id"] == result["offer_id"]
    assert args["monthly_total"] == result["monthly_total"]
    assert len(args["items"]) == 2

    listed = get_existing_quotes(customer_id=cid)
    assert listed["success"] and listed["quotes"][0]["offer_id"] == result["offer_id"]
    details = get_quote_details(result["offer_id"])
    assert details["success"] and details["quote"]["total_price"] == result["total_price"]


def test_cache_hit_still_publishes_offer_context(pg):
    items = [{"product_id": "COAX-500M"}]
    first = generate_offer_quote(items, customer_id="CUST-A", company_name="A Co")
    ctx = _ctx()
    second = generate_offer_quote(items, customer_id="CUST-B", company_name="B Co", tool_context=ctx)
    assert second["offer_id"] != first["offer_id"]  # offer ids are per customer
    assert second["total_price"] == first["total_price"]  # pricing served from cache
    assert ctx.state["offer_context"]["offer_id"] == second["offer_id"]
    assert ctx.state["offer_context"]["customer_id"] == "CUST-B"


def test_no_email_no_notification(pg):
    result = generate_offer_quote([{"product_id": "MOB-UNL", "quantity": 3}], customer_id="CUST-NOEMAIL")
    assert "notification_sent" not in result


def test_quote_lookup_errors(pg):
    assert get_existing_quotes()["success"] is False
    assert get_quote_details("OFF-DOESNOTEXIST")["success"] is False


def test_same_bundle_for_two_customers_is_isolated(pg):
    """Regression: the quote cache ignored the customer, so a cache hit skipped
    persistence/notification and returned the previous caller's customer fields;
    offer ids were identical across customers so the upsert overwrote quotes."""
    from sales_common import db

    items = json.dumps([{"product_id": "FIB-1G", "quantity": 1}])
    a_id, b_id = f"CUST-A-{uuid.uuid4().hex[:6]}", f"CUST-B-{uuid.uuid4().hex[:6]}"
    ctx_a, ctx_b = _ctx(), _ctx()
    qa = generate_offer_quote(items, 12, 0.0, customer_id=a_id, company_name="A Co",
                              customer_email="a@example.com", tool_context=ctx_a)
    qb = generate_offer_quote(items, 12, 0.0, customer_id=b_id, company_name="B Co",
                              customer_email="b@example.com", tool_context=ctx_b)  # pricing cache hit

    assert qa["offer_id"] != qb["offer_id"]
    assert qb["customer_id"] == b_id and qb["company_name"] == "B Co"
    assert qa["total_price"] == qb["total_price"]
    assert qb["notification_sent"]["recipient"] == "b@example.com"
    assert ctx_b.state["offer_context"]["customer_id"] == b_id
    rows = {r["offer_id"]: r["customer_id"] for r in db.fetch_all(
        "SELECT offer_id, customer_id FROM quotes WHERE offer_id = ANY(%s)", ([qa["offer_id"], qb["offer_id"]],))}
    assert rows == {qa["offer_id"]: a_id, qb["offer_id"]: b_id}
    # Re-quoting the same customer is idempotent (same offer id, row updated in place).
    again = generate_offer_quote(items, 12, 0.0, customer_id=a_id, company_name="A Co", tool_context=_ctx())
    assert again["offer_id"] == qa["offer_id"]


def test_generate_offer_quote_persists_bant_score(pg):
    from sales_common import db

    cid = f"CUST-BANT-{uuid.uuid4().hex[:6]}"
    result = generate_offer_quote(
        json.dumps([{"product_id": "FIB-1G"}]), term_months=12, bant_score=72.5, customer_id=cid,
    )
    assert result["bant_score"] == 72.5
    row = db.fetch_one("SELECT bant_score FROM quotes WHERE offer_id = %s", (result["offer_id"],))
    assert row["bant_score"] == 72.5


def test_unsaved_quote_is_not_presented(monkeypatch):
    """Spec: agent-services "Unsaved quotes are not presented"."""
    import contextlib

    import psycopg

    from offer_management.tools import pricing_tools

    @contextlib.contextmanager
    def broken_transaction():
        raise psycopg.OperationalError("couldn't get a connection after 30.00 sec")
        yield  # pragma: no cover

    monkeypatch.setattr(pricing_tools.db, "transaction", broken_transaction)
    ctx = _ctx({"customer_context": {"customer_id": "CUST-X", "company_name": "X Inc"}})
    result = generate_offer_quote([{"product_id": "FIB-5G", "quantity": 1}], tool_context=ctx)
    assert result == {
        "success": False,
        "error": "quote_not_saved",
        "message": result["message"],
    }
    assert "offer_context" not in ctx.state


# --- add-on quotes for existing customers (spec: agent-services "Add-on quotes for existing customers") ---

import contextlib  # noqa: E402

from offer_management.tools import pricing_tools  # noqa: E402

_OWNED = {
    "services": [
        {"product_id": "FIB-1G", "product_name": "Business Fiber 1 Gbps", "quantity": 1, "monthly_price": 212.89,
         "order_id": "ORD-1", "order_status": "fulfilled"},
        {"product_id": "VOICE-STD", "product_name": "Business Voice Standard", "quantity": 1, "monthly_price": 20.52,
         "order_id": "ORD-1", "order_status": "fulfilled"},
        {"product_id": "VOICE-UCAAS", "product_name": "Unified Communications (UCaaS)", "quantity": 1,
         "monthly_price": 33.34, "order_id": "ORD-1", "order_status": "fulfilled"},
    ],
    "product_ids": ["FIB-1G", "VOICE-STD", "VOICE-UCAAS"],
    "monthly_total": 266.75,
    "term_months": 36,
    "order_ids": ["ORD-1"],
}


class _Conn:
    def __init__(self, status=None):
        self.status = status

    def execute(self, sql, params=None):
        status = self.status
        return SimpleNamespace(fetchone=lambda: {"status": status} if status else None)


def _offline(monkeypatch, owned, quote_status=None):
    saved = []
    conn = _Conn(quote_status)
    monkeypatch.setattr(pricing_tools, "existing_services", lambda cid, conn=None: owned if cid else
                        {"services": [], "product_ids": [], "monthly_total": 0.0, "term_months": None, "order_ids": []})
    monkeypatch.setattr(pricing_tools.db, "transaction", lambda: contextlib.nullcontext(conn))
    monkeypatch.setattr(pricing_tools, "save_quote", lambda payload, **kw: saved.append(payload) or
                        {"created_at": "2026-11-30T06:17:36", "expires_at": "2026-12-30T06:17:36"})
    monkeypatch.setattr(pricing_tools.notifications, "enqueue", lambda *a, **kw: "NTF-1")
    return saved


def test_add_on_quote_holds_only_the_new_plan(monkeypatch):
    saved = _offline(monkeypatch, _OWNED)
    ctx = _ctx()
    result = generate_offer_quote(
        json.dumps([{"product_id": "FIB-1G"}, {"product_id": "VOICE-STD"}, {"product_id": "SDWAN-PRO"}]),
        customer_id="CUST-1", company_name="Mouseboy Inc", customer_email="a@b.com", tool_context=ctx,
    )
    assert [i["product_id"] for i in result["items"]] == ["SDWAN-PRO"]
    assert result["already_has"] == ["FIB-1G", "VOICE-STD"]
    assert result["quote_type"] == "add_on"
    assert result["term_months"] == 36  # the existing term
    sdwan = result["items"][0]
    assert sdwan["discount_detail"]["bundle_discount"] == round(399.0 * 0.10, 2)  # owned internet + voice + SD-WAN
    assert result["existing_monthly_total"] == 266.75
    assert result["combined_monthly_total"] == round(266.75 + result["monthly_total"], 2)
    assert result["monthly_total"] == sdwan["final_price"]  # the quote charges only the add-on
    assert ctx.state["offer_context"]["quote_type"] == "add_on"
    assert saved and saved[0]["quote_type"] == "add_on"
    # Account-wide totals and the existing term for the add-on card (spec: agent-services).
    assert result["combined_yearly_total"] == round(result["combined_monthly_total"] * 12, 2)
    assert result["existing_term_months"] == 36
    assert ctx.state["offer_context"]["combined_yearly_total"] == result["combined_yearly_total"]
    bundle = [d for d in result["discount_breakdown"] if d["type"] == "bundle"]
    assert [d["label"] for d in bundle] == ["Bundle Discount (with your current services)"]


def test_new_customer_bundle_label_names_the_families(monkeypatch):
    _offline(monkeypatch, _OWNED)
    result = generate_offer_quote(json.dumps([{"product_id": "FIB-1G"}, {"product_id": "SDWAN-PRO"}]),
                                  company_name="New Co")
    labels = [d["label"] for d in result["discount_breakdown"] if d["type"] == "bundle"]
    assert labels and "current services" not in labels[0] and "Internet" in labels[0]
    assert "combined_yearly_total" not in result


def test_explicit_term_wins_over_existing(monkeypatch):
    _offline(monkeypatch, _OWNED)
    result = generate_offer_quote(json.dumps([{"product_id": "SDWAN-PRO"}]), term_months=12, customer_id="CUST-1")
    assert result["term_months"] == 12


def test_only_owned_plans_is_refused(monkeypatch):
    saved = _offline(monkeypatch, _OWNED)
    result = generate_offer_quote(json.dumps([{"product_id": "FIB-1G"}]), customer_id="CUST-1")
    assert result["error"] == "already_has_products" and result["already_has"] == ["FIB-1G"]
    assert saved == []


def test_new_customer_quote_is_unchanged(monkeypatch):
    _offline(monkeypatch, _OWNED)
    result = generate_offer_quote(json.dumps([{"product_id": "SDWAN-PRO"}]), company_name="New Co")
    assert "quote_type" not in result and result["term_months"] == 12
    assert result["items"][0]["discount_detail"]["bundle_discount"] == 0.0


def test_ordered_quote_id_is_not_reused(monkeypatch):
    _offline(monkeypatch, {**_OWNED, "services": [], "product_ids": []}, quote_status="ordered")
    first = generate_offer_quote(json.dumps([{"product_id": "SDWAN-PRO"}]), customer_id="CUST-2")
    bundle = pricing_tools._bundle_offer([{"product_id": "SDWAN-PRO"}], 12, 0.0)
    plain = pricing_tools._make_offer_id({"bundle": bundle["offer_id"], "customer": "CUST-2"})
    assert first["offer_id"] != plain and first["offer_id"].startswith("OFF-")


def test_owned_internet_gives_the_sd_wan_bundle_rate(monkeypatch):
    internet_only = {**_OWNED, "services": _OWNED["services"][:1], "product_ids": ["FIB-1G"], "monthly_total": 212.89}
    _offline(monkeypatch, internet_only)
    result = generate_offer_quote(json.dumps([{"product_id": "SDWAN-PRO"}]), customer_id="CUST-1")
    assert result["items"][0]["discount_detail"]["bundle_discount"] == round(399.0 * 0.07, 2)
