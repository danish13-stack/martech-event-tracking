"""Collector API: POST /v1/batch.

Each event in a batch is judged on its own. Valid ones go to `events`; invalid
ones go to `rejected_events` with the reason; repeats of an event_id are
recorded as duplicates. The response says what happened to every event.

Run:  uvicorn collector.app:create_app --factory --port 8000
Settings come from environment variables (see Settings below).
"""
from __future__ import annotations

import hmac
import json
import os
import re
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse, Response
import yaml
from starlette.concurrency import run_in_threadpool

from . import db
from .plan import PlanError, TrackingPlan, load_plan
from .validate import parse_ts, validate_event

ROOT = Path(__file__).resolve().parent.parent


def _env_list(name: str, default: str) -> list[str]:
    return [v.strip() for v in os.environ.get(name, default).split(",") if v.strip()]


@dataclass
class Settings:
    plan_path: Path = field(default_factory=lambda: Path(os.environ.get("TRACKING_PLAN", ROOT / "tracking_plan.yaml")))
    db_path: Path = field(default_factory=lambda: Path(os.environ.get("EVENTS_DB", ROOT / "events.db")))
    # Who may send events from a browser. "*" is fine locally; list real origins in production.
    allowed_origins: list[str] = field(default_factory=lambda: _env_list("ALLOWED_ORIGINS", "*"))
    max_body_bytes: int = field(default_factory=lambda: int(os.environ.get("MAX_BODY_BYTES", 512 * 1024)))
    max_batch_events: int = field(default_factory=lambda: int(os.environ.get("MAX_BATCH_EVENTS", 100)))
    allow_unknown_properties: bool = field(
        default_factory=lambda: os.environ.get("ALLOW_UNKNOWN_PROPERTIES", "false").lower() == "true")
    links_path: Path = field(default_factory=lambda: Path(os.environ.get("LINKS_FILE", ROOT / "links.yaml")))
    # Lets the dashboard download a copy of the database. Unset = the export endpoint doesn't exist.
    export_token: str | None = field(default_factory=lambda: os.environ.get("EXPORT_TOKEN") or None)


def correct_clock(client_ts: datetime, sent_at: datetime | None, received_at: datetime):
    """Shift the browser's timestamp onto our clock.

    The browser stamps each event (client_ts) and the batch (sent_at) with ITS clock.
    sent_at - received_at is how far off that clock is (plus a little network time),
    so subtracting it from client_ts gives the time on our clock.
    """
    if sent_at is None:
        return client_ts, None
    skew = sent_at - received_at
    corrected = client_ts - skew
    if corrected > received_at:  # it can't have happened after we received it
        corrected = received_at
    return corrected, round(skew / timedelta(milliseconds=1))


def _str(d, key):
    v = d.get(key) if isinstance(d, dict) else None
    return v if isinstance(v, str) and v else None


def to_row(raw: dict, sent_at, received_at: datetime, plan_version: int) -> dict:
    ctx = raw.get("context") or {}
    campaign = ctx.get("campaign") if isinstance(ctx.get("campaign"), dict) else {}
    page = ctx.get("page") if isinstance(ctx.get("page"), dict) else {}
    lib = ctx.get("library") if isinstance(ctx.get("library"), dict) else {}
    client_ts = parse_ts(raw["timestamp"])
    event_ts, skew_ms = correct_clock(client_ts, sent_at, received_at)
    traits = raw.get("traits")
    return {
        "event_id": raw["event_id"],
        "type": raw["type"],
        "event": raw.get("event") if raw["type"] != "identify" else None,
        "anonymous_id": raw["anonymous_id"],
        "user_id": raw.get("user_id") or None,
        "session_id": _str(ctx, "session_id"),
        "event_ts": db.fmt_ts(event_ts),
        "client_ts": db.fmt_ts(client_ts),
        "sent_at": db.fmt_ts(sent_at) if sent_at else None,
        "received_at": db.fmt_ts(received_at),
        "clock_skew_ms": skew_ms,
        "utm_source": _str(campaign, "source"),
        "utm_medium": _str(campaign, "medium"),
        "utm_campaign": _str(campaign, "campaign"),
        "utm_content": _str(campaign, "content"),
        "utm_term": _str(campaign, "term"),
        "referrer": _str(ctx, "referrer"),
        "page_path": _str(page, "path"),
        "page_url": _str(page, "url"),
        "properties": json.dumps(raw.get("properties") or {}, ensure_ascii=False),
        "traits": json.dumps(traits, ensure_ascii=False) if isinstance(traits, dict) else None,
        "context": json.dumps(ctx, ensure_ascii=False),
        "library_version": _str(lib, "version"),
        "plan_version": plan_version,
    }


def ingest(settings: Settings, plan: TrackingPlan, events: list, sent_at, received_at: datetime) -> dict:
    received = db.fmt_ts(received_at)
    results, counts = [], {"accepted": 0, "rejected": 0, "duplicates": 0}
    conn = db.connect(settings.db_path)
    try:
        with conn:  # one transaction per batch
            for raw in events:
                event_id = raw.get("event_id") if isinstance(raw, dict) else None
                problems = validate_event(raw, plan, settings.allow_unknown_properties)
                if problems:
                    reason = "; ".join(p.message for p in problems)
                    db.insert_rejected(conn, received_at=received, raw=raw, reason_code=problems[0].code,
                                       reason=reason, plan_version=plan.version)
                    counts["rejected"] += 1
                    results.append({"event_id": event_id, "status": "rejected",
                                    "reason_code": problems[0].code, "reason": reason})
                elif db.insert_event(conn, to_row(raw, sent_at, received_at, plan.version)):
                    counts["accepted"] += 1
                    results.append({"event_id": event_id, "status": "accepted"})
                else:
                    # Expected now and then (a retry after a lost response, a beacon plus a
                    # fetch). Recorded so the duplicate rate is visible, not hidden.
                    reason = f"event_id {event_id} was already received"
                    db.insert_rejected(conn, received_at=received, raw=raw, reason_code="duplicate_event_id",
                                       reason=reason, plan_version=plan.version)
                    counts["duplicates"] += 1
                    results.append({"event_id": event_id, "status": "duplicate",
                                    "reason_code": "duplicate_event_id", "reason": reason})
    finally:
        conn.close()
    return {**counts, "results": results}


BOT_RE = re.compile(r"bot|crawler|spider|preview|facebookexternalhit|slack|whatsapp|curl|python-requests", re.I)


def load_links(path: Path, plan: TrackingPlan) -> dict:
    """Tracked-redirect allowlist. Each entry must produce an event the plan accepts."""
    if not path.exists():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    problems = []
    for key, link in raw.items():
        url = link.get("url", "") if isinstance(link, dict) else ""
        if not url.startswith("https://"):
            problems.append(f"link {key!r}: url must start with https://")
            continue
        sample = {"event_id": "check", "type": "track", "event": link.get("event"), "anonymous_id": "check",
                  "timestamp": "2026-01-01T00:00:00.000Z", "properties": link.get("properties") or {}}
        problems += [f"link {key!r}: {p.message}" for p in validate_event(sample, plan)]
    if problems:
        raise PlanError(problems)
    return raw


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    plan = load_plan(settings.plan_path)  # raises PlanError: a broken plan stops startup
    db.init(settings.db_path)
    links = load_links(settings.links_path, plan)  # raises PlanError on a bad entry

    app = FastAPI(title="pm-tracker collector", version="0.1.0")
    app.state.settings = settings
    app.state.plan = plan
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type"],
        allow_credentials=False,  # we never use cookies
        max_age=86400,
    )

    @app.api_route("/v1/r/{key}", methods=["GET", "HEAD"])
    async def tracked_redirect(key: str, request: Request):
        """Record a click server-side, then redirect. Only to destinations in links.yaml."""
        link = links.get(key)
        if link is None:
            return _error(404, "unknown link")
        ua = request.headers.get("user-agent", "")
        if request.method == "GET" and not BOT_RE.search(ua):  # link previews aren't clicks
            q = request.query_params
            aid, sid = q.get("pmt_aid", ""), q.get("pmt_sid", "")
            now = datetime.now(timezone.utc)
            evt = {
                "event_id": str(uuid.uuid4()), "type": "track", "event": link["event"],
                "anonymous_id": aid if 0 < len(aid) <= 128 else f"unknown-{uuid.uuid4()}",
                "user_id": None, "timestamp": db.fmt_ts(now),
                "context": {"session_id": sid if 0 < len(sid) <= 128 else None,
                            "page": {"url": str(request.headers.get("referer") or ""), "path": None},
                            "library": {"name": "pm-tracker-redirect", "version": "0.2.0"}},
                "properties": dict(link.get("properties") or {}),
            }
            try:
                await run_in_threadpool(ingest, settings, plan, [evt], None, now)
            except Exception:  # the visitor gets where they were going regardless
                pass
        return RedirectResponse(link["url"], status_code=302, headers={"Cache-Control": "no-store"})

    @app.get("/v1/export.db")
    def export(request: Request):
        """A consistent copy of the database, for the dashboard. Needs: Authorization: Bearer <EXPORT_TOKEN>."""
        token = settings.export_token
        given = request.headers.get("authorization", "")
        if not token:
            return _error(404, "Not Found")
        if not hmac.compare_digest(given.encode(), f"Bearer {token}".encode()):
            return _error(401, "missing or wrong export token")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "export.db"
            db.snapshot(settings.db_path, out)
            data = out.read_bytes()
        return Response(data, media_type="application/vnd.sqlite3",
                        headers={"Cache-Control": "no-store",
                                 "Content-Disposition": 'attachment; filename="events.db"'})

    @app.get("/health")
    def health():
        return {"status": "ok", "plan_version": plan.version, "events_in_plan": len(plan.events)}

    @app.post("/v1/batch")
    async def batch(request: Request):
        limit = settings.max_body_bytes
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > limit:
            return _error(413, f"body is larger than {limit} bytes; send smaller batches")
        body = bytearray()
        async for chunk in request.stream():  # don't trust content-length alone
            body += chunk
            if len(body) > limit:
                return _error(413, f"body is larger than {limit} bytes; send smaller batches")

        received_at = datetime.now(timezone.utc)
        # Parsed whatever the content type says: the SDK sends text/plain on purpose
        # (no CORS preflight, and sendBeacon can't send application/json cross-origin).
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return _error(400, "body is not valid JSON")
        if not isinstance(payload, dict) or not isinstance(payload.get("batch"), list):
            return _error(400, 'body must be an object with a "batch" list')
        events = payload["batch"]
        if len(events) > settings.max_batch_events:
            return _error(413, f"batch has {len(events)} events; the limit is {settings.max_batch_events}")

        sent_at = parse_ts(payload.get("sent_at"))
        result = await run_in_threadpool(ingest, settings, plan, events, sent_at, received_at)
        return result

    return app
