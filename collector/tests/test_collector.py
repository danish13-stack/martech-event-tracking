import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from collector.app import Settings, correct_clock, create_app
from collector.plan import PlanError, load_plan

ROOT = Path(__file__).resolve().parents[2]
PLAN = ROOT / "tracking_plan.yaml"
ORIGIN = "https://danishkhan.example"


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


NOW = datetime.now(timezone.utc)


def make_event(event="Notebook Clicked", properties=None, type_="track", **overrides):
    evt = {
        "event_id": str(uuid.uuid4()),
        "type": type_,
        "event": event,
        "anonymous_id": "anon-1",
        "user_id": None,
        "timestamp": iso(NOW),
        "context": {
            "session_id": "sess-1",
            "campaign": {"source": "linkedin", "medium": "social", "campaign": "martech_series",
                         "content": "week3_event_sdk"},
            "referrer": "https://www.linkedin.com/",
            "page": {"url": "https://danishkhan.example/?utm_source=linkedin", "path": "/"},
            "library": {"name": "pm-tracker", "version": "0.1.0"},
        },
        "properties": properties if properties is not None else {
            "project_id": "rfm_segmentation", "destination": "github", "location": "portfolio"},
    }
    evt.update(overrides)
    return evt


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "events.db"


@pytest.fixture
def settings(db_path):
    return Settings(plan_path=PLAN, db_path=db_path, allowed_origins=[ORIGIN],
                    max_body_bytes=64 * 1024, max_batch_events=20, allow_unknown_properties=False)


@pytest.fixture
def client(settings):
    return TestClient(create_app(settings))


def send(client, *events, sent_at=None, content_type="text/plain;charset=UTF-8"):
    body = {"batch": list(events), "sent_at": sent_at or iso(datetime.now(timezone.utc))}
    return client.post("/v1/batch", content=json.dumps(body), headers={"Content-Type": content_type})


def rows(db_path, sql, *args):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, args)]
    finally:
        conn.close()


# ------------------------------------------------------------------ the five core cases

def test_valid_event_is_stored_with_touchpoint_columns(client, db_path):
    evt = make_event()
    res = send(client, evt)
    assert res.status_code == 200
    assert res.json()["accepted"] == 1
    assert res.json()["results"] == [{"event_id": evt["event_id"], "status": "accepted"}]

    [row] = rows(db_path, "SELECT * FROM events")
    assert row["event"] == "Notebook Clicked"
    assert row["anonymous_id"] == "anon-1"
    assert row["session_id"] == "sess-1"
    assert (row["utm_source"], row["utm_medium"], row["utm_campaign"], row["utm_content"]) == (
        "linkedin", "social", "martech_series", "week3_event_sdk")
    assert row["utm_term"] is None
    assert row["referrer"] == "https://www.linkedin.com/"
    assert row["page_path"] == "/"
    assert json.loads(row["properties"])["destination"] == "github"
    assert row["plan_version"] == 1
    assert row["received_at"] and row["event_ts"]
    assert rows(db_path, "SELECT * FROM rejected_events") == []


def test_unknown_event_is_rejected_with_a_suggestion(client, db_path):
    res = send(client, make_event("notebook_clicked"))
    [result] = res.json()["results"]
    assert result["status"] == "rejected"
    assert result["reason_code"] == "unknown_event"
    assert 'did you mean "Notebook Clicked"' in result["reason"]

    [rej] = rows(db_path, "SELECT * FROM rejected_events")
    assert rej["event"] == "notebook_clicked"
    assert rej["reason_code"] == "unknown_event"
    assert json.loads(rej["payload"])["event"] == "notebook_clicked"  # kept as sent, for replay
    assert rows(db_path, "SELECT * FROM events") == []


def test_unknown_event_with_no_close_match(client):
    [result] = send(client, make_event("Sign Up", {"method": "email"})).json()["results"]
    assert result["reason"] == '"Sign Up" is not in the tracking plan'


def test_missing_required_property(client, db_path):
    evt = make_event(properties={"project_id": "rfm_segmentation", "location": "portfolio"})
    [result] = send(client, evt).json()["results"]
    assert result["reason_code"] == "missing_property"
    assert result["reason"] == "destination is required for Notebook Clicked"


def test_null_counts_as_missing(client):
    evt = make_event(properties={"project_id": "rfm_segmentation", "destination": None, "location": "portfolio"})
    [result] = send(client, evt).json()["results"]
    assert result["reason_code"] == "missing_property"


def test_optional_property_may_be_left_out(client):
    evt = make_event("Project Card Clicked", {"project_id": "waze_churn", "position": 1})  # no week
    assert send(client, evt).json()["accepted"] == 1


@pytest.mark.parametrize("prop, value, expected", [
    ("sample_size_per_arm", "1,200", 'sample_size_per_arm: expected integer, got string "1,200"'),
    ("sample_size_per_arm", 1200.5, "sample_size_per_arm: expected integer, got number 1200.5"),
    ("sample_size_per_arm", True, "sample_size_per_arm: expected integer, got boolean true"),
    ("baseline_rate", "0.3", 'baseline_rate: expected number, got string "0.3"'),
    ("used_example", "true", 'used_example: expected boolean, got string "true"'),
    ("used_example", 1, "used_example: expected boolean, got number 1"),
    ("mde_type", 5, "mde_type: expected one of ['relative', 'absolute'], got number 5"),
])
def test_wrong_type(client, prop, value, expected):
    props = {"baseline_rate": 0.3, "mde": 0.1, "mde_type": "relative", "alpha": 0.05, "power": 0.8,
             "sample_size_per_arm": 3763, "used_example": True}
    props[prop] = value
    [result] = send(client, make_event("Sample Size Calculated", props)).json()["results"]
    assert result["reason_code"] == "wrong_type"
    assert result["reason"] == expected


def test_integer_is_a_valid_number(client):
    props = {"baseline_rate": 0, "mde": 1, "mde_type": "absolute", "alpha": 0.05, "power": 0.8,
             "sample_size_per_arm": 3763, "used_example": False}
    assert send(client, make_event("Sample Size Calculated", props)).json()["accepted"] == 1


def test_enum_value_outside_the_list(client):
    evt = make_event(properties={"project_id": "rfm_segmentation", "destination": "kaggle", "location": "portfolio"})
    [result] = send(client, evt).json()["results"]
    assert result["reason_code"] == "invalid_enum"
    assert "use one of ['github', 'colab', 'nbviewer']" in result["reason"]


def test_duplicate_event_id_is_stored_once_and_recorded(client, db_path):
    evt = make_event()
    assert send(client, evt).json()["accepted"] == 1
    second = send(client, evt).json()  # e.g. the response was lost and the SDK retried
    assert second["duplicates"] == 1
    assert second["results"][0]["status"] == "duplicate"

    assert len(rows(db_path, "SELECT * FROM events")) == 1
    [rej] = rows(db_path, "SELECT * FROM rejected_events")
    assert rej["reason_code"] == "duplicate_event_id"
    assert rej["event_id"] == evt["event_id"]


def test_duplicate_within_one_batch(client, db_path):
    evt = make_event()
    res = send(client, evt, dict(evt)).json()
    assert (res["accepted"], res["duplicates"]) == (1, 1)


# ------------------------------------------------------------------ the rest of the rules

def test_every_problem_is_listed_not_just_the_first(client):
    evt = make_event("Sample Size Calculated", {"baseline_rate": "high", "mde_type": "big", "colour": "red"})
    [result] = send(client, evt).json()["results"]
    reason = result["reason"]
    for part in ["baseline_rate: expected number", "mde is required", 'mde_type: "big" is not allowed',
                 "colour is not in the plan"]:
        assert part in reason


def test_unexpected_property_is_rejected_by_default(client):
    evt = make_event(properties={"project_id": "rfm_segmentation", "destination": "github",
                                 "location": "portfolio", "utm_source": "linkedin"})
    [result] = send(client, evt).json()["results"]
    assert result["reason_code"] == "unexpected_property"
    assert "utm_source is not in the plan for Notebook Clicked" in result["reason"]


def test_unexpected_property_can_be_allowed(settings):
    settings.allow_unknown_properties = True
    client = TestClient(create_app(settings))
    evt = make_event(properties={"project_id": "rfm_segmentation", "destination": "github",
                                 "location": "portfolio", "extra": 1})
    assert send(client, evt).json()["accepted"] == 1


def test_mixed_batch_is_judged_event_by_event(client, db_path):
    good, bad = make_event(), make_event("Sign Up", {})
    res = send(client, good, bad).json()
    assert (res["accepted"], res["rejected"]) == (1, 1)
    assert [r["status"] for r in res["results"]] == ["accepted", "rejected"]


def test_page_event_must_be_page_viewed(client):
    evt = make_event("Calculator Opened", {"entry_point": "direct"}, type_="page")
    [result] = send(client, evt).json()["results"]
    assert result["reason_code"] == "invalid_envelope"


def test_page_viewed_is_validated_against_the_plan(client):
    ok = make_event("Page Viewed", {"path": "/", "title": "Home", "page_type": "home"}, type_="page")
    bad = make_event("Page Viewed", {"path": "/", "title": "Home"}, type_="page")
    res = send(client, ok, bad).json()
    assert [r["status"] for r in res["results"]] == ["accepted", "rejected"]


def test_identify_links_anonymous_and_user_ids(client, db_path):
    evt = make_event(None, {}, type_="identify", user_id="u_9f2c", traits={"subscribed": True})
    assert send(client, evt).json()["accepted"] == 1
    [link] = rows(db_path, "SELECT * FROM identities")
    assert (link["anonymous_id"], link["user_id"]) == ("anon-1", "u_9f2c")
    [row] = rows(db_path, "SELECT traits, event FROM events")
    assert json.loads(row["traits"]) == {"subscribed": True}
    assert row["event"] is None


def test_identify_without_user_id(client):
    evt = make_event(None, {}, type_="identify")
    [result] = send(client, evt).json()["results"]
    assert result["reason_code"] == "missing_user_id"


@pytest.mark.parametrize("override, fragment", [
    ({"event_id": ""}, "event_id is missing"),
    ({"anonymous_id": None}, "anonymous_id is missing"),
    ({"type": "screen"}, "type must be one of"),
    ({"timestamp": "yesterday"}, "timestamp must be ISO 8601"),
    ({"timestamp": "2026-12-19T10:00:00"}, "timestamp must be ISO 8601"),  # no timezone
    ({"timestamp": 1797681081745}, "timestamp must be ISO 8601"),
    ({"properties": ["a"]}, "properties must be an object"),
    ({"user_id": 42}, "user_id must be a string"),
])
def test_broken_envelope(client, override, fragment):
    [result] = send(client, make_event(**override)).json()["results"]
    assert result["reason_code"] == "invalid_envelope"
    assert fragment in result["reason"]


def test_event_that_is_not_an_object(client, db_path):
    [result] = send(client, "hello").json()["results"]
    assert result["reason_code"] == "invalid_envelope"
    assert rows(db_path, "SELECT payload FROM rejected_events")[0]["payload"] == '"hello"'


# ------------------------------------------------------------------ the request itself

def test_text_plain_and_json_bodies_both_work(client):
    assert send(client, make_event(), content_type="text/plain").json()["accepted"] == 1
    assert send(client, make_event(), content_type="application/json").json()["accepted"] == 1


def test_malformed_json_is_a_400(client):
    res = client.post("/v1/batch", content="{not json", headers={"Content-Type": "text/plain"})
    assert res.status_code == 400


def test_body_without_a_batch_list_is_a_400(client):
    res = client.post("/v1/batch", content=json.dumps({"events": []}))
    assert res.status_code == 400


def test_oversized_body_is_a_413(client, db_path):
    big = make_event(properties={"project_id": "x" * 70_000})
    res = send(client, big)
    assert res.status_code == 413
    assert rows(db_path, "SELECT * FROM rejected_events") == []  # the SDK will split and resend


def test_too_many_events_is_a_413(client):
    res = send(client, *[make_event() for _ in range(21)])
    assert res.status_code == 413
    assert "limit is 20" in res.json()["error"]


def test_empty_batch_is_fine(client):
    res = send(client)
    assert res.status_code == 200
    assert res.json()["accepted"] == 0


def test_cors_preflight_and_response_headers(client):
    pre = client.options("/v1/batch", headers={"Origin": ORIGIN, "Access-Control-Request-Method": "POST",
                                               "Access-Control-Request-Headers": "content-type"})
    assert pre.status_code == 200
    assert pre.headers["access-control-allow-origin"] == ORIGIN
    res = client.post("/v1/batch", content=json.dumps({"batch": []}), headers={"Origin": ORIGIN})
    assert res.headers["access-control-allow-origin"] == ORIGIN


def test_cors_blocks_other_origins(client):
    res = client.post("/v1/batch", content=json.dumps({"batch": []}), headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in res.headers


def test_health(client):
    assert client.get("/health").json() == {"status": "ok", "plan_version": 1, "events_in_plan": 8}


# ------------------------------------------------------------------ clock skew

def test_clock_skew_is_corrected_on_ingest(client, db_path):
    # The visitor's laptop clock is 2 hours fast.
    skew = timedelta(hours=2)
    happened = datetime.now(timezone.utc) - timedelta(seconds=30)
    evt = make_event(timestamp=iso(happened + skew))
    send(client, evt, sent_at=iso(datetime.now(timezone.utc) + skew))

    [row] = rows(db_path, "SELECT event_ts, client_ts, received_at, clock_skew_ms FROM events")
    assert abs(row["clock_skew_ms"] - 2 * 3600 * 1000) < 5000
    event_ts = datetime.fromisoformat(row["event_ts"])
    assert abs((event_ts - happened).total_seconds()) < 5
    assert row["client_ts"] != row["event_ts"]


def test_correct_clock_never_puts_events_after_receipt():
    received = datetime(2026, 12, 19, 10, 0, tzinfo=timezone.utc)
    corrected, skew = correct_clock(received + timedelta(minutes=5), received, received)
    assert corrected == received
    assert skew == 0


def test_without_sent_at_client_time_is_kept(client, db_path):
    body = {"batch": [make_event()]}
    client.post("/v1/batch", content=json.dumps(body))
    [row] = rows(db_path, "SELECT event_ts, client_ts, clock_skew_ms FROM events")
    assert row["event_ts"] == row["client_ts"]
    assert row["clock_skew_ms"] is None


# ------------------------------------------------------------------ the plan itself

def test_real_plan_loads():
    plan = load_plan(PLAN)
    assert plan.version == 1
    assert len(plan.events) == 8


def test_broken_plan_stops_startup(tmp_path):
    bad = tmp_path / "plan.yaml"
    bad.write_text(
        "version: 1\n"
        "events:\n"
        "  signup_complete:\n"
        "    properties:\n"
        "      Method: { type: text, required: yes }\n"
        "  Notebook Clicked:\n"
        "    description: ok\n"
        "    properties:\n"
        "      destination: { type: enum, required: true }\n",
        encoding="utf-8",
    )
    with pytest.raises(PlanError) as err:
        load_plan(bad)
    text = "\n".join(err.value.problems)
    assert 'signup_complete": name must be Title Case' in text
    assert "needs a description" in text
    assert "'Method': name must be snake_case" in text
    assert "type must be one of" in text
    assert "enum needs a non-empty list" in text


# ------------------------------------------------------------------ export (for the dashboard)

def test_export_is_off_without_a_token(client):
    assert client.get("/v1/export.db").status_code == 404


def test_export_needs_the_right_token(settings):
    settings.export_token = "s3cret-token"
    c = TestClient(create_app(settings))
    assert c.get("/v1/export.db").status_code == 401
    assert c.get("/v1/export.db", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_export_returns_a_working_copy_of_the_database(settings, tmp_path):
    settings.export_token = "s3cret-token"
    c = TestClient(create_app(settings))
    send(c, make_event(), make_event("Sign Up", {}))
    res = c.get("/v1/export.db", headers={"Authorization": "Bearer s3cret-token"})
    assert res.status_code == 200
    assert res.headers["cache-control"] == "no-store"
    copy = tmp_path / "copy.db"
    copy.write_bytes(res.content)
    assert len(rows(copy, "SELECT * FROM events")) == 1
    assert len(rows(copy, "SELECT * FROM rejected_events")) == 1


# ------------------------------------------------------------------ mounted inside another WSGI app

def test_works_mounted_under_a_prefix_in_a_wsgi_app(settings):
    """How it runs on PythonAnywhere: inside the UTM builder's Flask app, under /api."""
    from a2wsgi import ASGIMiddleware
    from werkzeug.middleware.dispatcher import DispatcherMiddleware
    from werkzeug.test import Client

    def host_app(environ, start_response):  # stands in for the UTM builder
        start_response("200 OK", [("Content-Type", "text/plain")])
        return [b"utm builder"]

    app = DispatcherMiddleware(host_app, {"/api": ASGIMiddleware(create_app(settings))})
    c = Client(app)
    assert c.get("/").get_data() == b"utm builder"  # the host app is untouched
    assert c.get("/api/health").json["status"] == "ok"
    body = json.dumps({"batch": [make_event()], "sent_at": iso(datetime.now(timezone.utc))})
    res = c.post("/api/v1/batch", data=body, headers={"Content-Type": "text/plain", "Origin": ORIGIN})
    assert res.status_code == 200
    assert res.json["accepted"] == 1
    assert res.headers["Access-Control-Allow-Origin"] == ORIGIN


# ------------------------------------------------------------------ tracked redirects

def test_tracked_redirect_records_then_redirects(client, db_path):
    res = client.get("/v1/r/ab_calculator_github?pmt_aid=anon-9&pmt_sid=sess-9", follow_redirects=False,
                     headers={"User-Agent": "Mozilla/5.0"})
    assert res.status_code == 302
    assert res.headers["location"] == "https://github.com/danish13-stack/ab-test-calculator"
    [row] = rows(db_path, "SELECT event, anonymous_id, session_id, properties FROM events")
    assert (row["event"], row["anonymous_id"], row["session_id"]) == ("Notebook Clicked", "anon-9", "sess-9")
    assert json.loads(row["properties"])["location"] == "calculator"


def test_tracked_redirect_only_goes_to_allowlisted_places(client):
    assert client.get("/v1/r/evil?to=https://phish.example", follow_redirects=False).status_code == 404


def test_tracked_redirect_ignores_bots_and_head(client, db_path):
    client.get("/v1/r/ab_calculator_github", follow_redirects=False, headers={"User-Agent": "LinkedInBot/1.0"})
    client.head("/v1/r/ab_calculator_github", follow_redirects=False)
    assert rows(db_path, "SELECT * FROM events") == []


def test_a_link_that_breaks_the_plan_stops_startup(settings, tmp_path):
    bad = tmp_path / "links.yaml"
    bad.write_text("x:\n  url: http://example.com\n  event: Notebook Clicked\n"
                   "y:\n  url: https://example.com\n  event: Notebook Clicked\n  properties: {project_id: nope}\n",
                   encoding="utf-8")
    settings.links_path = bad
    with pytest.raises(PlanError) as err:
        create_app(settings)
    text = "\n".join(err.value.problems)
    assert "url must start with https://" in text
    assert "destination is required" in text and "project_id" in text
