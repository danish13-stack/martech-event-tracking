"""The numbers behind the dashboard, as plain pandas functions (tested separately).

Definitions that matter:
- A *person* is the user_id if this anonymous_id was ever linked to one by
  identify(), otherwise the anonymous_id. So the merge works backwards too:
  what someone did before they subscribed counts toward the same person.
- A funnel step only counts if it happened AFTER the previous step.
- A session's source is its landing campaign: utm_content if present, else the
  referring site, else "direct". The SDK keeps one campaign per session.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd

FUNNEL_STEPS = ["Page Viewed", "Calculator Opened", "Notebook Clicked"]
SAMPLE_LIBRARY = "pm-tracker-sample"  # what the seed script writes, so sample data is never mistaken for real
LOCAL_HOSTS = ("localhost", "127.0.0.1", "[::1]")


# ------------------------------------------------------------------ loading

def load(db_path: str | Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(events, rejected_events), read-only."""
    uri = f"file:{Path(db_path).as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        events = pd.read_sql_query(
            "SELECT event_id, type, event, anonymous_id, user_id, session_id, event_ts, received_at, "
            "clock_skew_ms, utm_source, utm_medium, utm_campaign, utm_content, referrer, page_path, "
            "page_url, library_version, json_extract(context, '$.library.name') AS library_name "
            "FROM events", conn)
        rejected = pd.read_sql_query(
            "SELECT received_at, event_id, event, anonymous_id, reason_code, reason, payload, "
            "library_version, json_extract(payload, '$.context.library.name') AS library_name "
            "FROM rejected_events", conn)
    finally:
        conn.close()
    for df, col in ((events, "event_ts"), (events, "received_at"), (rejected, "received_at")):
        df[col] = pd.to_datetime(df[col], utc=True, format="ISO8601")
    return events, rejected


def is_local(url) -> bool:
    if not isinstance(url, str) or not url:
        return False
    try:
        return (urlparse(url).hostname or "") in {h.strip("[]") for h in LOCAL_HOSTS}
    except ValueError:
        return False


def filter_range(events: pd.DataFrame, rejected: pd.DataFrame, start, end, hide_local: bool = True):
    """Keep [start, end) by event time (rejected: by receive time) and optionally drop local test traffic."""
    ev = events[(events["event_ts"] >= start) & (events["event_ts"] < end)]
    rj = rejected[(rejected["received_at"] >= start) & (rejected["received_at"] < end)]
    if hide_local:
        ev = ev[~ev["page_url"].map(is_local)]
    return ev, rj


# ------------------------------------------------------------------ identity

def with_person(events: pd.DataFrame) -> pd.DataFrame:
    """Add a `person` column: the linked user_id if the anonymous_id was ever identified."""
    links = (events.dropna(subset=["user_id"])
             .sort_values("event_ts")
             .drop_duplicates("anonymous_id", keep="last")  # latest identify wins
             .set_index("anonymous_id")["user_id"])
    out = events.copy()
    out["person"] = out["user_id"].fillna(out["anonymous_id"].map(links)).fillna(out["anonymous_id"])
    return out


def identity_summary(events: pd.DataFrame) -> dict:
    ev = with_person(events)
    browsers = ev["anonymous_id"].nunique()
    people = ev["person"].nunique()
    known = ev.loc[ev["type"] == "identify", "user_id"].nunique()
    return {"browsers": browsers, "people": people, "known_people": known,
            "merged_away": browsers - people}


# ------------------------------------------------------------------ volume

def volume(events: pd.DataFrame, freq: str) -> pd.DataFrame:
    """Event counts per time bucket and event name (identify calls excluded)."""
    ev = events[events["type"] != "identify"]
    if ev.empty:
        return pd.DataFrame(columns=["bucket", "event", "count"])
    out = (ev.assign(bucket=ev["event_ts"].dt.floor(freq))
           .groupby(["bucket", "event"]).size().rename("count").reset_index())
    return out


def pick_freq(start, end) -> str:
    return "h" if (end - start) <= pd.Timedelta(days=3) else "D"


# ------------------------------------------------------------------ funnel

def funnel(events: pd.DataFrame, steps=FUNNEL_STEPS) -> pd.DataFrame:
    """People who did each step, in order. Step n counts only if it came after step n-1."""
    ev = with_person(events)
    reached = None  # person -> time they reached the previous step
    rows = []
    for i, step in enumerate(steps):
        times = ev.loc[ev["event"] == step, ["person", "event_ts"]]
        if reached is not None:
            times = times.merge(reached.rename("prev_ts").reset_index(), on="person")
            times = times[times["event_ts"] >= times["prev_ts"]]
        reached = times.groupby("person")["event_ts"].min()
        rows.append({"step": step, "order": i + 1, "people": len(reached)})
    df = pd.DataFrame(rows)
    first = df["people"].iloc[0] if len(df) else 0
    people = df["people"].tolist()
    df["pct_of_first"] = [p / first if first else 0.0 for p in people]
    df["pct_of_previous"] = [
        (1.0 if first else 0.0) if i == 0 else (p / people[i - 1] if people[i - 1] else 0.0)
        for i, p in enumerate(people)
    ]
    return df


# ------------------------------------------------------------------ traffic by post

def _host(url) -> str | None:
    try:
        h = urlparse(url).hostname if isinstance(url, str) else None
    except ValueError:
        return None
    return h[4:] if h and h.startswith("www.") else h


def session_source(row) -> str:
    if isinstance(row["utm_content"], str) and row["utm_content"]:
        return row["utm_content"]
    host = _host(row["referrer"])
    return f"referral: {host}" if host else "direct"


def traffic_by_source(events: pd.DataFrame) -> pd.DataFrame:
    """Per source: sessions, people, and how many of those sessions reached each funnel step."""
    ev = with_person(events[events["session_id"].notna()])
    cols = ["source", "sessions", "people", "calculator_sessions", "notebook_sessions", "notebook_rate"]
    if ev.empty:
        return pd.DataFrame(columns=cols)
    first = ev.sort_values("event_ts").drop_duplicates("session_id")[["session_id", "utm_content", "referrer"]]
    first["source"] = first.apply(session_source, axis=1)
    ev = ev.merge(first[["session_id", "source"]], on="session_id")

    def sessions_with(name):
        return ev[ev["event"] == name].groupby("source")["session_id"].nunique()

    out = pd.DataFrame({
        "sessions": ev.groupby("source")["session_id"].nunique(),
        "people": ev.groupby("source")["person"].nunique(),
        "calculator_sessions": sessions_with("Calculator Opened"),
        "notebook_sessions": sessions_with("Notebook Clicked"),
    }).fillna(0).astype(int)
    out["notebook_rate"] = out["notebook_sessions"] / out["sessions"]
    return out.reset_index().sort_values(["sessions", "source"], ascending=[False, True])[cols].reset_index(drop=True)


# ------------------------------------------------------------------ data quality

def quality(events: pd.DataFrame, rejected: pd.DataFrame) -> dict:
    invalid = rejected[rejected["reason_code"] != "duplicate_event_id"]
    dupes = rejected[rejected["reason_code"] == "duplicate_event_id"]
    accepted = len(events)
    judged = accepted + len(invalid)
    skew = events["clock_skew_ms"].dropna().abs()
    return {
        "accepted": accepted,
        "rejected": len(invalid),
        "duplicates": len(dupes),
        "acceptance_rate": accepted / judged if judged else None,
        "duplicate_rate": len(dupes) / (accepted + len(dupes)) if accepted + len(dupes) else None,
        "skewed_share": (skew > 60_000).mean() if len(skew) else None,  # clocks off by > 1 minute
    }


def rejection_reasons(rejected: pd.DataFrame) -> pd.DataFrame:
    """Reason code x event name, most common first: the fix-it list."""
    if rejected.empty:
        return pd.DataFrame(columns=["reason_code", "event", "count", "example"])
    return (rejected.fillna({"event": "(none)"})
            .groupby(["reason_code", "event"])
            .agg(count=("reason", "size"), example=("reason", "first"))
            .reset_index().sort_values(["count", "reason_code"], ascending=[False, True])
            .reset_index(drop=True))


def has_sample_data(events: pd.DataFrame, rejected: pd.DataFrame) -> bool:
    return bool((events["library_name"] == SAMPLE_LIBRARY).any() or (rejected["library_name"] == SAMPLE_LIBRARY).any())
