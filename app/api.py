
from __future__ import annotations
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse, PlainTextResponse
from typing import Any, Dict
from .vertica_client import run_select, list_allowed_tables
from .vertica_tools_bkup import VisualInsightsIn, VisualInsightsOut
from .config import settings
import httpx, os, uuid, json

router = APIRouter()

@router.get("/healthz", response_class=PlainTextResponse)
def healthz():
    return "ok"

@router.post("/api/sql")
def api_sql(body: Dict[str, Any]):
    sql = body.get("sql")
    if not sql:
        raise HTTPException(status_code=400, detail="Field 'sql' is required.")
    cols, rows = run_select(sql)
    return {"columns": cols, "rows": rows}

@router.get("/api/allowed")
def api_allowed():
    pairs = list_allowed_tables()
    out: Dict[str, list[str]] = {}
    for s, t in pairs:
        out.setdefault(s, []).append(t)
    return out

@router.post("/api/submit_query", response_model=VisualInsightsOut)
async def api_submit_query(payload: VisualInsightsIn):
    data = {"query": payload.query, "correlation_id": str(uuid.uuid4())}
    if settings.DASHBOARD_WEBHOOK_URL:
        headers = {"Authorization": f"Bearer {settings.DASHBOARD_WEBHOOK_TOKEN}"} if settings.DASHBOARD_WEBHOOK_TOKEN else {}
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(settings.DASHBOARD_WEBHOOK_URL, json=data, headers=headers)
            r.raise_for_status()
            return r.json()
    else:
        os.makedirs(settings.OUTBOX_DIR, exist_ok=True)
        out_path = os.path.join(settings.OUTBOX_DIR, f"job_{data['correlation_id']}.json")
        with open(out_path, "w") as f:
            json.dump(data, f, indent=2)
        return {"status": "queued", "dashboard_url": None}
