# Event Tracking SDK + Tracking Plan

Week 3 of my Martech build series: a mini Segment/Mixpanel, built to understand
why event data is messy and what a tracking plan actually prevents.

**Status:** in progress. Tracking plan v1, SDK and collector done; dashboard next.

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

## Using the SDK

```html
<script src="tracker.js"></script>
<script>
  pmTracker.init({ endpoint: 'https://your-collector/v1/batch' });
  pmTracker.page({ page_type: 'home' });
  pmTracker.track('Notebook Clicked', { project_id: 'rfm_segmentation', destination: 'github', location: 'portfolio' });
  pmTracker.identify(hashedEmail);   // links this browser's anonymous_id to the user
</script>
```

## Running the collector

```bash
python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt   # macOS/Linux: .venv/bin/pip
uvicorn collector.app:create_app --factory --port 8000
```

| Env var | Default | What it does |
|---|---|---|
| `TRACKING_PLAN` | `tracking_plan.yaml` | The plan to validate against |
| `EVENTS_DB` | `events.db` | SQLite file |
| `ALLOWED_ORIGINS` | `*` | Comma-separated sites allowed to send events. Set this in production |
| `MAX_BODY_BYTES` | `524288` | Larger requests get a 413 |
| `MAX_BATCH_EVENTS` | `100` | More events per request get a 413 |
| `ALLOW_UNKNOWN_PROPERTIES` | `false` | Reject properties that aren't in the plan |

`POST /v1/batch` answers with what happened to each event:

```json
{"accepted": 1, "rejected": 1, "duplicates": 0, "results": [
  {"event_id": "…", "status": "accepted"},
  {"event_id": "…", "status": "rejected", "reason_code": "unknown_event",
   "reason": "\"notebook_clicked\" is not in the tracking plan (did you mean \"Notebook Clicked\"?)"}]}
```

## Running the tests

```bash
cd sdk && npm install && npm test        # SDK: 35 tests
.venv/Scripts/python -m pytest collector  # collector: 48 tests
```

## Demo

Start the collector, serve the repo (`python -m http.server 8765`) and open
`http://localhost:8765/demo/`. It fires valid and deliberately bad events and shows
each batch and the collector's answer.
