"""``sales_journey``: the ADK 2.x orchestration Workflow graph.

Custom template workflow (ADK 2.0 style: a graph ``Workflow`` of function nodes,
an LlmAgent router node, remote A2A agent nodes, and a custom ``Node`` subclass
for deterministic handoffs)::

    START -> prepare_turn --fast--> dispatch
                          --llm---> route_intent -> dispatch
    dispatch --<agent>--> <agent node> -> handoff_policy
    handoff_policy --serviceability|order|fulfillment|payment|product|offer agent--> <agent node>   (<= 3 hops)
    handoff_policy --end--> finish_turn

``dispatch`` sends product/offer/order turns to discovery while no service location
is known and records ``pending_request``; the request resumes after a serviceable
coverage check. A request to remove an existing service skips that gate; before the
customer is identified it waits in ``pending_request`` (``kind: service_removal``) and
resumes with order_agent once discovery has found the customer.

State written here (session scope unless noted):
    turn_user_message, handoff_hops, last_agent, last_reply, transcript, pending_request,
    appointment_confirmed_order, order_created_order, order_waiting_for_contact, registration_waiting_for_contact, payment_completed_order (set by ContextBridgePlugin),
    offer_context (when the customer names one of their active quotes),
    user:customer_id, user:company_name (user scope, visible to later sessions)
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from typing import Any, AsyncGenerator, Mapping, Optional

from google.adk import Agent, Context, Event, Workflow
from google.adk.agents import BaseAgent
from google.adk.workflow import Node
from google.genai import types
from pydantic import BaseModel, Field

from sales_common.a2a_client import OUTBOUND_MESSAGE_KEY
from sales_common.config import generate_config
from sales_common.repositories.quotes import OFFER_ID_RE, load_offer_context

from .prompts import ROUTER_INSTRUCTION
from .registry import AGENT_NAMES, AGENTS, FALLBACK_AGENT, GREETING_AGENT

logger = logging.getLogger("superagent.workflow")

MAX_HANDOFF_HOPS = 3
MAX_TRANSCRIPT_CHARS = 2000
MAX_REPLY_EXCERPT = 400
MAX_MEMORIES = 5
PAYMENT_DONE_STATUSES = {"completed", "approved", "captured"}


def payment_done_for(state: Mapping[str, Any], order_id: Any) -> bool:
    """True when ``payment_context`` holds a completed payment for ``order_id``.

    A payment for an earlier order of the session does not count, so every new order
    gets the payment step (spec: conversation-orchestration, payment handoff follows each order).
    """
    payment = state.get("payment_context") or {}
    if str(payment.get("status") or "").lower() not in PAYMENT_DONE_STATUSES:
        return False
    paid_order = payment.get("order_id")
    return not paid_order or not order_id or paid_order == order_id
PAYABLE_ORDER_STATUSES = {None, "", "pending_payment", "draft"}

#: Agents whose answers depend on the service location (spec: conversation-orchestration,
#: location before plans, prices and orders).
LOCATION_GATED_AGENTS = frozenset({"product_agent", "offer_management_agent", "order_agent"})
#: Agents a pending request can resume with after the coverage check.
RESUMABLE_AGENTS = LOCATION_GATED_AGENTS
PENDING_KEY = "pending_request"
_ZIP_RE = re.compile(r"\b\d{5}(?:-\d{4})?\b")
#: A knowledge question: what a service is, how it works, how two compare.
_KNOWLEDGE_RE = re.compile(
    r"^\s*(?:(?:can|could) you\s+)?(?:what(?:'s| is| are| does| do)\b|how (?:does|do|is|are)\b|explain\b|"
    r"tell me (?:what|how)\b|define\b|meaning of\b|(?:what'?s? (?:is )?)?the difference between\b|"
    r"difference between\b|is (?:there a )?difference\b)",
    re.IGNORECASE,
)
#: A specific plan: a product id (FIB-5G) or a plan name (Fiber 5 Gbps, UCaaS, SD-WAN Enterprise).
_PLAN_RE = re.compile(
    r"\b(?:FIB|COAX|VOICE|SDWAN|MOB)-[A-Z0-9]+\b|\b\d+(?:\.\d+)?\s?(?:gbps|mbps|gig|g|m)\b|\bucaas\b|"
    r"\bvoice\s+(?:basic|standard|enterprise)\b|\bsd[\s-]?wan\s+(?:essentials|professional|pro|enterprise)\b|"
    r"\bmobile\s+(?:basic|unlimited|premium)\b|\bunified communications\b",
    re.IGNORECASE,
)
#: Words that ask for what is sold at an address (plans, prices, availability).
_LOCAL_OFFER_RE = re.compile(
    r"\b(?:plans?|price[sd]?|pricing|cost[s]?|how much|offers?|offering|options?|packages?|bundles?|"
    r"quotes?|availab\w*|sell|buy|order|deals?|promotions?|tiers?|speeds? (?:do|can) (?:you|i)|"
    r"(?:do|can) (?:you|i) (?:get|have)|in my area|near me|my (?:address|office|location|business))\b",
    re.IGNORECASE,
)

LOCATION_NOTE = (
    "[Gateway note: plans, prices and availability depend on the service location, and this customer "
    "has not given one yet. Do not answer the request above yet. In one short message, say that plans "
    "and pricing vary by location and ask for their business name, the service address (street, city, "
    "state, ZIP) and their contact name, email and phone. Their request is answered automatically once "
    "the address is checked.]"
)

#: A request to remove one of the customer's own services ("remove my SD-WAN service",
#: "disconnect our voice lines"); not an order, cart, quote, appointment or payment.
_REMOVAL_RE = re.compile(
    r"\b(?:remove|disconnect|terminate|cancel|discontinue|drop|end|stop|get rid of)\b"
    r"(?:\s+[\w-]+){0,3}?\s+(?:my|our)\s+"
    r"(?!(?:[\w-]+\s+){0,2}?(?:order|orders|cart|quote|quotes|appointment|installation|install|payment|"
    r"payments|card)\b)[\w-]+",
    re.IGNORECASE,
)
REMOVAL_KIND = "service_removal"

REMOVAL_NOTE = (
    "[Gateway note: the customer wants to change a service they already have, but we do not know which "
    "business they are yet. Do not answer the request above yet. In one short message, ask for their "
    "business name and the service address on their account so you can find it. Their request is "
    "answered automatically once their account is found.]"
)

_GREETINGS = frozenset(
    {
        "hi", "hello", "hey", "howdy", "greetings", "hiya", "yo",
        "good morning", "good afternoon", "good evening", "good day",
        "hi there", "hello there", "hey there",
    }
)


class RouteDecision(BaseModel):
    """Structured output of the ``route_intent`` router node."""

    target: str = Field(description="Exactly one agent name from the agent list")
    reason: str = Field(default="", description="Short reason for the choice")


# ---------------------------------------------------------------------------
# Pure helpers (unit-tested without an LLM)
# ---------------------------------------------------------------------------


def is_pure_greeting(message: str) -> bool:
    if message.strip().startswith("[GREETING]"):
        return True
    cleaned = re.sub(r"[!.,?\s]+$", "", message.lower().strip())
    return cleaned in _GREETINGS


ACK_KEY = "returning_acknowledged_customer"


def unacknowledged_returning_customer(state: Mapping[str, Any]) -> Optional[str]:
    """customer_id of a CRM customer identified this session but not yet acknowledged, else None.

    In that turn discovery welcomes them back and asks how to continue, so the
    automatic serviceability handoff is skipped (spec: conversation-orchestration).
    """
    customer_id = (state.get("customer_context") or {}).get("customer_id")
    returning = state.get("returning_customer_context") or {}
    if customer_id and returning.get("customer_id") == customer_id and state.get(ACK_KEY) != customer_id:
        return customer_id
    return None


def journey_flags(state: Mapping[str, Any]) -> dict[str, Any]:
    customer = state.get("customer_context") or {}
    svc = state.get("serviceability_context") or {}
    offer = state.get("offer_context") or {}
    order = state.get("order_context") or {}
    payment = state.get("payment_context") or {}
    returning = state.get("returning_customer_context") or {}
    return {
        "customer_identified": bool(customer.get("customer_id")),
        "returning_customer_status": returning.get("status")
        if returning.get("customer_id") and returning.get("customer_id") == customer.get("customer_id")
        else None,
        "serviceability_checked": bool(svc),
        "serviceable": svc.get("is_serviceable"),
        "quote_ready": bool(offer.get("offer_id")),
        "order_created": bool(order.get("order_id")),
        "order_status": order.get("status"),
        "payment_status": payment.get("status")
        if not payment.get("order_id") or payment.get("order_id") == order.get("order_id")
        else None,
        "installation_scheduled": bool(state.get("appointment_confirmed_order"))
        or bool(state.get("installation_scheduled_order")),
    }


def is_general_product_question(message: str) -> bool:
    """True for a product knowledge question whose answer is the same everywhere.

    "What is SD-WAN?" or "How does UCaaS work?" skip the location gate; anything
    naming plans, prices, offers, options or availability does not (spec:
    conversation-orchestration, location before plans, prices and orders).
    """
    text = (message or "").strip()
    return bool(text) and bool(_KNOWLEDGE_RE.match(text)) and not _LOCAL_OFFER_RE.search(text)


def names_a_plan(message: str) -> bool:
    """True when the message names a specific plan (product id or plan name)."""
    return bool(_PLAN_RE.search(message or ""))


def is_service_removal_request(message: str) -> bool:
    """True when the customer asks to remove one of their own services (spec: conversation-orchestration,
    removal requests reach the order agent). "cancel my order" or "remove from my cart" is not one."""
    return bool(_REMOVAL_RE.search(message or ""))


def location_known(state: Mapping[str, Any]) -> bool:
    """True when the session knows where the customer wants service."""
    if state.get("serviceability_context"):
        return True
    address = (state.get("customer_context") or {}).get("address") or {}
    return bool(str(address.get("zip_code") or "").strip()) if isinstance(address, Mapping) else False


def _checked_zip(state: Mapping[str, Any]) -> str:
    svc = state.get("serviceability_context") or {}
    address = svc.get("service_address") if isinstance(svc.get("service_address"), Mapping) else {}
    return str(address.get("zip_code") or "").strip()


def coverage_summary(svc: Mapping[str, Any]) -> str:
    """One line describing a stored coverage result, for handoff messages and notes."""
    address = svc.get("service_address") if isinstance(svc.get("service_address"), Mapping) else {}
    where = ", ".join(
        str(p) for p in (address.get("street"), address.get("city"),
                         f"{address.get('state') or ''} {address.get('zip_code') or ''}".strip()) if p
    ) or "the customer's address"
    if not svc.get("is_serviceable"):
        return f"{where} is not serviceable"
    parts = [f"{where} is serviceable"]
    if svc.get("infrastructure_type"):
        parts.append(f"network {svc['infrastructure_type']}")
    if svc.get("max_speed_mbps"):
        parts.append(f"up to {svc['max_speed_mbps']} Mbps")
    products = [str(p) for p in svc.get("available_products") or []]
    if products:
        parts.append("internet plans sold there: " + ", ".join(products))
    return "; ".join(parts)


def stored_coverage_note(state: Mapping[str, Any], message: str) -> Optional[str]:
    """Note for serviceability_agent when the customer's address was already checked.

    ``None`` when nothing was checked, the check was for another ZIP than the
    customer's, or the message names a different ZIP (spec: checked addresses are
    not re-checked).
    """
    svc = state.get("serviceability_context") or {}
    checked = _checked_zip(state)
    if not svc or not checked:
        return None
    customer_zip = str(((state.get("customer_context") or {}).get("address") or {}).get("zip_code") or "").strip()
    if customer_zip and customer_zip != checked:
        return None
    if any(z[:5] != checked for z in _ZIP_RE.findall(message or "")):
        return None
    return (
        f"[Gateway note: coverage was already checked this session: {coverage_summary(svc)}. "
        "Answer from this result and do not call your tools again unless the customer gives a different address.]"
    )


def append_transcript(transcript: str, speaker: str, text: str) -> str:
    line = f"{speaker}: {' '.join((text or '').split())}"
    combined = f"{transcript}\n{line}" if transcript else line
    return combined[-MAX_TRANSCRIPT_CHARS:]


def normalize_target(raw: Any) -> str:
    """Validate a router decision; unknown targets fall back to ``faq_agent``."""
    target = raw.get("target") if isinstance(raw, Mapping) else getattr(raw, "target", raw)
    target = str(target or "").strip()
    if target in AGENT_NAMES:
        return target
    logger.warning("Router returned unknown agent %r; falling back to %s", target, FALLBACK_AGENT)
    return FALLBACK_AGENT


@dataclass(frozen=True)
class Handoff:
    target: str
    message: str
    clear_keys: tuple[str, ...] = ()


def _resume_pending(state: Mapping[str, Any]) -> Optional[Handoff]:
    """Handoff to the agent a ``pending_request`` waited for, once the address is serviceable.

    A quote or order request that names no plan goes to product_agent (the plan picker) instead.
    """
    pending = state.get(PENDING_KEY)
    svc = state.get("serviceability_context") or {}
    if not isinstance(pending, Mapping) or pending.get("target") not in RESUMABLE_AGENTS or not svc.get("is_serviceable"):
        return None
    if pending.get("kind") == REMOVAL_KIND:
        return None  # waits for the customer, not for a location (_resume_removal)
    request = pending.get("message") or ""
    if pending["target"] in {"offer_management_agent", "order_agent"} and not names_a_plan(request):
        # No plan named: show the plans to choose from rather than quoting one the customer did not pick.
        return Handoff(
            target="product_agent",
            message=(
                f"The customer asked earlier: \"{request}\". Their service address is now checked: "
                f"{coverage_summary(svc)}. They have not chosen any plans yet: list the plans available at "
                "this address so they can pick what to quote."
            ),
            clear_keys=(PENDING_KEY,),
        )
    return Handoff(
        target=pending["target"],
        message=(
            f"The customer asked earlier: \"{pending.get('message') or ''}\". Their service address is now "
            f"checked: {coverage_summary(svc)}. Answer that request now, for this address."
        ),
        clear_keys=(PENDING_KEY,),
    )


def _resume_removal(state: Mapping[str, Any]) -> Optional[Handoff]:
    """Handoff to order_agent for a removal request that waited for the customer to be identified."""
    pending = state.get(PENDING_KEY)
    customer = state.get("customer_context") or {}
    if not isinstance(pending, Mapping) or pending.get("kind") != REMOVAL_KIND or not customer.get("customer_id"):
        return None
    company = customer.get("company_name") or "the customer"
    return Handoff(
        target=pending.get("target") or "order_agent",
        message=(
            f"The customer asked earlier: \"{pending.get('message') or ''}\". They are now identified as "
            f"{company} ({customer['customer_id']}). Answer that request now: call get_service_removal_terms."
        ),
        clear_keys=(PENDING_KEY,),
    )


def evaluate_handoff(state: Mapping[str, Any], last_agent: str, hops: int) -> Optional[Handoff]:
    """Deterministic handoff rules (see spec conversation-orchestration)."""
    if hops >= MAX_HANDOFF_HOPS:
        return None

    if last_agent == "discovery_agent" and state.get("order_waiting_for_contact"):
        contact = (state.get("customer_context") or {}).get("contact") or {}
        if contact.get("email"):
            return Handoff(
                target="order_agent",
                message=(
                    f"The customer's contact details are now on file (email {contact['email']}). "
                    "Create the order from the cart now with create_order."
                ),
                clear_keys=("order_waiting_for_contact",),
            )

    if last_agent == "discovery_agent":
        # A removal request needs the customer, not a coverage check.
        removal = _resume_removal(state)
        if removal:
            return removal

    if last_agent == "discovery_agent" and not unacknowledged_returning_customer(state):
        customer = state.get("customer_context") or {}
        waiting = bool(state.get("registration_waiting_for_contact"))
        if waiting and not ((customer.get("contact") or {}).get("email")):
            # New registration: the contact card comes first, then the coverage check.
            return None
        address = customer.get("address") or {}
        zip_code = str(address.get("zip_code") or "").strip()
        svc = state.get("serviceability_context") or {}
        checked_zip = str((svc.get("service_address") or {}).get("zip_code") or "").strip() if isinstance(
            svc.get("service_address"), Mapping
        ) else ""
        if customer.get("customer_id") and zip_code and (not svc or (checked_zip and checked_zip != zip_code)):
            payload = {k: address.get(k) for k in ("street", "city", "state", "zip_code")}
            return Handoff(
                target="serviceability_agent",
                message="Check service availability for this address: " + json.dumps(payload),
                clear_keys=("registration_waiting_for_contact",) if waiting else (),
            )

    if last_agent == "serviceability_agent" or (
        last_agent == "discovery_agent" and not unacknowledged_returning_customer(state)
    ):
        # Coverage just checked, or discovery identified a customer whose address was
        # already checked (reused result): resume the request that waited for a location.
        resume = _resume_pending(state)
        if resume:
            return resume

    if last_agent == "order_agent":
        order_id = state.get("order_created_order")
        order = state.get("order_context") or {}
        installation = order.get("installation") if isinstance(order.get("installation"), Mapping) else {}
        already_scheduled = installation.get("status") == "scheduled" or (
            order_id and state.get("installation_scheduled_order") == order_id
        )
        if order_id and not already_scheduled and order.get("status") in PAYABLE_ORDER_STATUSES:
            where = order.get("service_address") or "the service address"
            what = order.get("service_type") or "the service"
            return Handoff(
                target="service_fulfillment_agent",
                message=(
                    f"Order {order_id} was just created for {what} at {where}. Call check_availability now "
                    "and ask the customer to pick one of the installation times shown."
                ),
                clear_keys=("order_created_order",),
            )

    if last_agent == "service_fulfillment_agent":
        order_id = state.get("appointment_confirmed_order")
        order = state.get("order_context") or {}
        if (
            order_id
            and not payment_done_for(state, order_id)
            and order.get("status") in PAYABLE_ORDER_STATUSES
        ):
            amount = order.get("total_amount")
            total = f"${float(amount):,.2f}" if isinstance(amount, (int, float)) else "the order total"
            return Handoff(
                target="payment_agent",
                message=(
                    f"Installation is scheduled for order {order_id}; total {total}. "
                    "Start payment: call get_payment_methods so the secure payment form is shown."
                ),
                clear_keys=("appointment_confirmed_order",),
            )

    if last_agent == "payment_agent" and state.get("payment_completed_order"):
        order_id = state["payment_completed_order"]
        order = state.get("order_context") or {}
        installation = order.get("installation") if isinstance(order.get("installation"), Mapping) else {}
        if installation.get("status") == "scheduled":
            return Handoff(
                target="service_fulfillment_agent",
                message=(
                    f"Payment is complete for order {order_id}. Provision the equipment and dispatch the "
                    "technician for the scheduled installation now (provision_equipment, then "
                    "dispatch_technician). Do not activate the service yet."
                ),
                clear_keys=("payment_completed_order",),
            )
    return None


# ---------------------------------------------------------------------------
# Workflow nodes
# ---------------------------------------------------------------------------


def _load_offer(offer_id: str, customer_id: str) -> Optional[dict]:
    """``offer_context`` for an active quote of the customer (patched in tests)."""
    return load_offer_context(offer_id, customer_id)


async def _selected_offer(state: Mapping[str, Any], message: str) -> Optional[dict]:
    """The quote the customer names, when it is not already ``offer_context`` (spec: generative-ui).

    Quote cards' buttons say "I'll take quote OFF-…"; several quotes can be on
    screen, and order_agent builds the cart from ``offer_context``.
    """
    match = OFFER_ID_RE.search(message or "")
    if not match:
        return None
    offer_id = match.group(0)
    current = (state.get("offer_context") or {}).get("offer_id")
    customer_id = (state.get("customer_context") or {}).get("customer_id") or state.get("user:customer_id")
    if offer_id == current or not customer_id:
        return None
    try:
        return await asyncio.to_thread(_load_offer, offer_id, customer_id)
    except Exception as exc:  # the turn still routes; the agent will look the quote up itself
        logger.warning("Could not load quote %s: %s", offer_id, type(exc).__name__)
        return None


async def prepare_turn(ctx: Context, node_input: str):
    """Record the user turn, recall memories, and build the router input."""
    message = (node_input or "").strip()
    transcript = append_transcript(ctx.state.get("transcript", ""), "user", message)
    state = {"turn_user_message": message, "handoff_hops": 0, "transcript": transcript}

    if is_pure_greeting(message):
        return Event(output={"target": GREETING_AGENT, "reason": "greeting"}, route="fast", state=state)

    memories: list[str] = []
    try:
        found = await ctx.search_memory(message)
        for entry in (found.memories or [])[:MAX_MEMORIES]:
            texts = [p.text for p in (entry.content.parts or []) if p.text] if entry.content else []
            if texts:
                memories.append(" ".join(texts)[:300])
    except ValueError:
        pass  # no memory service configured
    except Exception as exc:  # memory is best-effort context; never block the turn
        logger.warning("Memory search failed: %s", type(exc).__name__)

    selected = await _selected_offer(ctx.state, message)
    if selected:
        logger.info("Customer chose quote %s", selected["offer_id"])
        state["offer_context"] = selected

    router_input = {
        "message": message,
        "last_agent": ctx.state.get("last_agent"),
        "last_reply": (ctx.state.get("last_reply") or "")[-MAX_REPLY_EXCERPT:],
        "journey": journey_flags(ctx.state),
        "company_name": ctx.state.get("user:company_name")
        or (ctx.state.get("customer_context") or {}).get("company_name")
        or "",
        "memories": memories,
    }
    return Event(output=router_input, route="llm", state=state)


def gate_dispatch(state: Mapping[str, Any], target: str, message: str) -> tuple[str, str, dict[str, Any]]:
    """Apply the location gate and the stored-coverage note (spec: conversation-orchestration).

    Returns ``(target, outbound message, extra state)``. Plans, prices and orders
    wait for a location: those turns go to discovery with a note, and the request
    is kept as ``pending_request`` to resume after the coverage check. General
    product questions (``is_general_product_question``) go straight to product_agent.
    """
    if target == "order_agent" and is_service_removal_request(message):
        # Removing an existing service needs the customer's account, not a service location.
        if not (state.get("customer_context") or {}).get("customer_id"):
            logger.info("Removal request before the customer is identified: discovery first")
            return (
                "discovery_agent",
                f"{message}\n\n{REMOVAL_NOTE}",
                {PENDING_KEY: {"target": target, "message": message, "kind": REMOVAL_KIND}},
            )
        return target, message, ({PENDING_KEY: None} if state.get(PENDING_KEY) else {})
    if target in LOCATION_GATED_AGENTS and not location_known(state):
        if target == "product_agent" and is_general_product_question(message):
            return target, message, {}  # same answer everywhere; any pending request stays
        logger.info("No service location yet: %s request goes to discovery first", target)
        return (
            "discovery_agent",
            f"{message}\n\n{LOCATION_NOTE}",
            {PENDING_KEY: {"target": target, "message": message}},
        )
    if target in LOCATION_GATED_AGENTS and state.get(PENDING_KEY):
        return target, message, {PENDING_KEY: None}  # the customer moved on; nothing left to resume
    if target == "serviceability_agent":
        note = stored_coverage_note(state, message)
        if note:
            return target, f"{message}\n\n{note}", {}
    return target, message, {}


def dispatch(ctx: Context, node_input: Any):
    """Validate the routing decision and send the user's message to that agent."""
    routed = normalize_target(node_input)
    message = ctx.state.get("turn_user_message", "")
    target, outbound, extra = gate_dispatch(ctx.state, routed, message)
    logger.info("Routing turn to %s", target)
    return Event(output=message, route=target, state={"last_agent": target, OUTBOUND_MESSAGE_KEY: outbound, **extra})


class HandoffPolicyNode(Node):
    """Custom workflow node: deterministic same-turn handoffs between agents."""

    async def run_node_impl(self, *, ctx: Context, node_input: Any) -> AsyncGenerator[Any, None]:
        reply = node_input if isinstance(node_input, str) else json.dumps(node_input, default=str)
        last_agent = ctx.state.get("last_agent") or ""
        hops = int(ctx.state.get("handoff_hops") or 0)
        transcript = append_transcript(ctx.state.get("transcript", ""), last_agent or "agent", reply)
        state: dict[str, Any] = {"last_reply": reply[-2000:], "transcript": transcript}

        handoff = evaluate_handoff(ctx.state, last_agent, hops)
        if last_agent == "discovery_agent":
            returning_id = unacknowledged_returning_customer(ctx.state)
            if returning_id:
                logger.info("Returning customer %s acknowledged; serviceability handoff deferred", returning_id)
                state[ACK_KEY] = returning_id
        svc = ctx.state.get("serviceability_context") or {}
        if (
            handoff is None and last_agent == "serviceability_agent" and ctx.state.get(PENDING_KEY)
            and svc and not svc.get("is_serviceable")
        ):
            state[PENDING_KEY] = None  # the reply explains the result; nothing to resume
        if handoff is None:
            yield Event(output=reply, route="end", state=state)
            return
        logger.info("Handoff %s -> %s (hop %d)", last_agent, handoff.target, hops + 1)
        state.update(
            {"last_agent": handoff.target, "handoff_hops": hops + 1, OUTBOUND_MESSAGE_KEY: handoff.message}
        )
        for key in handoff.clear_keys:
            state[key] = None
        if handoff.target == "payment_agent":
            state["installation_scheduled_order"] = ctx.state.get("appointment_confirmed_order")
        yield Event(output=handoff.message, route=handoff.target, state=state)


def finish_turn(ctx: Context, node_input: Any):
    """Persist user-scoped profile keys for returning sessions."""
    customer = ctx.state.get("customer_context") or {}
    state: dict[str, Any] = {}
    if customer.get("customer_id"):
        state["user:customer_id"] = customer["customer_id"]
    if customer.get("company_name"):
        state["user:company_name"] = customer["company_name"]
    return Event(output=node_input, state=state)


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------


def build_router(model) -> Agent:
    # Thinking tokens count toward max_output_tokens. Gemini 3 thinks by default and
    # used ~250-700 tokens per routing call, truncating the JSON; routing needs none.
    config = generate_config(temperature=0.0, max_output_tokens=1024)
    if isinstance(model, str) and model.startswith("gemini-3"):
        config.thinking_config = types.ThinkingConfig(thinking_level=types.ThinkingLevel.MINIMAL)
    return Agent(
        name="route_intent",
        model=model,
        description="Classifies the customer's intent and picks one specialist agent.",
        mode="single_turn",
        static_instruction=ROUTER_INSTRUCTION,
        include_contents="none",
        output_schema=RouteDecision,
        generate_content_config=config,
    )


def build_workflow(agents: Mapping[str, BaseAgent], router_model) -> Workflow:
    """Assemble ``sales_journey`` from the 10 domain agent nodes and a router model."""
    missing = AGENT_NAMES - set(agents)
    if missing:
        raise ValueError(f"Missing agent nodes: {sorted(missing)}")
    router = build_router(router_model)
    handoff = HandoffPolicyNode(name="handoff_policy")
    edges: list = [
        ("START", prepare_turn),
        (prepare_turn, {"fast": dispatch, "llm": router}),
        (router, dispatch),
        (dispatch, {spec.name: agents[spec.name] for spec in AGENTS}),
    ]
    edges.extend((agents[spec.name], handoff) for spec in AGENTS)
    edges.append(
        (
            handoff,
            {
                "serviceability_agent": agents["serviceability_agent"],
                "service_fulfillment_agent": agents["service_fulfillment_agent"],
                "order_agent": agents["order_agent"],
                "payment_agent": agents["payment_agent"],
                "product_agent": agents["product_agent"],
                "offer_management_agent": agents["offer_management_agent"],
                "end": finish_turn,
            },
        )
    )
    return Workflow(
        name="sales_journey",
        description="Routes each customer turn to one specialist agent with deterministic handoffs.",
        edges=edges,
    )
