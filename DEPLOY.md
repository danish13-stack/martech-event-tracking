# Deploying Week 3

Four pieces, all free:

| Piece | Where | Repo |
|---|---|---|
| Collector | PythonAnywhere, **inside the existing UTM builder web app**, at `/api` | `martech-event-tracking` |
| Portfolio page (with the JS SDK) | GitHub Pages, `danish13-stack.github.io` | `danish13-stack.github.io` (local: `E:\Danish\portfolio`) |
| A/B calculator (with the Python client) | Streamlit Community Cloud (already live) | `ab-test-calculator`, branch `add-event-tracking` |
| Dashboard (public) | Streamlit Community Cloud | `martech-event-tracking` |

Replace `USERNAME` with your PythonAnywhere username everywhere below.

How the pieces talk:

```
portfolio (browser JS) ──POST /api/v1/batch──►┐
calculator (Python, server) ──POST────────────►├─ collector on PythonAnywhere ── events.db
calculator GitHub link ──GET /api/v1/r/…──────►┘          ▲
dashboard (Streamlit Cloud) ──GET /api/v1/export.db (token)┘
```

---

## 1. Push the repos

On GitHub, create two empty repos: **`martech-event-tracking`** and **`danish13-stack.github.io`**
(exactly that name: it's what makes it your GitHub Pages site). Then on your laptop:

```
cd E:\Danish\martech-event-tracking
git remote add origin https://github.com/danish13-stack/martech-event-tracking.git
git push -u origin main
```

Hold off on the portfolio until step 3 (it needs your username and LinkedIn URL first).

## 2. Collector on PythonAnywhere

The free plan allows one web app, and the UTM builder already uses it. The collector is
mounted inside it under `/api`, so the UTM builder keeps working exactly as before.

**2a. Get the code** (Bash console):

```
cd ~
git clone https://github.com/danish13-stack/martech-event-tracking.git
~/utm-builder/.venv/bin/pip install -r ~/martech-event-tracking/requirements-collector.txt
cd ~/martech-event-tracking && ~/utm-builder/.venv/bin/python -c "from collector.plan import load_plan; print(len(load_plan('tracking_plan.yaml').events), 'events in plan')"
```

(The collector shares the UTM builder's virtualenv: one web app = one virtualenv. It only
adds FastAPI, PyYAML and a2wsgi; Streamlit and pandas are **not** installed here.)

**2b. Create the export token** (the dashboard uses it to download the data):

```
python3 -c "import secrets; print(secrets.token_urlsafe(32))" > ~/.pmt_export_token
chmod 600 ~/.pmt_export_token
cat ~/.pmt_export_token      # copy it: you'll paste it into Streamlit Cloud in step 5
```

**2c. Edit the WSGI file** (Web tab → WSGI configuration file). Replace the last line,
`from utm_builder.app import app as application`, with:

```python
# --- Week 3 collector, mounted at /api inside the UTM builder ---
sys.path.insert(0, HOME + "/martech-event-tracking")
os.environ["EVENTS_DB"] = HOME + "/events.db"                 # outside the repo, so git pull never touches it
os.environ["SQLITE_JOURNAL_MODE"] = "DELETE"                  # PythonAnywhere's disk can't do WAL
os.environ["ALLOWED_ORIGINS"] = "https://danish13-stack.github.io"
with open(HOME + "/.pmt_export_token") as f:
    os.environ["EXPORT_TOKEN"] = f.read().strip()

from werkzeug.middleware.dispatcher import DispatcherMiddleware
from collector.wsgi import application as collector
from utm_builder.app import app as utm_app

application = DispatcherMiddleware(utm_app, {"/api": collector})
```

Click **Reload** on the Web tab, then check:

- `https://USERNAME.pythonanywhere.com/api/health` → `{"status":"ok","plan_version":1,"events_in_plan":8}`
- `https://USERNAME.pythonanywhere.com/` → still sends you to your GitHub profile (UTM builder untouched)
- `https://USERNAME.pythonanywhere.com/api/v1/export.db` → `401` (no token: good)

If something's wrong, the **error log** link on the Web tab shows why. A broken
`tracking_plan.yaml` or `links.yaml` stops the app on purpose, with the reason in that log.

## 3. Portfolio on GitHub Pages

In `E:\Danish\portfolio\index.html`, fix the two TODOs:

- `https://www.linkedin.com/in/REPLACE_ME` → your LinkedIn URL
- `https://USERNAME.pythonanywhere.com/api/v1/batch` → your username

(Optional: the KKBox card has a TODO for its link.) Then:

```
cd E:\Danish\portfolio
git add -A && git commit -m "Set LinkedIn URL and collector endpoint"
git remote add origin https://github.com/danish13-stack/danish13-stack.github.io.git
git push -u origin main
```

GitHub publishes it at `https://danish13-stack.github.io/` within a minute or two
(repo Settings → Pages shows the status).

## 4. Calculator: turn tracking on

Review the branch first. It adds `tracking.py` and about 50 lines in `app.py`; the
calculator's own 46 tests still pass:

```
cd E:\Danish\ab-test-calculator
git diff main..add-event-tracking
git switch main && git merge add-event-tracking && git push
```

Then on share.streamlit.io → the calculator app → **Settings → Secrets**, paste:

```toml
TRACKING_ENDPOINT = "https://USERNAME.pythonanywhere.com/api/v1/batch"
```

Without that secret the calculator sends nothing, which is also how local runs stay out of the data.

## 5. Dashboard on Streamlit Community Cloud

share.streamlit.io → **Create app** → repo `danish13-stack/martech-event-tracking`, branch
`main`, main file **`dashboard/app.py`**. Under **Advanced settings → Secrets**:

```toml
EXPORT_URL = "https://USERNAME.pythonanywhere.com/api/v1/export.db"
EXPORT_TOKEN = "the token from step 2b"
DASHBOARD_PUBLIC = "true"
```

Public mode shows aggregates only: no raw payloads, visitor ids or user agents. The data
refreshes at most every 5 minutes.

## 6. Check the whole journey (5 minutes)

1. Open `https://danish13-stack.github.io/?utm_source=linkedin&utm_medium=social&utm_campaign=martech_series&utm_content=week3_event_sdk`
2. Click **Try it live** on the calculator card. The calculator's address bar should end up
   clean (no `pmt_aid=…`): the handoff was read and removed.
3. In the calculator, change the conversion rate, then click **Code and full guide on GitHub** in the sidebar.
4. Wait 5 minutes, open the dashboard. You should see one person who went
   Page Viewed → Calculator Opened → Notebook Clicked, from `week3_event_sdk`.

That's your own visit, though, and it will count in the numbers. Use a date range starting
after your test, or note it when you report figures.

## 7. Links in the posts

Point the Week 3 post at the portfolio, with the usual convention:

```
https://danish13-stack.github.io/?utm_source=linkedin&utm_medium=social&utm_campaign=martech_series&utm_content=week3_event_sdk
```

If you send it through the UTM builder's `/r/<slug>` redirect, the UTM parameters still
arrive, so attribution is the same.

## Keeping it running

- **PythonAnywhere free apps switch off after a month.** Web tab → "Run until 1 month from
  today". Events sent while it's off are kept in visitors' browsers and retried, but only
  until they leave the page.
- **Back up the data** now and then: `curl -H "Authorization: Bearer $(cat ~/.pmt_export_token)" https://USERNAME.pythonanywhere.com/api/v1/export.db -o events-backup.db`
- **Updating the collector:** `cd ~/martech-event-tracking && git pull`, then Reload.
- **Changing the SDK:** copy `sdk/tracker.js` into the portfolio under a **new file name**
  (`tracker-0.2.1.js`) and update the `<script>` tag, or browsers keep the cached old one.
- **Changing the plan:** edit `tracking_plan.yaml`, push, pull on PythonAnywhere, Reload.
  The collector re-checks the plan (and `links.yaml`) on start and refuses to start if it's broken.

## Not tested on the real hosts yet

Everything above was tested locally: the collector mounted at `/api` inside a WSGI host app,
the portfolio, the calculator branch and the public dashboard, with one real click-through
journey. PythonAnywhere's own server, GitHub Pages and Streamlit Cloud were not available
to test against; step 6 is the check for those.
