"""Removing an existing service (spec: agent-services "Removal terms for an existing service",
"Removal requests are recorded")."""

import asyncio
import contextlib
import uuid
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from google.adk import Runner
from google.adk.agents.run_config import RunConfig
from google.adk.sessions import InMemorySessionService
from google.genai import types

from sales_common.testing import ScriptLlm

from order_agent import build_agent, prompts
from order_agent.tools import service_change_tools as sct

TODAY = date(2026, 12, 2)
FIBER = {"product_id": "FIB-1G", "product_name": "Business Fiber 1 Gbps", "monthly_price": 212.89,
         "order_id": "ORD-1", "order_status": "fulfilled", "ordered_at": "2026-06-02T10:00:00", "term_months": 36}
SDWAN = {"product_id": "SDWAN-PRO", "product_name": "SD-WAN Professional", "monthly_price": 150.0,
         "order_id": "ORD-2", "order_status": "fulfilled", "ordered_at": "2026-06-02T10:00:00", "term_months": 36}
VOICE_STD = {"product_id": "VOICE-STD", "product_name": "Business Voice Standard", "monthly_price": 20.52,
             "order_id": "ORD-1", "order_status": "fulfilled", "ordered_at": "2026-06-02", "term_months": 36}
VOICE_ENT = {"product_id": "VOICE-ENT", "product_name": "Business Voice Enterprise", "monthly_price": 45.0,
             "order_id": "ORD-1", "order_status": "fulfilled", "ordered_at": "2026-06-02", "term_months": 36}
SERVICES = [FIBER, VOICE_STD, VOICE_ENT, SDWAN]


# --- pure helpers -------------------------------------------------------------


@pytest.mark.parametrize("query, expected", [
    ("SDWAN", ["SDWAN-PRO"]),
    ("my SD-WAN service", ["SDWAN-PRO"]),
    ("sd wan professional", ["SDWAN-PRO"]),
    ("SDWAN-PRO", ["SDWAN-PRO"]),
    ("fiber", ["FIB-1G"]),
    ("voice", ["VOICE-STD", "VOICE-ENT"]),
    ("voice enterprise", ["VOICE-ENT"]),
    ("mobile", []),
    ("my service", []),
])
def test_match_services(query, expected):
    assert [s["product_id"] for s in sct.match_services(SERVICES, query)] == expected


def test_order_id_narrows_the_match():
    other = {**SDWAN, "order_id": "ORD-9"}
    assert len(sct.match_services([SDWAN, other], "sdwan")) == 2
    assert sct.match_services([SDWAN, other], "sdwan", "ORD-9") == [other]


def test_active_service_terms():
    terms = sct.removal_terms(SDWAN, today=TODAY)
    assert terms["service_active"] is True
    assert terms["contract_start"] == "2026-06-02" and terms["contract_end"] == "2029-06-02"
    assert terms["months_remaining"] == 30
    assert terms["early_termination_fee"] == 2250.0  # 50% x $150 x 30


def test_partial_month_does_not_count_as_elapsed():
    terms = sct.removal_terms({**SDWAN, "ordered_at": "2026-06-03"}, today=TODAY)
    assert terms["months_remaining"] == 31


def test_contract_end_clamps_the_day():
    assert sct.removal_terms({**SDWAN, "ordered_at": "2026-01-31", "term_months": 1}, today=TODAY)[
        "contract_end"] == "2026-02-28"


def test_service_not_active_yet_has_no_fee():
    terms = sct.removal_terms({**SDWAN, "order_status": "pending_payment"}, today=TODAY)
    assert terms["service_active"] is False and terms["early_termination_fee"] == 0.0
    assert "no charge" in terms["fee_policy"]


def test_no_term_on_file_leaves_the_fee_open():
    terms = sct.removal_terms({**SDWAN, "term_months": None}, today=TODAY)
    assert terms["early_termination_fee"] is None and terms["months_remaining"] is None


def test_term_after_its_end_has_no_fee():
    terms = sct.removal_terms({**SDWAN, "ordered_at": "2020-01-01", "term_months": 12}, today=TODAY)
    assert terms["months_remaining"] == 0 and terms["early_termination_fee"] == 0.0


# --- tools, offline -------------------------------------------------------------


class FakeConn:
    """Answers the open-request lookup and the order email lookup; records inserts."""

    def __init__(self, open_request=None):
        self.open_request = open_request
        self.inserts = []

    def execute(self, sql, params=None):
        if sql.startswith("INSERT INTO service_change_requests"):
            self.inserts.append(params)
            return SimpleNamespace(fetchone=lambda: None)
        if "FROM service_change_requests" in sql:
            return SimpleNamespace(fetchone=lambda: self.open_request)
        if "FROM orders" in sql:
            return SimpleNamespace(fetchone=lambda: {"contact_email": "orders@example.com"})
        raise AssertionError(sql)


@pytest.fixture
def offline(monkeypatch):
    conn = FakeConn()
    enqueued = []
    monkeypatch.setattr(sct.db, "transaction", lambda: contextlib.nullcontext(conn))
    monkeypatch.setattr(sct, "existing_services",
                        lambda cid, conn=None: {"services": [dict(s) for s in SERVICES], "term_months": 36})
    monkeypatch.setattr(sct.notifications, "enqueue",
                        lambda *a, **kw: enqueued.append((a, kw)) or "NTF-1")
    return SimpleNamespace(conn=conn, enqueued=enqueued)


def _ctx(**customer):
    base = {"customer_id": "CUST-1", "company_name": "Mouseboy Inc", "contact": {"email": "ops@mouseboy.com"}}
    return SimpleNamespace(state={"customer_context": {**base, **customer}})


def test_terms_for_the_named_service(offline):
    result = sct.get_service_removal_terms("SDWAN", tool_context=_ctx())
    assert result["success"] is True
    assert result["service"]["product_id"] == "SDWAN-PRO"
    assert result["order_services"] == ["SD-WAN Professional"]
    assert result["request_types"] == ["disconnect", "retention_callback"]
    assert "open_request" not in result
    assert offline.conn.inserts == [] and offline.enqueued == []  # records nothing


def test_terms_errors(offline, monkeypatch):
    assert sct.get_service_removal_terms("SDWAN", tool_context=SimpleNamespace(state={}))["error"] == \
        "customer_not_identified"
    assert sct.get_service_removal_terms("voice", tool_context=_ctx())["error"] == "ambiguous_service"
    missing = sct.get_service_removal_terms("mobile", tool_context=_ctx())
    assert missing["error"] == "service_not_found"
    assert "SD-WAN Professional" in [s["product_name"] for s in missing["existing_services"]]
    monkeypatch.setattr(sct, "existing_services", lambda cid, conn=None: {"services": []})
    assert sct.get_service_removal_terms("SDWAN", tool_context=_ctx())["error"] == "no_existing_services"


def test_terms_report_an_open_request(offline):
    offline.conn.open_request = {"request_id": "SCR-OLD", "request_type": "disconnect", "status": "open"}
    result = sct.get_service_removal_terms("SDWAN", tool_context=_ctx())
    assert result["open_request"]["request_id"] == "SCR-OLD"


def test_disconnect_request_is_recorded_and_emailed(offline):
    result = sct.request_service_removal("my SD-WAN", "disconnect", tool_context=_ctx())
    assert result["success"] is True
    assert result["request_id"].startswith("SCR-") and result["status"] == "open"
    assert result["email_notification_id"] == "NTF-1" and result["contact_email"] == "ops@mouseboy.com"
    (params,) = offline.conn.inserts
    assert params[0] == result["request_id"] and params[1] == "CUST-1" and params[2] == "ORD-2"
    assert params[3:6] == ("SDWAN-PRO", "SD-WAN Professional", "disconnect")
    (args, kwargs), = offline.enqueued
    assert args == ("service_change_request",)
    assert kwargs["recipient_email"] == "ops@mouseboy.com" and kwargs["conn"] is offline.conn
    assert kwargs["args"]["request_id"] == result["request_id"]
    assert kwargs["args"]["early_termination_fee"] == result["early_termination_fee"]


def test_callback_request_falls_back_to_the_order_email(offline):
    result = sct.request_service_removal("SDWAN", "retention_callback", preferred_contact_time="mornings",
                                         tool_context=_ctx(contact={}))
    assert result["request_type"] == "retention_callback"
    assert result["contact_email"] == "orders@example.com"
    assert offline.conn.inserts[0][7] == "mornings"


def test_open_request_is_not_duplicated(offline):
    offline.conn.open_request = {"request_id": "SCR-OLD", "request_type": "disconnect", "status": "open",
                                 "contact_email": "ops@mouseboy.com"}
    result = sct.request_service_removal("SDWAN", "disconnect", tool_context=_ctx())
    assert result["already_requested"] is True and result["request_id"] == "SCR-OLD"
    assert offline.conn.inserts == [] and offline.enqueued == []


def test_unknown_request_type_is_refused(offline):
    assert sct.request_service_removal("SDWAN", "upgrade", tool_context=_ctx())["error"] == "invalid_request_type"


def test_prompt_never_hands_removal_off():
    text = prompts.ORDER_AGENT_INSTRUCTION
    assert "handled separately" not in text.replace('NEVER say removal or termination is "handled separately"', "")
    assert "get_service_removal_terms(service=" in text
    assert "request_service_removal(service, request_type)" in text
    assert "Would you like me to submit a disconnect request, or have our retention team call you first?" in text


def test_agent_calls_the_terms_tool_for_a_removal(offline):
    llm = ScriptLlm(
        steps=[
            {"call": "get_service_removal_terms", "args": {"service": "SDWAN"}},
            {"text": "Would you like me to submit a disconnect request, or have our retention team call you first?"},
        ],
        requests=[],
    )
    runner = Runner(app_name="t", agent=build_agent(model=llm), session_service=InMemorySessionService(),
                    auto_create_session=True)
    metadata = {"journey": {"context": {"customer_context": _ctx().state["customer_context"]}}}

    async def go():
        return [e async for e in runner.run_async(
            user_id="u", session_id="s",
            new_message=types.Content(role="user", parts=[types.Part(text="I would like to remove my SDWAN service.")]),
            run_config=RunConfig(custom_metadata={"a2a_metadata": metadata}),
        )]

    events = asyncio.run(go())
    responses = [p.function_response for e in events for p in (e.content.parts if e.content else [])
                 if p.function_response]
    assert responses[0].name == "get_service_removal_terms"
    assert responses[0].response["service"]["product_id"] == "SDWAN-PRO"


# --- database -------------------------------------------------------------------


def test_request_round_trip_in_postgres(pg):
    """Migration 007 applied: a request row and its outbox email are written together."""
    from sales_common import db

    customer_id = f"CUST-SCR-{uuid.uuid4().hex[:6].upper()}"
    offer_id = f"OFF-S{uuid.uuid4().hex[:9].upper()}"
    order_id = f"ORD-S{uuid.uuid4().hex[:9].upper()}"
    ordered = (date.today() - timedelta(days=40)).isoformat() + "T09:00:00"
    now = db.now_iso()
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO quotes (offer_id, customer_id, company_name, items_json, subtotal, total_price, monthly_total, "
            "yearly_total, full_quote_json, created_at, updated_at, expires_at, term_months, status) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'ordered')",
            (offer_id, customer_id, "Removal Co",
             '[{"product_id": "SDWAN-PRO", "product_name": "SD-WAN Professional", "quantity": 1, "final_price": 150.0}]',
             150.0, 150.0, 150.0, 1800.0, "{}", now, now, db.compute_expires_at(now, "quote"), 36),
        )
        conn.execute(
            "INSERT INTO orders (order_id, customer_name, customer_id, service_address, contact_phone, contact_email, "
            "offer_id, status, total_amount, created_at, updated_at) "
            "VALUES (%s,'Removal Co',%s,'1 Main St, Philadelphia PA 19103','n/a','removal@example.com',%s,"
            "'fulfilled',150.0,%s,%s)",
            (order_id, customer_id, offer_id, ordered, ordered),
        )
    ctx = SimpleNamespace(state={"customer_context": {"customer_id": customer_id, "company_name": "Removal Co"}})
    first = sct.request_service_removal("sdwan", "disconnect", tool_context=ctx)
    assert first["success"] is True and first["contact_email"] == "removal@example.com"
    assert first["months_remaining"] == 35
    again = sct.request_service_removal("sdwan", "disconnect", tool_context=ctx)
    assert again["already_requested"] is True and again["request_id"] == first["request_id"]
    row = db.fetch_one("SELECT status, order_id FROM service_change_requests WHERE request_id=%s",
                       (first["request_id"],))
    assert row == {"status": "open", "order_id": order_id}
    notes = db.fetch_one("SELECT COUNT(*) AS n FROM notifications WHERE customer_id=%s "
                         "AND notification_type='service_change_request'", (customer_id,))
    assert notes["n"] == 1
    with pytest.raises(Exception):
        with db.transaction() as conn:
            conn.execute(
                "INSERT INTO service_change_requests (request_id, customer_id, product_name, request_type, "
                "created_at, updated_at) VALUES ('SCR-BAD', %s, 'x', 'upgrade', %s, %s)",
                (customer_id, now, now),
            )
