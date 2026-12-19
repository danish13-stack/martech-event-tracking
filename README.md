# Event Tracking SDK + Tracking Plan

Week 3 of my Martech build series: a mini Segment/Mixpanel, built to understand
why event data is messy and what a tracking plan actually prevents.

**Status:** in progress. Tracking plan v1 and SDK done; collector next.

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

## Running the tests

```bash
cd sdk && npm install && npm test
```

## Demo

Serve the repo (`python -m http.server 8765`) and open `http://localhost:8765/demo/`.
It fires valid and deliberately bad events and shows each batch as it goes out.
