import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from collector.plan import load_plan
from collector.validate import validate_event
from integrations import streamlit_track as pmt

PLAN = load_plan(Path(__file__).resolve().parents[2] / "tracking_plan.yaml")


def make(state=None, **kw):
    sent = []
    t = pmt.Tracker("https://collector.test/api/v1/batch", anonymous_id="anon-1", session_id="sess-1",
                    state={} if state is None else state, campaign={"source": "linkedin"},
                    page={"url": "https://calc.test/", "path": "/", "title": "A/B Test Calculator"},
                    sender=sent.append, **kw)
    return t, sent


SIZE_PROPS = {"baseline_rate": 0.05, "mde": 0.1, "mde_type": "relative", "alpha": 0.05, "power": 0.8,
              "sample_size_per_arm": 31234}


def test_events_pass_the_collector_validation():
    t, sent = make()
    t.track_once("page", "Page Viewed", {"path": "/", "title": "A/B Test Calculator", "page_type": "calculator"})
    t.track_once("opened", "Calculator Opened", {"entry_point": "portfolio_card"})
    t.track_change("plan", "Sample Size Calculated", SIZE_PROPS, inputs=(5, 10))
    t.track_change("plan", "Sample Size Calculated", {**SIZE_PROPS, "baseline_rate": 0.06}, inputs=(6, 10))
    events = [b[0] for b in sent]
    assert [e["event"] for e in events] == ["Page Viewed", "Calculator Opened", "Sample Size Calculated"]
    assert events[0]["type"] == "page"
    for e in events:
        assert validate_event(json.loads(json.dumps(e)), PLAN) == [], e["event"]
    assert events[2]["context"]["library"] == {"name": "pm-tracker-py", "version": pmt.VERSION}


def test_track_once_survives_reruns():
    state = {}
    for _ in range(3):  # Streamlit reruns the whole script on every interaction
        t, sent = make(state)
        t.track_once("opened", "Calculator Opened", {"entry_point": "direct"})
    assert state["_pmt_once"] == {"opened"}


def test_track_change_skips_the_prefilled_example_and_unchanged_reruns():
    t, sent = make()
    assert t.track_change("plan", "Sample Size Calculated", SIZE_PROPS, inputs=("example",)) is None  # first render
    assert t.track_change("plan", "Sample Size Calculated", SIZE_PROPS, inputs=("example",)) is None  # rerun
    assert t.track_change("plan", "Sample Size Calculated", SIZE_PROPS, inputs=("theirs",))  # they changed it
    assert t.track_change("plan", "Sample Size Calculated", SIZE_PROPS, inputs=("theirs",)) is None
    assert t.track_change("plan", "Sample Size Calculated", SIZE_PROPS, inputs=("example",))  # back to example
    flags = [b[0]["properties"]["used_example"] for b in sent]
    assert flags == [False, True]


def test_disabled_without_an_endpoint():
    t = pmt.Tracker(None, anonymous_id="a", session_id="s", state={}, sender=lambda b: pytest.fail("sent"))
    assert not t.enabled
    assert t.track("Calculator Opened", {"entry_point": "direct"}) is None


def test_a_broken_sender_never_breaks_the_app():
    def boom(batch):
        raise RuntimeError("network down")
    t = pmt.Tracker("https://x.test", anonymous_id="a", session_id="s", state={}, sender=boom)
    assert t.track("Calculator Opened", {"entry_point": "direct"})  # no exception


@pytest.mark.parametrize("params, expected", [
    ({"pmt_aid": "a1", "pmt_sid": "s1", "pmt_ts": "1000000"}, ("a1", "s1")),
    ({"pmt_aid": "a1", "pmt_ts": "1000000"}, ("a1", None)),
    ({"pmt_aid": "a1", "pmt_sid": "s1", "pmt_ts": str(1000000 - 10 * 60 * 1000)}, (None, None)),  # stale
    ({"pmt_aid": "a1", "pmt_sid": "s1", "pmt_ts": "soon"}, (None, None)),
    ({"pmt_aid": "x" * 200, "pmt_ts": "1000000"}, (None, None)),
    ({}, (None, None)),
])
def test_read_handoff(params, expected):
    assert pmt.read_handoff(params, now_ms=1000000 + 30_000) == expected


def test_campaign_and_entry_point():
    c = pmt.read_campaign({"utm_source": "linkedin", "utm_content": " week1_ab_calculator ", "utm_term": ""})
    assert c == {"source": "linkedin", "content": "week1_ab_calculator"}
    assert pmt.entry_point(True, c) == "portfolio_card"
    assert pmt.entry_point(False, c) == "linkedin_post"
    assert pmt.entry_point(False, {"source": "google"}) == "other"
    assert pmt.entry_point(False, {}) == "direct"


class _Collector(BaseHTTPRequestHandler):
    statuses: list = []
    bodies: list = []

    def do_POST(self):
        self.bodies.append(self.rfile.read(int(self.headers["Content-Length"])))
        self.send_response(self.statuses.pop(0) if self.statuses else 200)
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    _Collector.statuses, _Collector.bodies = [], []
    srv = HTTPServer(("127.0.0.1", 0), _Collector)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/v1/batch"
    srv.shutdown()


def test_post_batch_retries_a_503_then_succeeds(server, monkeypatch):
    monkeypatch.setattr(pmt.time, "sleep", lambda s: None)
    _Collector.statuses = [503, 200]
    assert pmt.post_batch(server, [{"event_id": "e1"}]) is True
    assert len(_Collector.bodies) == 2
    assert json.loads(_Collector.bodies[1])["batch"][0]["event_id"] == "e1"  # same event, same id


def test_post_batch_does_not_retry_a_400(server, monkeypatch):
    monkeypatch.setattr(pmt.time, "sleep", lambda s: None)
    _Collector.statuses = [400]
    assert pmt.post_batch(server, [{"event_id": "e1"}]) is False
    assert len(_Collector.bodies) == 1
