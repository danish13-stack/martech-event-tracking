import pandas as pd
import pytest

from dashboard import metrics as m

T0 = pd.Timestamp("2026-12-10T10:00:00Z")


def ev(event, anon, minutes=0, session="s1", type_="track", user=None, utm=None, referrer=None,
       url="https://danishkhan.example/", skew=None):
    return {
        "event_id": f"{anon}-{event}-{minutes}", "type": type_, "event": event, "anonymous_id": anon,
        "user_id": user, "session_id": session, "event_ts": T0 + pd.Timedelta(minutes=minutes),
        "received_at": T0 + pd.Timedelta(minutes=minutes), "clock_skew_ms": skew,
        "utm_source": None, "utm_medium": None, "utm_campaign": None, "utm_content": utm,
        "referrer": referrer, "page_path": "/", "page_url": url, "library_version": "0.1.0",
        "library_name": "pm-tracker",
    }


def frame(*rows):
    return pd.DataFrame(list(rows))


def rej(code, event="Sign Up"):
    return {"received_at": T0, "event_id": "x", "event": event, "anonymous_id": "a", "reason_code": code,
            "reason": f"{code} reason", "payload": "{}", "library_version": "0.1.0", "library_name": "pm-tracker"}


# ------------------------------------------------------------------ identity

def test_identify_merges_history_backwards():
    events = frame(
        ev("Page Viewed", "anon-A", 0),  # before they subscribed
        ev(None, "anon-A", 5, type_="identify", user="u1"),
        ev("Page Viewed", "anon-B", 10, user="u1"),  # same person, phone
    )
    people = m.with_person(events)["person"].tolist()
    assert people == ["u1", "u1", "u1"]
    assert m.identity_summary(events) == {"browsers": 2, "people": 1, "known_people": 1, "merged_away": 1}


def test_unlinked_visitors_stay_separate():
    events = frame(ev("Page Viewed", "a1"), ev("Page Viewed", "a2"))
    assert m.with_person(events)["person"].nunique() == 2


# ------------------------------------------------------------------ funnel

def test_funnel_counts_people_in_order():
    events = frame(
        # a1: full funnel
        ev("Page Viewed", "a1", 0), ev("Calculator Opened", "a1", 1), ev("Notebook Clicked", "a1", 2),
        # a2: stops after the calculator
        ev("Page Viewed", "a2", 0), ev("Calculator Opened", "a2", 3),
        # a3: page view only, viewed twice (counted once)
        ev("Page Viewed", "a3", 0), ev("Page Viewed", "a3", 9),
        # a4: clicked a notebook BEFORE opening the calculator: doesn't count for step 3
        ev("Page Viewed", "a4", 0), ev("Notebook Clicked", "a4", 1), ev("Calculator Opened", "a4", 2),
    )
    f = m.funnel(events)
    assert f["people"].tolist() == [4, 3, 1]
    assert f["pct_of_first"].tolist() == pytest.approx([1.0, 0.75, 0.25])
    assert f["pct_of_previous"].tolist() == pytest.approx([1.0, 0.75, 1 / 3])


def test_funnel_uses_merged_identity():
    # Opened the calculator on one browser, clicked the notebook on another after identifying.
    events = frame(
        ev("Page Viewed", "laptop", 0), ev("Calculator Opened", "laptop", 1),
        ev(None, "laptop", 2, type_="identify", user="u1"),
        ev("Notebook Clicked", "phone", 30, user="u1"),
    )
    assert m.funnel(events)["people"].tolist() == [1, 1, 1]


def test_empty_funnel():
    f = m.funnel(frame(ev("Contact Clicked", "a1")))
    assert f["people"].tolist() == [0, 0, 0]
    assert f["pct_of_first"].tolist() == [0.0, 0.0, 0.0]


# ------------------------------------------------------------------ traffic by post

def test_traffic_by_source_uses_the_landing_campaign():
    events = frame(
        ev("Page Viewed", "a1", 0, "s1", utm="week2_rfm"), ev("Notebook Clicked", "a1", 1, "s1", utm="week2_rfm"),
        ev("Page Viewed", "a2", 0, "s2", utm="week2_rfm"),
        ev("Page Viewed", "a3", 0, "s3", referrer="https://www.google.com/search"),
        ev("Calculator Opened", "a3", 1, "s3", referrer="https://www.google.com/search"),
        ev("Page Viewed", "a4", 0, "s4"),
    )
    t = m.traffic_by_source(events).set_index("source")
    assert t.loc["week2_rfm", "sessions"] == 2
    assert t.loc["week2_rfm", "notebook_sessions"] == 1
    assert t.loc["week2_rfm", "notebook_rate"] == pytest.approx(0.5)
    assert t.loc["referral: google.com", "calculator_sessions"] == 1
    assert t.loc["direct", "sessions"] == 1
    assert t.index[0] == "week2_rfm"  # most sessions first


# ------------------------------------------------------------------ volume, filters, quality

def test_volume_buckets_by_hour_and_skips_identify():
    events = frame(ev("Page Viewed", "a", 0), ev("Page Viewed", "a", 30), ev("Page Viewed", "a", 70),
                   ev(None, "a", 71, type_="identify", user="u"))
    v = m.volume(events, "h")
    assert v["count"].tolist() == [2, 1]
    assert set(v["event"]) == {"Page Viewed"}


def test_pick_freq():
    assert m.pick_freq(T0, T0 + pd.Timedelta(days=2)) == "h"
    assert m.pick_freq(T0, T0 + pd.Timedelta(days=14)) == "D"


def test_filter_hides_local_test_traffic_and_out_of_range():
    events = frame(ev("Page Viewed", "a", 0), ev("Page Viewed", "b", 0, url="http://127.0.0.1:8765/demo/"),
                   ev("Page Viewed", "c", 0, url="http://localhost:3000/"), ev("Page Viewed", "d", 60 * 24 * 5))
    rejected = frame(rej("unknown_event"))
    ev_f, rj_f = m.filter_range(events, rejected, T0 - pd.Timedelta(hours=1), T0 + pd.Timedelta(days=1))
    assert ev_f["anonymous_id"].tolist() == ["a"]
    assert len(rj_f) == 1
    ev_all, _ = m.filter_range(events, rejected, T0 - pd.Timedelta(hours=1), T0 + pd.Timedelta(days=1),
                               hide_local=False)
    assert len(ev_all) == 3


def test_quality_separates_invalid_from_duplicates():
    events = frame(*[ev("Page Viewed", f"a{i}", i, skew=(120_000 if i == 0 else 50)) for i in range(8)])
    rejected = frame(rej("unknown_event"), rej("wrong_type"), rej("duplicate_event_id"))
    q = m.quality(events, rejected)
    assert (q["accepted"], q["rejected"], q["duplicates"]) == (8, 2, 1)
    assert q["acceptance_rate"] == pytest.approx(0.8)
    assert q["duplicate_rate"] == pytest.approx(1 / 9)
    assert q["skewed_share"] == pytest.approx(1 / 8)


def test_rejection_reasons_most_common_first():
    rejected = frame(rej("wrong_type", "Sample Size Calculated"), rej("unknown_event", "signup_complete"),
                     rej("unknown_event", "signup_complete"))
    r = m.rejection_reasons(rejected)
    assert r.iloc[0][["reason_code", "event", "count"]].tolist() == ["unknown_event", "signup_complete", 2]


def test_sample_data_is_detected():
    events = frame(ev("Page Viewed", "a"))
    assert not m.has_sample_data(events, frame(rej("unknown_event")))
    events.loc[0, "library_name"] = m.SAMPLE_LIBRARY
    assert m.has_sample_data(events, frame(rej("unknown_event")))
