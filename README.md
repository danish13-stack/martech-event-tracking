# Event Tracking SDK + Tracking Plan

Week 3 of my Martech build series: a mini Segment/Mixpanel, built to understand
why event data is messy and what a tracking plan actually prevents.

**Status:** in progress. Tracking plan under review.

## Pieces

| Folder | What it is |
|---|---|
| `tracking_plan.yaml` | Source of truth: event names, required properties, types |
| `sdk/` | Vanilla JS tracker: `track`, `identify`, `page`, UTM capture, batching, retry, beacon |
| `collector/` | FastAPI + SQLite: validates every event against the plan; rejects, never drops |
| `integrations/` | Small Python client for the Streamlit A/B calculator |
| `dashboard/` | Streamlit: volume, funnel, traffic by post, rejected events |
| `demo/` | Page that fires sample events, including deliberately bad ones |

No third-party analytics libraries. The point is to build it.
