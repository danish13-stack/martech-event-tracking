-- Valid events. Touchpoint fields (ids, time, utm_*, referrer, event) are real
-- columns, not buried in JSON, because Week 4 (attribution) queries them directly.
CREATE TABLE IF NOT EXISTS events (
    event_id        TEXT PRIMARY KEY,      -- made by the SDK; the dedupe key
    type            TEXT NOT NULL,         -- track | page | identify
    event           TEXT,                  -- NULL for identify
    anonymous_id    TEXT NOT NULL,
    user_id         TEXT,
    session_id      TEXT,
    event_ts        TEXT NOT NULL,         -- when it happened, corrected for clock skew: USE THIS ONE
    client_ts       TEXT NOT NULL,         -- when the browser says it happened (its clock)
    sent_at         TEXT,                  -- when the browser sent the batch (its clock)
    received_at     TEXT NOT NULL,         -- when the collector got it (our clock)
    clock_skew_ms   INTEGER,               -- browser clock minus ours; positive = browser is ahead
    utm_source      TEXT,
    utm_medium      TEXT,
    utm_campaign    TEXT,
    utm_content     TEXT,
    utm_term        TEXT,
    referrer        TEXT,                  -- the outside site that started the session
    page_path       TEXT,
    page_url        TEXT,
    properties      TEXT NOT NULL,         -- JSON
    traits          TEXT,                  -- JSON, identify only
    context         TEXT,                  -- JSON: the full context, nothing thrown away
    library_version TEXT,
    plan_version    INTEGER
);
CREATE INDEX IF NOT EXISTS idx_events_time ON events (event_ts);
CREATE INDEX IF NOT EXISTS idx_events_name_time ON events (event, event_ts);
CREATE INDEX IF NOT EXISTS idx_events_anon ON events (anonymous_id);

-- Everything that failed validation, with the reason. Never silently dropped.
-- payload is the event exactly as received, so it can be replayed after a fix.
CREATE TABLE IF NOT EXISTS rejected_events (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    received_at     TEXT NOT NULL,
    event_id        TEXT,
    event           TEXT,
    anonymous_id    TEXT,
    reason_code     TEXT NOT NULL,         -- unknown_event, missing_property, wrong_type, ...
    reason          TEXT NOT NULL,         -- every problem found, human-readable
    payload         TEXT NOT NULL,
    library_version TEXT,
    plan_version    INTEGER
);
CREATE INDEX IF NOT EXISTS idx_rejected_time ON rejected_events (received_at);
CREATE INDEX IF NOT EXISTS idx_rejected_code ON rejected_events (reason_code);

-- Anonymous -> known links, one row per pair, from identify() calls.
CREATE VIEW IF NOT EXISTS identities AS
SELECT anonymous_id, user_id, MIN(event_ts) AS first_linked_at
FROM events
WHERE type = 'identify'
GROUP BY anonymous_id, user_id;
