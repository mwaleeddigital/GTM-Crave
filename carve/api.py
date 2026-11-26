"""Event-driven entry point: Clay posts a signal or an enriched inbound lead, the rules of engagement decide the owner
in the same request, and the decision is written back to a Clay table and logged.

  POST /webhooks/clay        signed with HMAC-SHA256 of the body in X-Clay-Signature (secret CLAY_WEBHOOK_SECRET)
  GET  /accounts/{id}/owner  who owns an account right now, and by which rule
  GET  /health               state loaded, decisions handled since start

Run: uvicorn carve.api:build_app --factory --port 8080
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request

from . import roe, sim

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "out"


class ClayTable:
    """Writes decisions back to a Clay table through its webhook URL; to a local file when none is set."""

    def __init__(self):
        self.url = os.getenv("CLAY_TABLE_WEBHOOK_URL")

    def send(self, row: dict) -> str:
        if self.url:
            import httpx
            httpx.post(self.url, json=row, timeout=10).raise_for_status()
            return "clay"
        OUT.mkdir(parents=True, exist_ok=True)
        with (OUT / "clay_table_rows.jsonl").open("a") as fh:
            fh.write(json.dumps(row) + "\n")
        return "file"


def verify(body: bytes, signature: str | None, secret: str | None) -> bool:
    if not secret:  # local demo: no secret configured, nothing to verify against
        return True
    if not signature:
        return False
    want = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(want, signature.removeprefix("sha256="))


def build_app(engine: roe.Engine | None = None) -> FastAPI:
    app = FastAPI(title="Carve")
    if engine is None:
        d = sim.load()
        state = ROOT / "data" / "books_after.json"
        owner = json.loads(state.read_text()) if state.exists() else {a["account_id"]: a["owner_id"] for a in d["accounts"]}
        engine = roe.Engine(d["accounts"], d["reps"], d["opps"], owner)
    by_domain = {a["domain"]: aid for aid, a in engine.acc.items()}
    table = ClayTable()
    app.state.engine, app.state.handled = engine, 0

    @app.post("/webhooks/clay")
    async def clay(request: Request, x_clay_signature: str | None = Header(default=None)):
        body = await request.body()
        if not verify(body, x_clay_signature, os.getenv("CLAY_WEBHOOK_SECRET")):
            raise HTTPException(401, "bad signature")
        p = json.loads(body)
        domain = (p.get("domain") or "").lower().removeprefix("www.")
        ev = {"event_id": p.get("row_id") or f"clay-{datetime.now(timezone.utc).timestamp():.0f}",
              "ts": p.get("ts") or datetime.now().isoformat(timespec="minutes"),
              "type": "clay_signal" if p.get("signal") else "inbound_lead", "account_id": by_domain.get(domain),
              "signal": p.get("signal"), "email_domain": domain}
        d = engine.handle(ev)
        app.state.handled += 1
        row = {"row_id": ev["event_id"], "domain": domain, "owner": d.to, "rule": d.rule, "outcome": d.outcome, "why": d.why}
        row["delivered_to"] = table.send(row)
        return row

    @app.get("/accounts/{account_id}/owner")
    def owner(account_id: str):
        if account_id not in engine.acc:
            raise HTTPException(404, "unknown account")
        last = next((d for d in reversed(engine.decisions) if d.account_id == account_id), None)
        return {"account_id": account_id, "owner": engine.owner.get(account_id),
                "last_decision": None if not last else {"rule": last.rule, "why": last.why, "ts": last.ts}}

    @app.get("/health")
    def health():
        return {"ok": True, "accounts": len(engine.acc), "handled_since_start": app.state.handled}

    return app


