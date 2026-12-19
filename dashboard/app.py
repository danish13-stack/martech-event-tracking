"""Event tracking dashboard.

    streamlit run dashboard/app.py                       # reads events.db
    EVENTS_DB=sample_events.db streamlit run dashboard/app.py

Deployed (Streamlit Cloud), it reads the collector's export instead. Settings come
from Streamlit secrets or environment variables:
    EXPORT_URL        https://<host>/api/v1/export.db
    EXPORT_TOKEN      the collector's EXPORT_TOKEN
    DASHBOARD_PUBLIC  "true" hides raw payloads, ids and file names: aggregates only
"""
from __future__ import annotations

import os
import sys
import tempfile
import urllib.request
from datetime import timedelta
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # so `streamlit run dashboard/app.py` can import the packages

from collector.plan import load_plan  # noqa: E402
from dashboard import metrics as m  # noqa: E402

st.set_page_config(page_title="Event tracking dashboard", layout="wide")


def setting(name: str, default=None):
    """Streamlit secrets first (Streamlit Cloud), then environment variables."""
    try:
        if name in st.secrets:
            return st.secrets[name]
    except Exception:  # no secrets file
        pass
    return os.environ.get(name, default)


DB_PATH = Path(setting("EVENTS_DB", ROOT / "events.db"))
PLAN_PATH = Path(setting("TRACKING_PLAN", ROOT / "tracking_plan.yaml"))
EXPORT_URL = setting("EXPORT_URL")
PUBLIC = str(setting("DASHBOARD_PUBLIC", "false")).lower() == "true"

# Categorical slots in fixed order, from a palette validated for colour-blind
# separation and contrast in each mode (dark steps checked against Streamlit's dark
# surface). Each event keeps its colour whatever the filter: colour follows the
# event, not its rank.
THEMES = {
    "light": {"slots": ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"],
              "surface": "#ffffff", "grid": "#e6e6e6", "text": "#666666"},
    "dark": {"slots": ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"],
             "surface": "#171614", "grid": "#33312e", "text": "#9c9c9c"},
}
THEME = THEMES["dark" if getattr(st.context.theme, "type", None) == "dark" else "light"]
SLOTS = THEME["slots"]
PRIMARY = SLOTS[0]


@st.cache_data(ttl=30, show_spinner=False)
def load(db_path: str, mtime: float):
    return m.load(db_path)


@st.cache_data(ttl=300, show_spinner="Fetching the latest events…")
def load_remote(url: str, token: str):
    """Download the collector's snapshot (at most every 5 minutes) and read it."""
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}",
                                               "User-Agent": "pm-tracker-dashboard"})
    with urllib.request.urlopen(req, timeout=30) as res, \
            tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        f.write(res.read())
        path = f.name
    try:
        return m.load(path)
    finally:
        os.unlink(path)


def pct(x, digits=0):
    return "–" if x is None or pd.isna(x) else f"{x:.{digits}%}"


def show(chart: alt.Chart, height: int) -> None:
    """Streamlit sizes the chart element from its own height argument, not from the
    chart spec: without it, a chart with only a few bars gets squashed flat."""
    st.altair_chart(base(chart.properties(height=height)), height=height + 60, width="stretch")


def base(chart: alt.Chart) -> alt.Chart:
    return chart.configure_axis(grid=True, gridColor=THEME["grid"], domain=False, tickColor=THEME["grid"],
                                labelColor=THEME["text"], titleColor=THEME["text"],
                                labelFontSize=12, titleFontSize=12, titleFontWeight="normal") \
        .configure_view(stroke=None) \
        .configure_legend(labelFontSize=12, labelColor=THEME["text"], orient="top", columns=3,
                          labelLimit=200, symbolType="square")


# ------------------------------------------------------------------ data

st.title("Event tracking")
st.caption("Week 3 of the Martech build series: every event checked against the tracking plan, "
           "nothing silently dropped.")

plan_events = list(load_plan(PLAN_PATH).events)
colour_scale = alt.Scale(domain=plan_events, range=SLOTS[: len(plan_events)])

if EXPORT_URL:
    try:
        events_all, rejected_all = load_remote(EXPORT_URL, setting("EXPORT_TOKEN", ""))
    except Exception as e:  # noqa: BLE001
        st.error("Couldn't fetch the latest events from the collector. Try again in a minute."
                 + ("" if PUBLIC else f"  \n`{type(e).__name__}: {e}`"))
        st.stop()
    source_label = "collector export (refreshes every 5 min)"
elif DB_PATH.exists():
    events_all, rejected_all = load(str(DB_PATH), DB_PATH.stat().st_mtime)
    source_label = f"`{DB_PATH.name}`"
else:
    st.info(f"No database at `{DB_PATH}` yet. Start the collector and send some events, or create "
            "sample data with `python -m dashboard.seed_sample_data` and run with "
            "`EVENTS_DB=sample_events.db`.")
    st.stop()

if m.has_sample_data(events_all, rejected_all):
    st.warning("**Sample data.** This database contains events made by the seed script, not real "
               "visitors. Don't quote these numbers.", icon="⚠️")

if events_all.empty and rejected_all.empty:
    st.info("The database is empty. Events will show up here as soon as the collector receives some.")
    st.stop()

times = pd.concat([events_all["event_ts"], rejected_all["received_at"]])
first_day, last_day = times.min().date(), times.max().date()

with st.sidebar:
    st.header("Filters")
    default_start = max(first_day, last_day - timedelta(days=13))
    picked = st.date_input("Date range (UTC)", value=(default_start, last_day),
                           min_value=first_day, max_value=last_day)
    start_day, end_day = (picked if isinstance(picked, tuple) and len(picked) == 2 else (picked, picked)) \
        if picked else (default_start, last_day)
    hide_local = st.checkbox("Hide local test traffic", value=True,
                             help="Drops events from pages on localhost / 127.0.0.1 (the demo page, dev runs).")
    st.divider()
    st.caption(f"Data: {source_label}  \nPlan: `{PLAN_PATH.name}` ({len(plan_events)} events)")
    if st.button("Refresh now"):
        st.cache_data.clear()
        st.rerun()

start = pd.Timestamp(start_day, tz="UTC")
end = pd.Timestamp(end_day, tz="UTC") + pd.Timedelta(days=1)
events, rejected = m.filter_range(events_all, rejected_all, start, end, hide_local)
q = m.quality(events, rejected)
ident = m.identity_summary(events) if not events.empty else {"browsers": 0, "people": 0, "known_people": 0,
                                                             "merged_away": 0}

# ------------------------------------------------------------------ headline numbers

c1, c2, c3, c4 = st.columns(4)
c1.metric("Events accepted", f"{q['accepted']:,}")
c2.metric("People", f"{ident['people']:,}",
          help="Browsers, merged into one person where identify() linked them to the same user.")
c3.metric("Acceptance rate", pct(q["acceptance_rate"], 1),
          help="Accepted ÷ (accepted + rejected). Duplicates aren't counted as either.")
c4.metric("Rejected", f"{q['rejected']:,}", help="Failed the tracking plan. Listed below with the reason.")

# ------------------------------------------------------------------ volume

st.subheader("Event volume")
freq = m.pick_freq(start, end)
vol = m.volume(events, freq)
if vol.empty:
    st.caption("No events in this range.")
else:
    bucket_title = "Hour (UTC)" if freq == "h" else "Day (UTC)"
    # The browser would show times in the viewer's own time zone; everything here is UTC,
    # so the time units, the scale and the tooltip text are all pinned to UTC.
    vol = vol.assign(when=vol["bucket"].dt.strftime("%d %b %H:00 UTC" if freq == "h" else "%d %b %Y"))
    # 2px surface-coloured stroke = the gap between stacked segments
    chart = alt.Chart(vol).mark_bar(stroke=THEME["surface"], strokeWidth=2).encode(
        x=alt.X("bucket:T", title=bucket_title,
                timeUnit="utcyearmonthdatehours" if freq == "h" else "utcyearmonthdate",
                scale=alt.Scale(type="utc"),
                axis=alt.Axis(tickCount="hour" if freq == "h" else "day",
                              format="%d %b %H:%M" if freq == "h" else "%d %b", labelOverlap=True)),
        y=alt.Y("sum(count):Q", title="Events"),
        color=alt.Color("event:N", scale=colour_scale, title=None, sort=plan_events),
        order=alt.Order("event_order:Q"),
        tooltip=[alt.Tooltip("when:N", title=bucket_title), alt.Tooltip("event:N", title="Event"),
                 alt.Tooltip("sum(count):Q", title="Events")],
    ).transform_calculate(
        event_order=f"indexof({plan_events!r}, datum.event)"
    )
    show(chart, 300)
    with st.expander("Table view"):
        st.dataframe(vol.pivot_table(index="bucket", columns="event", values="count", fill_value=0)
                     .reindex(columns=[e for e in plan_events if e in set(vol["event"])]),
                     width="stretch")

# ------------------------------------------------------------------ funnel + traffic

st.subheader("Funnel")
st.caption("People who did each step, in this order. A step only counts if it came after the one before.")
f = m.funnel(events)
f["label"] = [f"{p:,}  ·  {pct(r)} of step 1" if i else f"{p:,}"
              for i, (p, r) in enumerate(zip(f["people"], f["pct_of_first"]))]
bars = alt.Chart(f).mark_bar(color=PRIMARY, cornerRadiusEnd=4, height=28).encode(
    y=alt.Y("step:N", sort=list(f["step"]), title=None, axis=alt.Axis(labelFontSize=13, labelLimit=200)),
    # headroom so the direct labels at the bar ends aren't clipped
    x=alt.X("people:Q", title="People", axis=alt.Axis(tickMinStep=1),
            scale=alt.Scale(domainMax=max(1, int(f["people"].max() * 1.35)))),
    tooltip=[alt.Tooltip("step:N", title="Step"), alt.Tooltip("people:Q", title="People", format=","),
             alt.Tooltip("pct_of_first:Q", title="% of step 1", format=".0%"),
             alt.Tooltip("pct_of_previous:Q", title="% of previous step", format=".0%")],
)
text = bars.mark_text(align="left", dx=6, fontSize=13, color=THEME["text"]).encode(text="label:N")
show(bars + text, 170)
worst = f.iloc[1:].sort_values("pct_of_previous").iloc[0] if len(f) > 1 else None
if worst is not None and f["people"].iloc[0] and worst["pct_of_previous"] < 1:
    st.caption(f"Biggest drop: into **{worst['step']}**, where {pct(worst['pct_of_previous'])} of the "
               "previous step continue.")

st.subheader("Traffic by post")
st.caption("Sessions by where they came from: the post's `utm_content`, else the referring site.")
t = m.traffic_by_source(events)
if t.empty:
    st.caption("No sessions in this range.")
else:
    top = t.head(10)
    chart = alt.Chart(top).mark_bar(color=PRIMARY, cornerRadiusEnd=4).encode(
        y=alt.Y("source:N", sort=list(top["source"]), title=None, axis=alt.Axis(labelLimit=240),
                scale=alt.Scale(paddingInner=0.35)),
        x=alt.X("sessions:Q", title="Sessions", axis=alt.Axis(tickMinStep=1)),
        tooltip=[alt.Tooltip("source:N", title="Source"), alt.Tooltip("sessions:Q", title="Sessions"),
                 alt.Tooltip("people:Q", title="People"),
                 alt.Tooltip("calculator_sessions:Q", title="Opened calculator"),
                 alt.Tooltip("notebook_sessions:Q", title="Clicked a notebook"),
                 alt.Tooltip("notebook_rate:Q", title="Notebook rate", format=".0%")],
    )
    show(chart, max(90, 40 * len(top)))
    st.dataframe(
        t.assign(notebook_rate=t["notebook_rate"] * 100).rename(columns={"source": "Source", "sessions": "Sessions", "people": "People",
                          "calculator_sessions": "Calculator", "notebook_sessions": "Notebook",
                          "notebook_rate": "Notebook rate"}),
        hide_index=True, width="stretch",
        column_config={"Notebook rate": st.column_config.NumberColumn(format="%.0f%%")},
    )

# ------------------------------------------------------------------ data quality

st.subheader("Data quality")
d1, d2, d3, d4 = st.columns(4)
d1.metric("Rejected events", f"{q['rejected']:,}")
d2.metric("Duplicates", f"{q['duplicates']:,}", help="Same event_id sent twice (retries, beacons). "
          f"Stored once. Duplicate rate: {pct(q['duplicate_rate'], 1)}.")
d3.metric("Clock skew", pct(q["skewed_share"], 1),
          help="Share of events whose browser clock was off from ours by more than a minute. Their times are corrected on ingest.")
d4.metric("Identities", f"{ident['known_people']:,}",
          help=f"identify() calls linked {ident['browsers']:,} browsers into {ident['people']:,} people.")

# Duplicates are the dedupe working, not something to fix, so they stay out of this list.
reasons = m.rejection_reasons(rejected[rejected["reason_code"] != "duplicate_event_id"])
if reasons.empty:
    st.success("No rejected events in this range.")
else:
    st.markdown("**What to fix**: events that failed the tracking plan, grouped by reason and event "
                "name, most common first.")
    st.dataframe(
        reasons.rename(columns={"reason_code": "Reason", "event": "Event", "count": "Count", "example": "Example"}),
        hide_index=True, width="stretch",
    )
if not rejected.empty and not PUBLIC:  # raw payloads carry visitor ids and user agents
    with st.expander(f"Latest rejected and duplicate events ({len(rejected):,})"):
        latest = rejected.sort_values("received_at", ascending=False).head(200)
        st.dataframe(
            latest[["received_at", "event", "reason_code", "reason", "event_id", "library_version", "payload"]]
            .rename(columns={"received_at": "Received (UTC)", "event": "Event", "reason_code": "Reason code",
                             "reason": "Reason", "event_id": "Event ID", "library_version": "SDK",
                             "payload": "Payload as received"}),
            hide_index=True, width="stretch",
        )
