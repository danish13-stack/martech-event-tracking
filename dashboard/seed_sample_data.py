"""Fill a SEPARATE database with clearly labelled sample data, to build and test the
dashboard before real traffic exists.

Every event is tagged library.name = "pm-tracker-sample", and the dashboard shows a
warning whenever it sees that tag. These numbers are made up: never post them.

The events go through the real collector code (validation, dedupe, clock-skew
correction), including some deliberately messy ones, so the data-quality panel
has something to show.

    python -m dashboard.seed_sample_data            # writes sample_events.db
    EVENTS_DB=sample_events.db streamlit run dashboard/app.py
"""
from __future__ import annotations

import argparse
import random
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from collector.app import Settings, ingest
from collector.db import fmt_ts, init
from collector.plan import load_plan
from dashboard.metrics import SAMPLE_LIBRARY

ROOT = Path(__file__).resolve().parent.parent
SITE = "https://danishkhan.example"

# source -> (share of visitors, campaign content, referrer, P(opens calculator), P(clicks notebook))
SOURCES = {
    "week1_ab_calculator": (0.22, "week1_ab_calculator", "https://www.linkedin.com/", 0.70, 0.30),
    "week2_rfm_segmentation": (0.28, "week2_rfm_segmentation", "https://www.linkedin.com/", 0.25, 0.45),
    "week3_event_sdk": (0.18, "week3_event_sdk", "https://www.linkedin.com/", 0.20, 0.35),
    "direct": (0.17, None, None, 0.30, 0.20),
    "google": (0.10, None, "https://www.google.com/", 0.35, 0.25),
    "github": (0.05, None, "https://github.com/", 0.15, 0.55),
}
PROJECTS = ["waze_churn", "kkbox_churn", "ab_calculator", "rfm_segmentation", "utm_builder", "event_sdk"]


def make_session(rng: random.Random, anon: str, user: str | None, start: datetime, source: str,
                 skew: timedelta) -> list[dict]:
    share, content, referrer, p_calc, p_notebook = SOURCES[source]
    session_id = str(uuid.UUID(int=rng.getrandbits(128)))
    campaign = ({"source": "linkedin", "medium": "social", "campaign": "martech_series", "content": content}
                if content else {})
    t = start
    events = []

    def add(type_, name, props, path="/", **extra):
        nonlocal t
        t += timedelta(seconds=rng.randint(5, 120))
        events.append({
            "event_id": str(uuid.UUID(int=rng.getrandbits(128))),
            "type": type_, "event": name, "anonymous_id": anon, "user_id": user,
            "timestamp": fmt_ts(t + skew),  # the visitor's clock, which may be wrong
            "context": {
                "session_id": session_id, "campaign": campaign, "referrer": referrer,
                "page": {"url": SITE + path, "path": path, "title": "Danish Khan"},
                "library": {"name": SAMPLE_LIBRARY, "version": "0.1.0"},
            },
            "properties": props, **extra,
        })

    add("page", "Page Viewed", {"path": "/", "title": "Danish Khan", "page_type": "home"})
    if rng.random() < 0.55:
        project = "ab_calculator" if rng.random() < p_calc else rng.choice(PROJECTS)
        add("track", "Project Card Clicked", {"project_id": project, "position": PROJECTS.index(project) + 1,
                                              **({"week": 1} if project == "ab_calculator" else {})})
    if rng.random() < p_calc:
        add("track", "Calculator Opened", {"entry_point": "linkedin_post" if content else "portfolio_card"},
            path="/calculator")
        if rng.random() < 0.6:
            n = rng.choice([1200, 3763, 5100, 9800])
            bad_type = rng.random() < 0.04  # an old calculator build sent the formatted string
            add("track", "Sample Size Calculated", {
                "baseline_rate": 0.30, "mde": 0.10, "mde_type": "relative", "alpha": 0.05, "power": 0.8,
                "sample_size_per_arm": f"{n:,}" if bad_type else n, "used_example": rng.random() < 0.5},
                path="/calculator")
        if rng.random() < 0.3:
            add("track", "Test Result Analyzed", {
                "verdict": rng.choice(["significant_win", "inconclusive", "inconclusive", "srm_failed"]),
                "srm_detected": False, "p_value": round(rng.random(), 3), "total_n": 7600,
                "used_example": True}, path="/calculator")
        if rng.random() < p_notebook:
            add("track", "Notebook Clicked", {"project_id": "ab_calculator", "destination": "github",
                                              "location": "calculator"}, path="/calculator")
    elif rng.random() < p_notebook:
        props = {"project_id": rng.choice(PROJECTS), "destination": rng.choice(["github", "github", "colab"]),
                 "location": "portfolio"}
        if rng.random() < 0.05:
            del props["destination"]  # a button wired up without the property
        add("track", "Notebook Clicked", props)
    if rng.random() < 0.04:
        add("track", "Contact Clicked", {"channel": rng.choice(["linkedin", "email"]), "location": "footer"})
    if user is None and rng.random() < 0.05:
        if rng.random() < 0.25:
            add("track", "signup_complete", {"source": "portfolio"})  # the legacy name, still firing somewhere
        else:
            add("track", "Newsletter Subscribed", {"source": "portfolio"})
            user = f"u_{uuid.UUID(int=rng.getrandbits(128)).hex[:10]}"
            add("identify", None, {}, user_id=user, traits={"subscribed": True})
    return events, t, user


def seed(db_path: Path, visitors: int, days: int, seed_value: int) -> None:
    rng = random.Random(seed_value)
    settings = Settings(plan_path=ROOT / "tracking_plan.yaml", db_path=db_path)
    plan = load_plan(settings.plan_path)
    init(db_path)
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    names, weights = list(SOURCES), [v[0] for v in SOURCES.values()]
    totals = {"accepted": 0, "rejected": 0, "duplicates": 0}

    for _ in range(visitors):
        anon = str(uuid.UUID(int=rng.getrandbits(128)))
        user = None
        # Most visitors' clocks are right; a few are hours off (wrong timezone set as local time).
        skew = timedelta(hours=rng.choice([-5, 3, 9])) if rng.random() < 0.03 else timedelta(seconds=rng.randint(-2, 2))
        first = now - timedelta(days=days) + timedelta(seconds=rng.randint(0, days * 86400 - 3600))
        # Posts get most of their traffic in the first two days after they go out.
        for s in range(1 if rng.random() < 0.75 else rng.randint(2, 3)):
            start = first + timedelta(days=s * rng.uniform(0.5, 3))
            if start >= now:
                break
            source = rng.choices(names, weights)[0] if s == 0 else rng.choice(["direct", source])
            events, end, user = make_session(rng, anon, user, start, source, skew)
            received = min(end + timedelta(seconds=1), now)
            sent_at = received + skew
            batches = [events]
            if rng.random() < 0.02:
                batches.append(events[-2:])  # response lost, SDK resent the tail
            for batch in batches:
                result = ingest(settings, plan, batch, sent_at, received)
                for k in totals:
                    totals[k] += result[k]
    print(f"{db_path}: {totals} (sample data, tagged {SAMPLE_LIBRARY!r})")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", type=Path, default=ROOT / "sample_events.db")
    p.add_argument("--visitors", type=int, default=600)
    p.add_argument("--days", type=int, default=14)
    p.add_argument("--seed", type=int, default=3)
    p.add_argument("--fresh", action="store_true", help="delete the database first")
    a = p.parse_args()
    if a.fresh and a.db.exists():
        a.db.unlink()
    seed(a.db, a.visitors, a.days, a.seed)
