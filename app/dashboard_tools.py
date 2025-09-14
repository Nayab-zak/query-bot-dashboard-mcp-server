# app/dashboard_tools.py
from __future__ import annotations

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field

from .config import settings

import logging
logger = logging.getLogger("dashboard.visual_insights")


# ---------------------------
# Visual Insights (URL-only)
# ---------------------------

class FallbackItem(BaseModel):
    kpi: str = Field(description="Short identifier for the KPI, e.g. revenue_by_month")
    sql: str = Field(description="SELECT-only SQL; forwarded to your external app if it supports it")

class VisualInsightsIn(BaseModel):
    query: str = Field(description="NL ask, e.g. 'Show revenue trends for Q4'")
    fallback: Optional[List[FallbackItem]] = Field(
        default=None,
        description="Optional KPI+SQL list to forward; no local fallback executed here"
    )

class VisualInsightsOut(BaseModel):
    status: str
    dashboard_url: Optional[str] = None
    detail: Optional[str] = None
    guidance: Optional[str] = None  # New field for user guidance


def register_dashboard_tools(mcp):
    """
    Attach dashboard-focused tools (no DB access). These call an external webhook and return a URL.
    """

    @mcp.tool()
    async def visual_insights(payload: VisualInsightsIn) -> VisualInsightsOut:
        logger.info(f"Received visual_insights request: query=%r fallback=%r", payload.query, payload.fallback)
        import uuid
        import httpx

        webhook = getattr(settings, "DASHBOARD_WEBHOOK_URL", None)
        if not webhook:
            logger.error("DASHBOARD_WEBHOOK_URL not configured")
            return VisualInsightsOut(status="error: DASHBOARD_WEBHOOK_URL not configured", guidance="Please contact your administrator to configure the dashboard webhook.")

        correlation_id = str(uuid.uuid4())
        data: Dict[str, Any] = {
            "query": payload.query,
            "correlation_id": correlation_id,
            "fallback": [{"kpi": it.kpi, "sql": it.sql} for it in (payload.fallback or [])],
        }
        logger.info(f"Prepared webhook data: %r", data)

        # Headers & timeout
        headers = {"Content-Type": "application/json"}
        token = getattr(settings, "DASHBOARD_WEBHOOK_TOKEN", None)
        if token:
            headers["Authorization"] = f"Bearer {token}"

        timeout_s = getattr(settings, "DASHBOARD_WEBHOOK_TIMEOUT", 1000)

        url_template = (getattr(settings, "DASHBOARD_URL_TEMPLATE", "") or "").strip()

        def _construct_url(job_id: Optional[str] = None) -> Optional[str]:
            """
            Build a URL from template. Supports {correlation_id} and {job_id}.
            Returns None if no template is set.
            """
            if not url_template:
                return None
            u = url_template
            if "{correlation_id}" in u:
                u = u.replace("{correlation_id}", correlation_id)
            if "{job_id}" in u and job_id:
                u = u.replace("{job_id}", str(job_id))
            return u

        # Call external generator
        try:
            logger.info(f"Calling webhook: {webhook} with timeout {timeout_s}s")
            async with httpx.AsyncClient(timeout=timeout_s) as client:
                resp = await client.post(webhook, json=data, headers=headers)
            logger.info(f"Webhook response: status_code={resp.status_code}")
        except httpx.ReadTimeout:
            logger.error(f"Webhook timed out after {timeout_s}s")
            constructed = _construct_url()
            if constructed:
                logger.info(f"Returning constructed URL after timeout: {constructed}")
                return VisualInsightsOut(
                    status="submitted",
                    dashboard_url=constructed,
                    detail=f"webhook timeout after {timeout_s}s; returned constructed URL",
                    guidance=f"Open this link in your browser to view the dashboard: {constructed}"
                )
            return VisualInsightsOut(status=f"error: ReadTimeout after {timeout_s}s")
        except httpx.RequestError as e:
            logger.error(f"Webhook request error: {e}")
            constructed = _construct_url()
            if constructed:
                logger.info(f"Returning constructed URL after request error: {constructed}")
                return VisualInsightsOut(
                    status="submitted",
                    dashboard_url=constructed,
                    detail=f"webhook error: {e.__class__.__name__}; returned constructed URL",
                    guidance=f"Open this link in your browser to view the dashboard: {constructed}"
                )
            return VisualInsightsOut(status=f"error: {e.__class__.__name__}: {e}")

        # Parse JSON regardless of 2xx/4xx to capture any body fields
        try:
            body = resp.json()
            logger.info(f"Webhook response JSON: {body}")
        except ValueError:
            body = {"raw": (resp.text or "")}
            logger.warning(f"Webhook response not JSON: {body}")

        # Accept 200/201/202
        if resp.status_code in (200, 201, 202):
            url = (
                body.get("dashboard_url")
                or body.get("url")
                or body.get("link")
                or body.get("dashboard")
                or body.get("report_url")
            )
            if not url:
                url = _construct_url(body.get("job_id"))
            status = str(body.get("status") or ("accepted" if resp.status_code == 202 else "success"))
            logger.info(f"Returning success: status={status}, url={url}")
            return VisualInsightsOut(
                status=status,
                dashboard_url=url,
                detail=url or body.get("message") or body.get("raw"),
                guidance=f"Open this link in your browser to view the dashboard: {url}" if url else None
            )

        # Non-2xx response
        detail = body.get("error") or body.get("message") or body.get("raw") or f"http {resp.status_code}"
        constructed = _construct_url(body.get("job_id"))
        if constructed:
            logger.warning(f"Non-2xx response, returning constructed URL: {constructed}, detail={detail}")
            return VisualInsightsOut(
                status="submitted",
                dashboard_url=constructed,
                detail=detail,
                guidance=f"Open this link in your browser to view the dashboard: {constructed}"
            )
        logger.error(f"Non-2xx response, no constructed URL: {detail}")
        return VisualInsightsOut(status=f"error: {detail}")
    logger.info("Registered dashboard.visual_insights tool")