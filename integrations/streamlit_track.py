"""pm-tracker for Python and Streamlit apps. One file, standard library only.

Copy this file into the app (the calculator keeps a copy as tracking.py). It sends
the same event envelope as the JS SDK, so the collector validates both the same way.

    import streamlit_track as pmt
    tracker = pmt.streamlit_tracker(endpoint, title="A/B Test Calculator")
    tracker.track_once("page", "Page Viewed", {...})
    tracker.track_change("plan", "Sample Size Calculated", props, inputs=(...))

Differences from the browser SDK, on purpose:
- No localStorage on the server, so identity lives in the Streamlit session. A visitor
  who reloads the page becomes a new anonymous visitor unless they arrived through
  a handoff link from the portfolio (pmt_aid / pmt_sid / pmt_ts).
- Events are sent straight away in a background thread (no batching): a Streamlit
  session sends a handful of events, and the UI must never wait on tracking.
- Timestamps come from the server clock, so there's no clock skew to correct.
"""
from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Callable, Mapping, MutableMapping

VERSION = "0.2.0"
LIB_NAME = "pm-tracker-py"
UTM_KEYS = ("source", "medium", "campaign", "content", "term")
HANDOFF = ("pmt_aid", "pmt_sid", "pmt_ts")
HANDOFF_MAX_AGE_MS = 2 * 60 * 1000  # same rule as the JS SDK: a shared old link must not merge strangers
MAX_ID_LENGTH = 128

log = logging.getLogger("pm-tracker")
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="pm-tracker")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def post_batch(endpoint: str, batch: list[dict], timeout: float = 3.0, retries: int = 2) -> bool:
    """POST one batch. Retries 5xx/429/network errors with backoff; True if the collector took it."""
    for attempt in range(retries + 1):
        body = json.dumps({"batch": batch, "sent_at": _now_iso()}).encode("utf-8")
        req = urllib.request.Request(endpoint, data=body, method="POST",
                                     headers={"Content-Type": "text/plain;charset=UTF-8",
                                              "User-Agent": f"{LIB_NAME}/{VERSION}"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as res:
                return 200 <= res.status < 300
        except urllib.error.HTTPError as e:
            if e.code != 429 and e.code < 500:
                log.warning("collector refused the batch: HTTP %s", e.code)
                return False
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            log.info("send failed (%s), attempt %d", e, attempt + 1)
        time.sleep(0.5 * 2 ** attempt)
    log.warning("gave up sending %d event(s)", len(batch))
    return False


def read_handoff(params: Mapping[str, str], now_ms: float | None = None) -> tuple[str | None, str | None]:
    """(anonymous_id, session_id) from a fresh handoff link, else (None, None)."""
    aid, sid, ts = (params.get(k) for k in HANDOFF)
    if not aid or not ts or not str(ts).isdigit():
        return None, None
    now_ms = time.time() * 1000 if now_ms is None else now_ms
    if abs(now_ms - int(ts)) > HANDOFF_MAX_AGE_MS or len(aid) > MAX_ID_LENGTH:
        return None, None
    return aid, (sid if sid and len(sid) <= MAX_ID_LENGTH else None)


def read_campaign(params: Mapping[str, str]) -> dict:
    return {k: params[f"utm_{k}"].strip() for k in UTM_KEYS
            if params.get(f"utm_{k}") and params[f"utm_{k}"].strip()}


def entry_point(handed_over: bool, campaign: Mapping[str, str]) -> str:
    """Matches the plan's enum for Calculator Opened."""
    if handed_over:
        return "portfolio_card"
    if campaign.get("source") == "linkedin":
        return "linkedin_post"
    return "other" if campaign else "direct"


class Tracker:
    def __init__(self, endpoint: str | None, *, anonymous_id: str, session_id: str,
                 state: MutableMapping, campaign: Mapping[str, str] | None = None,
                 page: Mapping[str, str] | None = None, entry: str = "direct",
                 sender: Callable[[list[dict]], object] | None = None):
        self.endpoint = endpoint
        self.anonymous_id = anonymous_id
        self.session_id = session_id
        self.state = state  # per-visitor memory (st.session_state in Streamlit)
        self.campaign = dict(campaign or {})
        self.page = dict(page or {})
        self.entry_point = entry
        self._sender = sender or (lambda batch: _pool.submit(post_batch, endpoint, batch))

    @property
    def enabled(self) -> bool:
        return bool(self.endpoint)

    def build(self, event: str, properties: Mapping | None = None, event_id: str | None = None) -> dict:
        return {
            "event_id": event_id or str(uuid.uuid4()),
            "type": "page" if event == "Page Viewed" else "track",
            "event": event,
            "anonymous_id": self.anonymous_id,
            "user_id": None,
            "timestamp": _now_iso(),
            "context": {
                "session_id": self.session_id,
                "campaign": self.campaign,
                "referrer": None,  # the server can't see the browser's referrer
                "page": self.page,
                "library": {"name": LIB_NAME, "version": VERSION},
            },
            "properties": dict(properties or {}),
        }

    def track(self, event: str, properties: Mapping | None = None) -> str | None:
        if not self.enabled:
            return None
        evt = self.build(event, properties)
        try:
            self._sender([evt])
        except Exception:  # tracking must never break the app
            log.exception("could not queue event")
        return evt["event_id"]

    def track_once(self, key: str, event: str, properties: Mapping | None = None) -> str | None:
        """Fire once per session, however many times Streamlit reruns the script."""
        done = self.state.setdefault("_pmt_once", set())
        if key in done:
            return None
        done.add(key)
        return self.track(event, properties)

    def track_change(self, key: str, event: str, properties: Mapping, inputs: tuple,
                     example_flag: str | None = "used_example") -> str | None:
        """Fire when the visitor changes the inputs behind a result.

        An instant calculator has no submit button, and its first render shows the
        pre-filled example. That first render isn't the visitor calculating anything,
        so it's remembered, not tracked. After that, each new set of inputs fires once;
        reruns with the same inputs don't. example_flag is set to True when the inputs
        are back on the example values.
        """
        memory = self.state.setdefault("_pmt_inputs", {})
        if key not in memory:
            memory[key] = {"first": inputs, "last": inputs}
            return None
        if inputs == memory[key]["last"]:
            return None
        memory[key]["last"] = inputs
        props = dict(properties)
        if example_flag:
            props[example_flag] = inputs == memory[key]["first"]
        return self.track(event, props)


def streamlit_tracker(endpoint: str | None, *, title: str = "", page_type_path: str = "/") -> Tracker:
    """A Tracker for this Streamlit session. With no endpoint it does nothing (local runs)."""
    import streamlit as st

    state = st.session_state
    if "_pmt_ids" not in state:
        params = {k: st.query_params.get(k) for k in st.query_params}
        aid, sid = read_handoff(params)
        campaign = read_campaign(params)
        state["_pmt_ids"] = {
            "anonymous_id": aid or str(uuid.uuid4()),
            "session_id": sid or str(uuid.uuid4()),
            "campaign": campaign,
            "entry": entry_point(aid is not None, campaign),
        }
        for k in HANDOFF:  # strip them, so a copied URL doesn't carry them
            if k in st.query_params:
                del st.query_params[k]
    ids = state["_pmt_ids"]
    url = getattr(st.context, "url", None) or ""
    return Tracker(endpoint, anonymous_id=ids["anonymous_id"], session_id=ids["session_id"], state=state,
                   campaign=ids["campaign"], entry=ids["entry"],
                   page={"url": url, "path": page_type_path, "title": title})
