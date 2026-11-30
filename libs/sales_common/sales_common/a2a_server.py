"""Expose an ADK agent as an A2A service with durable sessions and tasks.

Every agent service's ``server.py`` is::

    from sales_common.a2a_server import create_a2a_app
    from .agent import root_agent
    app = create_a2a_app(root_agent, app_name="order_agent")

Run with ``uvicorn order_agent.server:app --host 0.0.0.0 --port $PORT``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from typing import Callable, Optional, Sequence
from urllib.parse import urlsplit

import httpx

from google.adk import Runner
from google.adk.a2a.utils.agent_to_a2a import to_a2a
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.sessions import DatabaseSessionService
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from . import db
from .adk_app import build_app
from .config import require_env
from .logging import mask_url, setup_logging
from .plugins import ToolLoopGuardPlugin
from . import telemetry
from .auth import service_headers
from .telemetry import TelemetryFlushPlugin, TraceContextMiddleware, init_telemetry, shutdown_telemetry

logger = logging.getLogger("sales_common.a2a_server")


def _public_endpoint() -> tuple[str, int, str]:
    """Parse ``PUBLIC_URL`` into (host, port, protocol) for the agent card."""
    url = require_env("PUBLIC_URL")
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError(f"PUBLIC_URL must be an absolute http(s) URL, got {url!r}")
    port = parts.port or (443 if parts.scheme == "https" else 80)
    return parts.hostname, port, parts.scheme


_WARMUP_TIMEOUT_S = 90.0
_background: set[asyncio.Task] = set()


def mcp_dependency_warm_urls(environ: Optional[dict] = None) -> list[str]:
    """The MCP endpoint of every MCP dependency (``*_MCP_URL`` variables).

    A plain ``GET`` on the MCP endpoint is answered by the tool service itself (with a
    4xx: MCP wants a session), which is all a cold start needs. ``/healthz`` would
    not work on Cloud Run: its front end answers that path with 404 without
    reaching the container.
    """
    environ = os.environ if environ is None else environ
    urls: list[str] = []
    for key in sorted(environ):
        if not key.endswith("_MCP_URL") or not str(environ[key]).strip():
            continue
        url = str(environ[key]).strip()
        parts = urlsplit(url)
        if parts.scheme in {"http", "https"} and parts.netloc:
            if url not in urls:
                urls.append(url)
    return urls


async def warm_mcp_dependencies(urls: Sequence[str], *, transport: Optional[httpx.AsyncBaseTransport] = None) -> None:
    """``GET`` on each MCP dependency's endpoint so a scaled-to-zero tool service starts
    while this agent is still idle (spec: agent-services, agents warm their tool
    services at startup). Errors are logged and ignored."""
    if not urls:
        return
    async with httpx.AsyncClient(timeout=_WARMUP_TIMEOUT_S, transport=transport) as client:
        async def one(url: str) -> None:
            try:
                response = await client.get(url, headers=service_headers(url))
                logger.info("Warmed MCP dependency %s (reached, %s)", url, response.status_code)
            except Exception as exc:  # warm-up is best effort
                logger.info("MCP dependency warm-up failed for %s: %s", url, type(exc).__name__)

        await asyncio.gather(*(one(u) for u in urls))


def _start_warmup() -> None:
    task = asyncio.get_running_loop().create_task(warm_mcp_dependencies(mcp_dependency_warm_urls()))
    _background.add(task)
    task.add_done_callback(_background.discard)


_TASK_TABLE = "a2a_tasks"
# a2a-sdk maps the task table on its global declarative ``Base.metadata``; mapping
# the same table name twice raises ``InvalidRequestError``. Keep one ORM model per
# table name per process and share it between task stores (each app still gets
# its own engine and store).
_task_models: dict[str, type] = {}


def _task_store(engine, table_name: str = _TASK_TABLE):
    """``DatabaseTaskStore`` on ``engine`` that is safe to build repeatedly."""
    from a2a.server.tasks import DatabaseTaskStore

    model = _task_models.get(table_name)
    if model is None:
        store = DatabaseTaskStore(engine=engine, table_name=table_name)
        _task_models[table_name] = store.task_model
        return store
    # The default table name reuses the SDK's pre-mapped TaskModel (no new
    # mapping); then point the store at the cached model for ``table_name``.
    store = DatabaseTaskStore(engine=engine)
    store.task_model = model
    return store


def create_a2a_app(
    agent,
    *,
    app_name: Optional[str] = None,
    plugins: Optional[Sequence[BasePlugin]] = None,
    uses_database: bool = True,
    extra_lifespan: Optional[Callable] = None,
    extra_routes: Sequence[Route] = (),
):
    """Build the Starlette A2A app for ``agent``.

    * ADK ``App`` with compaction + context caching (``sales_common.adk_app``)
    * ``DatabaseSessionService`` on PostgreSQL (sessions keyed by A2A context id)
    * a2a-sdk ``DatabaseTaskStore`` on the same database (table ``a2a_tasks``)
    * ``GET /healthz`` (503 when the database is unreachable)
    * ``extra_routes``: plain REST routes of the service (no model), e.g. the payment
      service's ``POST /payment-methods``
    * tracing to Langfuse when configured (``sales_common.telemetry``): incoming
      ``x-csa-traceparent``/``x-csa-baggage`` are extracted so the agent's spans
      join the gateway's trace (a plain ``traceparent``, e.g. from Cloud Run's
      front end, is ignored)

    Safe to call more than once per process (tests, several apps in one
    process): the task-table ORM model is shared, engines are per app.
    """
    name = app_name or agent.name
    setup_logging(name)
    init_telemetry(name)
    host, port, protocol = _public_endpoint()

    session_url = db.session_db_url()
    logger.info("A2A service %s sessions/tasks at %s", name, mask_url(session_url))
    # One engine for sessions and tasks keeps the per-instance connection budget small.
    task_engine = db.create_session_engine(session_url)
    session_service = DatabaseSessionService(db_engine=task_engine)
    task_store = _task_store(task_engine)

    # Every agent: no runaway tool or model loops (spec: agent-services "Agents cannot loop on tools").
    plugins = [ToolLoopGuardPlugin(), *(plugins or [])]
    settings = telemetry.settings()
    if settings is not None and settings.flush_per_request:
        plugins.append(TelemetryFlushPlugin())  # deliver the run's spans before CPU is throttled
    adk_app = build_app(name, agent, plugins=plugins)
    runner = Runner(app=adk_app, session_service=session_service, auto_create_session=True)

    @contextlib.asynccontextmanager
    async def lifespan(_app):
        _start_warmup()
        if extra_lifespan is not None:
            async with extra_lifespan(_app):
                yield
        else:
            yield
        await task_engine.dispose()
        db.close_pool()
        shutdown_telemetry()

    app = to_a2a(
        agent,
        host=host,
        port=port,
        protocol=protocol,
        runner=runner,
        task_store=task_store,
        lifespan=lifespan,
    )

    async def healthz(_request: Request) -> JSONResponse:
        healthy = db.ping() if uses_database else True
        return JSONResponse(
            {"status": "ok" if healthy else "degraded", "agent": agent.name},
            status_code=200 if healthy else 503,
        )

    app.router.routes.append(Route("/healthz", healthz, methods=["GET"]))
    app.router.routes.extend(extra_routes)
    app.add_middleware(TraceContextMiddleware)
    return app
