// @vitest-environment jsdom
import { createRequire } from 'module';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const require = createRequire(import.meta.url);
const { createTracker } = require('../tracker.js');

const ENDPOINT = 'https://collector.test/v1/batch';
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

// A fetch stand-in: each call takes the next scripted response (the last one repeats).
function scriptedFetch(...responses) {
  const fn = vi.fn((url, init) => {
    const r = responses.length > 1 ? responses.shift() : responses[0];
    if (r instanceof Error) return Promise.reject(r);
    return Promise.resolve({
      ok: r.status >= 200 && r.status < 300,
      status: r.status,
      headers: { get: (h) => (r.headers || {})[h] ?? null },
      json: async () => r.body || {}
    });
  });
  fn.batches = () => fn.mock.calls.map(([, init]) => JSON.parse(init.body).batch);
  return fn;
}

function setUrl(path) {
  window.history.replaceState(null, '', path);
}

function setReferrer(ref) {
  Object.defineProperty(document, 'referrer', { value: ref, configurable: true });
}

let trackers = [];
function make(env = {}, options = {}) {
  const t = createTracker({ random: () => 1, ...env }); // random()=1: no jitter, exact delays
  t.init({ endpoint: ENDPOINT, flushAt: 3, flushIntervalMs: 5000, ...options });
  trackers.push(t);
  return t;
}

beforeEach(() => {
  vi.useFakeTimers({ now: new Date('2026-12-19T10:00:00Z') });
  localStorage.clear();
  setUrl('/');
  setReferrer('');
  document.title = 'Danish Khan: Portfolio';
});

afterEach(() => {
  trackers.forEach((t) => t.shutdown());
  trackers = [];
  vi.useRealTimers();
});

describe('event envelope', () => {
  it('builds a full event and queues it without sending yet', () => {
    const fetch = scriptedFetch({ status: 200 });
    const t = make({ fetch });
    const id = t.track('Contact Clicked', { channel: 'email', location: 'footer' });

    expect(fetch).not.toHaveBeenCalled(); // below flushAt
    const [evt] = t.queue();
    expect(evt.event_id).toBe(id);
    expect(evt.event_id).toMatch(UUID_RE);
    expect(evt).toMatchObject({
      type: 'track',
      event: 'Contact Clicked',
      anonymous_id: t.anonymousId(),
      user_id: null,
      timestamp: '2026-12-19T10:00:00.000Z',
      properties: { channel: 'email', location: 'footer' }
    });
    expect(evt.context.library).toEqual({ name: 'pm-tracker', version: '0.2.0' });
    expect(evt.context.session_id).toMatch(UUID_RE);
    expect(evt.context.page.path).toBe('/');
  });

  it('page() fires Page Viewed with path and title filled in', () => {
    setUrl('/projects/ab-calculator');
    const t = make({ fetch: scriptedFetch({ status: 200 }) });
    t.page({ page_type: 'project' });
    const [evt] = t.queue();
    expect(evt.type).toBe('page');
    expect(evt.event).toBe('Page Viewed');
    expect(evt.properties).toEqual({
      path: '/projects/ab-calculator',
      title: 'Danish Khan: Portfolio',
      page_type: 'project'
    });
  });

  it('does not validate against the plan: bad events are delivered for the collector to reject', () => {
    const t = make({ fetch: scriptedFetch({ status: 200 }) });
    t.track('Sign Up', {}); // not in the plan
    expect(t.queue()[0].event).toBe('Sign Up');
  });
});

describe('batching', () => {
  it('sends one batch as soon as flushAt events are queued', async () => {
    const fetch = scriptedFetch({ status: 200 });
    const t = make({ fetch });
    t.track('Contact Clicked', { channel: 'email', location: 'a' });
    t.track('Contact Clicked', { channel: 'email', location: 'b' });
    expect(fetch).not.toHaveBeenCalled();
    t.track('Contact Clicked', { channel: 'email', location: 'c' });
    await vi.advanceTimersByTimeAsync(0);

    expect(fetch).toHaveBeenCalledTimes(1);
    const [url, init] = fetch.mock.calls[0];
    expect(url).toBe(ENDPOINT);
    expect(init.method).toBe('POST');
    expect(init.headers['Content-Type']).toMatch(/^text\/plain/); // no CORS preflight
    const body = JSON.parse(init.body);
    expect(body.batch.map((e) => e.properties.location)).toEqual(['a', 'b', 'c']);
    expect(body.sent_at).toBe('2026-12-19T10:00:00.000Z');
    expect(t.queue()).toHaveLength(0);
  });

  it('flushes a partial batch on the interval', async () => {
    const fetch = scriptedFetch({ status: 200 });
    const t = make({ fetch });
    t.track('Contact Clicked', { channel: 'email', location: 'a' });
    await vi.advanceTimersByTimeAsync(4999);
    expect(fetch).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(t.queue()).toHaveLength(0);
  });

  it('caps batch size and sends the rest straight after', async () => {
    const fetch = scriptedFetch({ status: 200 });
    const t = make({ fetch }, { flushAt: 100, maxBatchSize: 2 });
    for (let i = 0; i < 5; i++) t.track('Contact Clicked', { channel: 'email', location: String(i) });
    await t.flush();
    await vi.advanceTimersByTimeAsync(0); // full batches mean a backlog: drained without waiting for the interval
    expect(fetch.batches().map((b) => b.length)).toEqual([2, 2, 1]);
    expect(t.queue()).toHaveLength(0);
  });
});

describe('retry with backoff', () => {
  it('retries a 500 at 1 s, 2 s, 4 s with the same event_ids, then succeeds', async () => {
    const fetch = scriptedFetch({ status: 500 }, { status: 503 }, { status: 500 }, { status: 200 });
    const t = make({ fetch }, { flushAt: 1, flushIntervalMs: 60000 });
    const id = t.track('Contact Clicked', { channel: 'email', location: 'a' });
    await vi.advanceTimersByTimeAsync(0);
    expect(fetch).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(999);
    expect(fetch).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1); // 1 s
    expect(fetch).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(2000); // +2 s
    expect(fetch).toHaveBeenCalledTimes(3);
    await vi.advanceTimersByTimeAsync(4000); // +4 s
    expect(fetch).toHaveBeenCalledTimes(4);

    expect(fetch.batches().every((b) => b.length === 1 && b[0].event_id === id)).toBe(true);
    expect(t.queue()).toHaveLength(0);
  });

  it('adds jitter between 50% and 100% of the backoff', async () => {
    const fetch = scriptedFetch({ status: 500 }, { status: 200 });
    const t = make({ fetch, random: () => 0 }, { flushAt: 1, flushIntervalMs: 60000 });
    t.track('Contact Clicked', { channel: 'email', location: 'a' });
    await vi.advanceTimersByTimeAsync(499);
    expect(fetch).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1); // 1000 ms * 0.5
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it('retries network errors', async () => {
    const fetch = scriptedFetch(new TypeError('Failed to fetch'), { status: 200 });
    const t = make({ fetch }, { flushAt: 1, flushIntervalMs: 60000 });
    t.track('Contact Clicked', { channel: 'email', location: 'a' });
    await vi.advanceTimersByTimeAsync(1000);
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(t.queue()).toHaveLength(0);
  });

  it('honours Retry-After on a 429', async () => {
    const fetch = scriptedFetch({ status: 429, headers: { 'Retry-After': '7' } }, { status: 200 });
    const t = make({ fetch }, { flushAt: 1, flushIntervalMs: 60000 });
    t.track('Contact Clicked', { channel: 'email', location: 'a' });
    await vi.advanceTimersByTimeAsync(6999);
    expect(fetch).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it('does not send on the interval while sitting out a backoff', async () => {
    const fetch = scriptedFetch({ status: 500 });
    const t = make({ fetch }, { flushAt: 1, flushIntervalMs: 100, baseBackoffMs: 10000 });
    t.track('Contact Clicked', { channel: 'email', location: 'a' });
    await vi.advanceTimersByTimeAsync(9999);
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it('keeps events queued when retries run out, and tries again on the next event', async () => {
    const onError = vi.fn();
    const fetch = scriptedFetch({ status: 500 });
    const t = make({ fetch }, { flushAt: 1, flushIntervalMs: 1000, maxRetries: 2, onError });
    t.track('Contact Clicked', { channel: 'email', location: 'a' });
    await vi.advanceTimersByTimeAsync(1000 + 2000);
    expect(fetch).toHaveBeenCalledTimes(3); // first try + 2 retries
    expect(onError).toHaveBeenCalledWith('retries_exhausted', expect.objectContaining({ queued: 1 }));

    await vi.advanceTimersByTimeAsync(60000);
    expect(fetch).toHaveBeenCalledTimes(3); // stalled: the interval leaves it alone
    expect(t.queue()).toHaveLength(1); // never dropped

    t.track('Contact Clicked', { channel: 'email', location: 'b' });
    await vi.advanceTimersByTimeAsync(0);
    expect(fetch).toHaveBeenCalledTimes(4);
    expect(fetch.batches()[3]).toHaveLength(2);
  });

  it('does not retry a 400; reports it instead', async () => {
    const onError = vi.fn();
    const fetch = scriptedFetch({ status: 400 });
    const t = make({ fetch }, { flushAt: 1, onError });
    t.track('Contact Clicked', { channel: 'email', location: 'a' });
    await vi.advanceTimersByTimeAsync(60000);
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(onError).toHaveBeenCalledWith('batch_rejected', { status: 400, count: 1 });
    expect(t.queue()).toHaveLength(0);
  });

  it('halves the batch on a 413', async () => {
    const fetch = scriptedFetch({ status: 413 }, { status: 200 });
    const t = make({ fetch }, { flushAt: 4 });
    for (let i = 0; i < 4; i++) t.track('Contact Clicked', { channel: 'email', location: String(i) });
    await vi.advanceTimersByTimeAsync(0);
    expect(fetch.batches().map((b) => b.length)).toEqual([4, 2, 2]);
    expect(t.queue()).toHaveLength(0);
  });
});

describe('dedupe by event_id', () => {
  it('queues an event_id only once (double click)', () => {
    const t = make({ fetch: scriptedFetch({ status: 200 }) });
    t.track('Notebook Clicked', { project_id: 'rfm_segmentation' }, { event_id: 'click-1' });
    t.track('Notebook Clicked', { project_id: 'rfm_segmentation' }, { event_id: 'click-1' });
    expect(t.queue()).toHaveLength(1);
  });

  it('ignores an event_id that was already delivered', async () => {
    const fetch = scriptedFetch({ status: 200 });
    const t = make({ fetch }, { flushAt: 1 });
    t.track('Contact Clicked', { channel: 'email', location: 'a' }, { event_id: 'evt-1' });
    await vi.advanceTimersByTimeAsync(0);
    t.track('Contact Clicked', { channel: 'email', location: 'a' }, { event_id: 'evt-1' });
    await vi.advanceTimersByTimeAsync(10000);
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it('does not resend events that are already in flight', async () => {
    let resolve;
    const fetch = vi.fn(() => new Promise((r) => { resolve = r; }));
    const t = make({ fetch }, { flushAt: 1 });
    t.track('Contact Clicked', { channel: 'email', location: 'a' });
    t.flush();
    t.flush();
    await vi.advanceTimersByTimeAsync(0);
    expect(fetch).toHaveBeenCalledTimes(1);
    resolve({ ok: true, status: 200, headers: { get: () => null } });
  });
});

describe('persistence across page loads', () => {
  it('sends events left over from the previous page', async () => {
    const down = scriptedFetch(new TypeError('offline'));
    const first = make({ fetch: down }, { flushAt: 100 });
    first.track('Contact Clicked', { channel: 'email', location: 'a' });
    first.shutdown();

    const fetch = scriptedFetch({ status: 200 });
    make({ fetch }); // next page: init() flushes what's queued
    await vi.advanceTimersByTimeAsync(0);
    expect(fetch.batches()[0][0].properties.location).toBe('a');
  });

  it('keeps the same anonymous_id across page loads', () => {
    const a = make({ fetch: scriptedFetch({ status: 200 }) });
    const b = make({ fetch: scriptedFetch({ status: 200 }) });
    expect(a.anonymousId()).toMatch(UUID_RE);
    expect(b.anonymousId()).toBe(a.anonymousId());
  });

  it('still works when localStorage throws (in-memory fallback)', async () => {
    const broken = {
      getItem() { throw new Error('SecurityError'); },
      setItem() { throw new Error('SecurityError'); },
      removeItem() { throw new Error('SecurityError'); }
    };
    const fetch = scriptedFetch({ status: 200 });
    const t = make({ fetch, storage: broken }, { flushAt: 2 });
    t.track('Contact Clicked', { channel: 'email', location: 'a' });
    t.track('Contact Clicked', { channel: 'email', location: 'b' });
    await vi.advanceTimersByTimeAsync(0);
    const [batch] = fetch.batches();
    expect(batch).toHaveLength(2);
    expect(batch[0].anonymous_id).toBe(batch[1].anonymous_id);
  });
});

describe('sendBeacon on page unload', () => {
  it('hands the queue to sendBeacon on pagehide, as text/plain', () => {
    const sendBeacon = vi.fn(() => true);
    const t = make({ fetch: scriptedFetch({ status: 200 }), sendBeacon }, { flushAt: 100 });
    t.track('Contact Clicked', { channel: 'email', location: 'a' });
    t.track('Contact Clicked', { channel: 'email', location: 'b' });
    window.dispatchEvent(new Event('pagehide'));

    expect(sendBeacon).toHaveBeenCalledTimes(1);
    const [url, blob] = sendBeacon.mock.calls[0];
    expect(url).toBe(ENDPOINT);
    expect(blob.type).toMatch(/^text\/plain/); // application/json would need a preflight, which beacons can't do
    expect(t.queue()).toHaveLength(0);
  });

  it('fires on visibilitychange to hidden (mobile often skips pagehide)', () => {
    const sendBeacon = vi.fn(() => true);
    const t = make({ fetch: scriptedFetch({ status: 200 }), sendBeacon }, { flushAt: 100 });
    t.track('Contact Clicked', { channel: 'email', location: 'a' });
    Object.defineProperty(document, 'visibilityState', { value: 'hidden', configurable: true });
    document.dispatchEvent(new Event('visibilitychange'));
    delete document.visibilityState;
    expect(sendBeacon).toHaveBeenCalledTimes(1);
  });

  it('keeps events queued if the browser refuses the beacon', () => {
    const sendBeacon = vi.fn(() => false);
    const t = make({ fetch: scriptedFetch({ status: 200 }), sendBeacon }, { flushAt: 100 });
    t.track('Contact Clicked', { channel: 'email', location: 'a' });
    window.dispatchEvent(new Event('pagehide'));
    expect(t.queue()).toHaveLength(1);
  });

  it('keeps beaconed events queued when the collector has just been failing', async () => {
    const sendBeacon = vi.fn(() => true);
    const t = make({ fetch: scriptedFetch({ status: 503 }), sendBeacon }, { flushAt: 1, flushIntervalMs: 60000 });
    t.track('Contact Clicked', { channel: 'email', location: 'a' });
    await vi.advanceTimersByTimeAsync(0); // first send fails: collector looks down
    window.dispatchEvent(new Event('pagehide'));

    expect(sendBeacon).toHaveBeenCalledTimes(1); // still worth a try...
    expect(t.queue()).toHaveLength(1); // ...but kept, so the next page load resends it

    const fetch = scriptedFetch({ status: 200 });
    make({ fetch }); // next page load
    await vi.advanceTimersByTimeAsync(0);
    expect(fetch.batches()[0]).toHaveLength(1);
  });

  it("transport: 'beacon' sends at once, while the page is still alive", () => {
    const sendBeacon = vi.fn(() => true);
    const t = make({ fetch: scriptedFetch({ status: 200 }), sendBeacon }, { flushAt: 100 });
    t.track('Project Card Clicked', { project_id: 'ab_calculator', position: 1 }, { transport: 'beacon' });
    expect(sendBeacon).toHaveBeenCalledTimes(1);
    expect(t.queue()).toHaveLength(0);
  });

  it('splits a large queue into several beacons', () => {
    const onSend = vi.fn();
    const sendBeacon = vi.fn(() => true);
    const t = make({ fetch: scriptedFetch({ status: 200 }), sendBeacon }, { flushAt: 100, maxBatchSize: 2, onSend });
    for (let i = 0; i < 5; i++) t.track('Contact Clicked', { channel: 'email', location: String(i) });
    window.dispatchEvent(new Event('pagehide'));
    expect(sendBeacon).toHaveBeenCalledTimes(3);
    expect(onSend.mock.calls.map(([p, transport]) => [p.batch.length, transport]))
      .toEqual([[2, 'beacon'], [2, 'beacon'], [1, 'beacon']]);
  });
});

describe('UTM and referrer capture', () => {
  const LANDING = '/?utm_source=linkedin&utm_medium=social&utm_campaign=martech_series&utm_content=week3_event_sdk';

  it('captures UTMs and the external referrer on landing and keeps them for the session', () => {
    setUrl(LANDING);
    setReferrer('https://www.linkedin.com/');
    const t = make({ fetch: scriptedFetch({ status: 200 }) }, { flushAt: 100 });
    t.page({ page_type: 'home' });

    // Next page of the same visit: no UTMs in the URL, internal referrer.
    setUrl('/projects/ab-calculator');
    setReferrer('http://localhost:3000/');
    t.page({ page_type: 'project' });

    const [landing, second] = t.queue();
    const campaign = { source: 'linkedin', medium: 'social', campaign: 'martech_series', content: 'week3_event_sdk' };
    expect(landing.context.campaign).toEqual(campaign);
    expect(second.context.campaign).toEqual(campaign);
    expect(second.context.referrer).toBe('https://www.linkedin.com/');
    expect(second.context.page.referrer).toBe('http://localhost:3000/'); // the immediate one is still there
    expect(second.context.session_id).toBe(landing.context.session_id);
  });

  it('treats internal referrers as no referrer', () => {
    setReferrer('http://localhost:3000/somewhere');
    const t = make({ fetch: scriptedFetch({ status: 200 }) });
    t.page({ page_type: 'home' });
    expect(t.queue()[0].context.referrer).toBeNull();
    expect(t.queue()[0].context.campaign).toEqual({});
  });

  it('starts a new session when a different campaign brings them back', () => {
    setUrl(LANDING);
    const t = make({ fetch: scriptedFetch({ status: 200 }) }, { flushAt: 100 });
    t.page({ page_type: 'home' });
    setUrl('/?utm_source=linkedin&utm_medium=social&utm_campaign=martech_series&utm_content=week4_attribution');
    t.page({ page_type: 'home' });
    const [a, b] = t.queue();
    expect(b.context.session_id).not.toBe(a.context.session_id);
    expect(b.context.campaign.content).toBe('week4_attribution');
  });

  it('starts a new session after 30 minutes idle', async () => {
    setUrl(LANDING);
    const t = make({ fetch: scriptedFetch({ status: 500 }) }, { flushAt: 100, endpoint: null });
    t.page({ page_type: 'home' });
    setUrl('/');
    await vi.advanceTimersByTimeAsync(29 * 60 * 1000);
    t.page({ page_type: 'home' }); // still the same visit: activity resets the clock
    await vi.advanceTimersByTimeAsync(31 * 60 * 1000);
    t.page({ page_type: 'home' });
    const [a, b, c] = t.queue();
    expect(b.context.session_id).toBe(a.context.session_id);
    expect(c.context.session_id).not.toBe(b.context.session_id);
    expect(c.context.campaign).toEqual({}); // the old campaign doesn't follow them
  });
});

describe('identify and identity merge', () => {
  it('sends an identify event carrying both ids, and tags later events with user_id', () => {
    const t = make({ fetch: scriptedFetch({ status: 200 }) }, { flushAt: 100 });
    const anon = t.anonymousId();
    t.track('Newsletter Subscribed', { source: 'portfolio' });
    t.identify('u_9f2c', { plan: 'newsletter' });
    t.track('Notebook Clicked', { project_id: 'rfm_segmentation', destination: 'github', location: 'portfolio' });

    const [before, ident, after] = t.queue();
    expect(before.user_id).toBeNull();
    expect(ident).toMatchObject({ type: 'identify', event: null, anonymous_id: anon, user_id: 'u_9f2c', traits: { plan: 'newsletter' } });
    expect(after).toMatchObject({ anonymous_id: anon, user_id: 'u_9f2c' });
  });

  it('keeps the user across page loads', () => {
    const a = make({ fetch: scriptedFetch({ status: 200 }) });
    a.identify('u_9f2c');
    const b = make({ fetch: scriptedFetch({ status: 200 }) });
    expect(b.userId()).toBe('u_9f2c');
  });

  it('starts a fresh anonymous_id when a different user identifies on the same browser', () => {
    const t = make({ fetch: scriptedFetch({ status: 200 }) }, { flushAt: 100 });
    t.identify('u_alice', { role: 'pm' });
    const aliceAnon = t.anonymousId();
    t.identify('u_bob');
    expect(t.anonymousId()).not.toBe(aliceAnon);
    expect(t.queue()[1].traits).toEqual({}); // Alice's traits don't leak to Bob
  });

  it('merges traits for the same user', () => {
    const t = make({ fetch: scriptedFetch({ status: 200 }) }, { flushAt: 100 });
    t.identify('u_1', { a: 1 });
    t.identify('u_1', { b: 2 });
    expect(t.queue()[1].traits).toEqual({ a: 1, b: 2 });
  });

  it('reset() forgets the user and starts over as a new visitor', () => {
    const t = make({ fetch: scriptedFetch({ status: 200 }) });
    t.identify('u_1');
    const anon = t.anonymousId();
    t.reset();
    expect(t.userId()).toBeNull();
    expect(t.anonymousId()).not.toBe(anon);
  });

  it('refuses identify() without a user id', () => {
    const onError = vi.fn();
    const t = make({ fetch: scriptedFetch({ status: 200 }) }, { onError });
    expect(t.identify('')).toBeNull();
    expect(onError).toHaveBeenCalledWith('identify_without_user_id', undefined);
    expect(t.queue()).toHaveLength(0);
  });
});

describe('cross-site handoff to the calculator', () => {
  const CALC = 'ab-test-calculator-danish130.streamlit.app';

  function link(href) {
    const a = document.createElement('a');
    a.href = href;
    a.textContent = 'Open the calculator';
    a.addEventListener('click', (e) => e.preventDefault()); // jsdom: don't navigate
    document.body.appendChild(a);
    return a;
  }

  afterEach(() => { document.body.innerHTML = ''; });

  it('adds anonymous_id, session_id and a timestamp to links to our other sites, at click time', () => {
    const t = make({ fetch: scriptedFetch({ status: 200 }) }, { crossDomainLinks: [CALC] });
    t.page({ page_type: 'home' }); // starts the session
    const a = link(`https://${CALC}/?utm_source=x`);
    a.click();
    const u = new URL(a.href);
    expect(u.searchParams.get('pmt_aid')).toBe(t.anonymousId());
    expect(u.searchParams.get('pmt_sid')).toBe(t.sessionId());
    expect(Number(u.searchParams.get('pmt_ts'))).toBe(Date.now());
    expect(u.searchParams.get('utm_source')).toBe('x'); // existing params kept
  });

  it('leaves other links alone', () => {
    make({ fetch: scriptedFetch({ status: 200 }) }, { crossDomainLinks: [CALC] });
    const a = link('https://github.com/danish13-stack');
    a.click();
    expect(a.href).toBe('https://github.com/danish13-stack');
  });

  it('adopts the ids from a fresh incoming link and strips them from the URL', () => {
    setUrl(`/?utm_source=linkedin&pmt_aid=anon-from-portfolio&pmt_sid=sess-from-portfolio&pmt_ts=${Date.now() - 5000}`);
    const t = make({ fetch: scriptedFetch({ status: 200 }) }, { flushAt: 100 });
    t.page({ page_type: 'calculator' });
    const [evt] = t.queue();
    expect(evt.anonymous_id).toBe('anon-from-portfolio');
    expect(evt.context.session_id).toBe('sess-from-portfolio');
    expect(window.location.search).toBe('?utm_source=linkedin');
  });

  it('ignores a stale link (someone shared a URL they copied earlier)', () => {
    setUrl(`/?pmt_aid=someone-else&pmt_sid=their-session&pmt_ts=${Date.now() - 10 * 60 * 1000}`);
    const t = make({ fetch: scriptedFetch({ status: 200 }) }, { flushAt: 100 });
    t.page({ page_type: 'calculator' });
    expect(t.queue()[0].anonymous_id).not.toBe('someone-else');
    expect(t.queue()[0].context.session_id).not.toBe('their-session');
    expect(window.location.search).toBe('');
  });

  it('a known user keeps their own anonymous_id', () => {
    localStorage.setItem('pmt_user_id', JSON.stringify('u_1'));
    localStorage.setItem('pmt_anonymous_id', JSON.stringify('mine'));
    setUrl(`/?pmt_aid=other&pmt_ts=${Date.now()}`);
    const t = make({ fetch: scriptedFetch({ status: 200 }) });
    expect(t.anonymousId()).toBe('mine');
  });

  it('decorate() works for links built in code', () => {
    const t = make({ fetch: scriptedFetch({ status: 200 }) });
    expect(new URL(t.decorate(`https://${CALC}/`)).searchParams.get('pmt_aid')).toBe(t.anonymousId());
  });
});
