/*!
 * pm-tracker v0.2.0
 * A tiny event tracking SDK, built for Week 3 of my Martech build series.
 * No dependencies. Public API: init, track, page, identify, reset, flush.
 *
 * Design rules:
 *  - The collector is the only gatekeeper. The SDK does not validate events
 *    against the tracking plan; it delivers them, and the collector accepts or
 *    rejects each one with a reason. One source of truth, not two.
 *  - Never lose an event quietly: failed sends stay queued and are retried
 *    with backoff, and survive page loads in localStorage.
 *  - Every event has a client-made event_id, so a retry or a double fire can be
 *    removed later instead of being counted twice.
 */
(function (root, factory) {
  var lib = factory(root);
  if (typeof module === 'object' && module.exports) {
    module.exports = lib;
  } else if (root) {
    root.pmTracker = lib.createTracker();
  }
})(typeof window !== 'undefined' ? window : this, function (root) {
  'use strict';

  var VERSION = '0.2.0';
  var LIB_NAME = 'pm-tracker';
  var UTM_KEYS = ['source', 'medium', 'campaign', 'content', 'term'];
  var SESSION_TIMEOUT_MS = 30 * 60 * 1000;
  var RECENT_IDS_MAX = 500;
  var BEACON_MAX_BYTES = 60000; // browsers cap a beacon (and keepalive fetch) at about 64 KB
  // Cross-site handoff: links to our other sites carry these, so one visitor stays one journey.
  var LINK_PARAMS = { anon: 'pmt_aid', session: 'pmt_sid', time: 'pmt_ts' };
  var LINK_MAX_AGE_MS = 2 * 60 * 1000; // a copied-and-shared link must not merge strangers into one person
  var KEYS = {
    anon: 'pmt_anonymous_id',
    user: 'pmt_user_id',
    traits: 'pmt_traits',
    session: 'pmt_session',
    queue: 'pmt_queue'
  };
  var DEFAULTS = {
    endpoint: null,
    flushAt: 10, // send as soon as this many events are waiting
    flushIntervalMs: 5000, // ...or every 5 s, whichever comes first
    maxBatchSize: 50,
    maxQueueSize: 500,
    maxRetries: 6,
    baseBackoffMs: 1000,
    maxBackoffMs: 30000,
    debug: false,
    onSend: null, // function (payload, transport): for the demo page and tests
    onResponse: null, // function (status, body)
    onError: null, // function (code, detail)
    crossDomainLinks: [] // hostnames of our other sites, e.g. ['ab-test-calculator-danish130.streamlit.app']
  };

  // ---------------------------------------------------------------- helpers

  function assign(target) {
    for (var i = 1; i < arguments.length; i++) {
      var src = arguments[i];
      if (!src) continue;
      for (var k in src) {
        if (Object.prototype.hasOwnProperty.call(src, k)) target[k] = src[k];
      }
    }
    return target;
  }

  function uuid(win) {
    var c = (win && win.crypto) || (typeof crypto !== 'undefined' ? crypto : null);
    if (c && typeof c.randomUUID === 'function') {
      try {
        return c.randomUUID();
      } catch (e) {
        /* randomUUID needs a secure context; fall through */
      }
    }
    var bytes = [];
    if (c && typeof c.getRandomValues === 'function') {
      bytes = Array.prototype.slice.call(c.getRandomValues(new Uint8Array(16)));
    } else {
      for (var i = 0; i < 16; i++) bytes.push(Math.floor(Math.random() * 256));
    }
    bytes[6] = (bytes[6] & 0x0f) | 0x40; // version 4
    bytes[8] = (bytes[8] & 0x3f) | 0x80; // variant
    var hex = bytes.map(function (b) { return (b + 0x100).toString(16).slice(1); }).join('');
    return hex.slice(0, 8) + '-' + hex.slice(8, 12) + '-' + hex.slice(12, 16) + '-' +
      hex.slice(16, 20) + '-' + hex.slice(20);
  }

  function idsOf(events) {
    var ids = {};
    for (var i = 0; i < events.length; i++) ids[events[i].event_id] = true;
    return ids;
  }

  // utm_* params from a query string, or null if there are none.
  function readCampaign(search) {
    var params;
    try {
      params = new URLSearchParams(search || '');
    } catch (e) {
      return null;
    }
    var out = {};
    var found = false;
    for (var i = 0; i < UTM_KEYS.length; i++) {
      var v = params.get('utm_' + UTM_KEYS[i]);
      if (v && v.trim()) {
        out[UTM_KEYS[i]] = v.trim();
        found = true;
      }
    }
    return found ? out : null;
  }

  function sameCampaign(a, b) {
    // Both are built in UTM_KEYS order, so comparing JSON is safe.
    return JSON.stringify(a || {}) === JSON.stringify(b || {});
  }

  // document.referrer only if it is another site; our own pages don't count.
  function externalReferrer(doc, loc) {
    var ref = doc && doc.referrer;
    if (!ref) return null;
    try {
      return new URL(ref).host === loc.host ? null : ref;
    } catch (e) {
      return null;
    }
  }

  // ---------------------------------------------------------------- storage

  function safeLocalStorage(win) {
    try {
      return win.localStorage || null; // merely reading it can throw (blocked cookies)
    } catch (e) {
      return null;
    }
  }

  // localStorage with an in-memory fallback. Private modes, blocked cookies
  // and full quotas make localStorage throw; tracking should get worse
  // (no identity across page loads), never break the page.
  function createStore(ls) {
    var memory = {};
    if (ls) {
      try {
        ls.setItem('__pmt_probe__', '1');
        ls.removeItem('__pmt_probe__');
      } catch (e) {
        ls = null;
      }
    }
    return {
      persistent: !!ls,
      get: function (key) {
        if (ls) {
          try {
            var raw = ls.getItem(key);
            if (raw !== null) return JSON.parse(raw);
          } catch (e) {
            /* fall back to memory */
          }
        }
        return Object.prototype.hasOwnProperty.call(memory, key) ? memory[key] : null;
      },
      set: function (key, value) {
        if (ls) {
          try {
            ls.setItem(key, JSON.stringify(value));
            delete memory[key];
            return;
          } catch (e) {
            /* quota full: keep it in memory instead */
          }
        }
        memory[key] = value;
      },
      remove: function (key) {
        delete memory[key];
        if (ls) {
          try {
            ls.removeItem(key);
          } catch (e) {
            /* ignore */
          }
        }
      }
    };
  }

  // ---------------------------------------------------------------- tracker

  /**
   * env (all optional, mainly for tests): window, storage, fetch, sendBeacon, random.
   */
  function createTracker(env) {
    env = env || {};
    var win = env.window || root;
    var doc = win.document;
    var nav = win.navigator || {};
    var random = env.random || Math.random;
    var store = createStore(env.storage !== undefined ? env.storage : safeLocalStorage(win));

    var cfg = assign({}, DEFAULTS);
    var initialized = false;
    var sending = false;
    var stalled = false; // retries used up; wait for a new event or the next page load
    var attempts = 0;
    var nextAttemptAt = 0;
    var retryTimer = null;
    var intervalTimer = null;
    var inflight = {}; // event_ids in this tab's request that hasn't answered yet
    var recentIds = []; // event_ids this tab has already delivered
    var incomingSession = null; // session id handed over by a link from our other site

    function log() {
      if (cfg.debug && win.console) {
        win.console.log.apply(win.console, ['[pm-tracker]'].concat([].slice.call(arguments)));
      }
    }

    function report(code, detail) {
      if (win.console) win.console.warn('[pm-tracker] ' + code, detail || '');
      if (typeof cfg.onError === 'function') cfg.onError(code, detail);
    }

    function emit(hook) {
      var fn = cfg[hook];
      if (typeof fn !== 'function') return;
      try {
        fn.apply(null, [].slice.call(arguments, 1));
      } catch (e) {
        /* a broken hook must not break tracking */
      }
    }

    // ---- identity

    function anonymousId() {
      var id = store.get(KEYS.anon);
      if (!id) {
        id = uuid(win);
        store.set(KEYS.anon, id);
      }
      return id;
    }

    // ---- session: 30 min of inactivity, or arriving from a new campaign, starts a new one.
    // The landing UTMs and external referrer are kept for the whole session, so
    // page 3 of a visit is still credited to the LinkedIn post that brought them.

    function session(now) {
      var s = store.get(KEYS.session);
      var campaign = readCampaign(win.location.search);
      var expired = !s || now - s.last_active > SESSION_TIMEOUT_MS;
      var newCampaign = !expired && campaign && !sameCampaign(campaign, s.campaign);
      if (expired || newCampaign) {
        s = {
          id: (expired && incomingSession) || uuid(win),
          started_at: now,
          campaign: campaign || {},
          referrer: externalReferrer(doc, win.location)
        };
        log('new session', s.id, newCampaign ? '(new campaign)' : '');
      }
      incomingSession = null;
      s.last_active = now;
      store.set(KEYS.session, s);
      return s;
    }

    function buildEvent(type, name, properties, options) {
      var now = Date.now();
      var s = session(now);
      var loc = win.location;
      return {
        event_id: (options && options.event_id) || uuid(win),
        type: type,
        event: name,
        anonymous_id: anonymousId(),
        user_id: store.get(KEYS.user) || null,
        timestamp: new Date(now).toISOString(),
        context: {
          session_id: s.id,
          campaign: s.campaign,
          referrer: s.referrer,
          page: {
            url: loc.href,
            path: loc.pathname,
            title: (doc && doc.title) || '',
            referrer: (doc && doc.referrer) || null
          },
          library: { name: LIB_NAME, version: VERSION },
          user_agent: nav.userAgent || null,
          locale: nav.language || null
        },
        properties: assign({}, properties)
      };
    }

    // ---- queue (lives in localStorage so it survives page loads)

    function loadQueue() {
      var q = store.get(KEYS.queue);
      return Array.isArray(q) ? q : [];
    }

    function saveQueue(q) {
      store.set(KEYS.queue, q);
    }

    function removeFromQueue(ids) {
      saveQueue(loadQueue().filter(function (e) { return !ids[e.event_id]; }));
    }

    function remember(ids) {
      for (var id in ids) recentIds.push(id);
      if (recentIds.length > RECENT_IDS_MAX) recentIds.splice(0, recentIds.length - RECENT_IDS_MAX);
    }

    function enqueue(evt) {
      var q = loadQueue();
      var id = evt.event_id;
      var duplicate = recentIds.indexOf(id) !== -1 ||
        q.some(function (e) { return e.event_id === id; });
      if (duplicate) {
        // Same event_id = same event (a double click, a re-sent retry). Keep one.
        log('duplicate event_id ignored', id);
        return false;
      }
      q.push(evt);
      if (q.length > cfg.maxQueueSize) {
        var dropped = q.splice(0, q.length - cfg.maxQueueSize);
        report('queue_overflow', { dropped: dropped.length });
      }
      saveQueue(q);
      log('queued', evt.type, evt.event || '', id);
      if (q.length >= cfg.flushAt) flush();
      return true;
    }

    // ---- sending

    function backoff(n) {
      var cap = Math.min(cfg.maxBackoffMs, cfg.baseBackoffMs * Math.pow(2, n - 1));
      return Math.round(cap * (0.5 + 0.5 * random())); // jitter, so tabs don't retry in lockstep
    }

    function retryAfterMs(res) {
      var h = res && res.headers && typeof res.headers.get === 'function' ? res.headers.get('Retry-After') : null;
      var secs = h ? parseFloat(h) : NaN;
      return isNaN(secs) ? null : Math.min(cfg.maxBackoffMs, secs * 1000);
    }

    function retryLater(reason, delayOverride) {
      attempts += 1;
      if (attempts > cfg.maxRetries) {
        report('retries_exhausted', { reason: reason, queued: loadQueue().length });
        attempts = 0;
        nextAttemptAt = 0;
        stalled = true; // events stay queued; a new event or the next page load tries again
        return;
      }
      var delay = delayOverride != null ? delayOverride : backoff(attempts);
      log('send failed (' + reason + '), retry ' + attempts + ' in ' + delay + ' ms');
      nextAttemptAt = Date.now() + delay;
      clearTimeout(retryTimer);
      retryTimer = setTimeout(function () {
        nextAttemptAt = 0;
        flush();
      }, delay);
    }

    function flush() {
      if (!cfg.endpoint || sending) return Promise.resolve();
      if (Date.now() < nextAttemptAt) return Promise.resolve(); // sitting out a backoff
      var batch = loadQueue()
        .filter(function (e) { return !inflight[e.event_id]; })
        .slice(0, cfg.maxBatchSize);
      if (!batch.length) return Promise.resolve();

      // This send replaces any scheduled retry (the interval can get here first).
      clearTimeout(retryTimer);
      retryTimer = null;
      var ids = idsOf(batch);
      var payload = { batch: batch, sent_at: new Date().toISOString() };
      var body = JSON.stringify(payload);
      var fetchImpl = env.fetch || (win.fetch ? win.fetch.bind(win) : null);
      sending = true;
      assign(inflight, ids);
      emit('onSend', payload, 'fetch');

      function done() {
        sending = false;
        for (var id in ids) delete inflight[id];
      }

      if (!fetchImpl) {
        done();
        retryLater('fetch unavailable');
        return Promise.resolve();
      }

      var request;
      try {
        request = Promise.resolve(fetchImpl(cfg.endpoint, {
          method: 'POST',
          // text/plain keeps this a "simple" CORS request: no preflight, and the
          // same body works for sendBeacon. The collector parses it as JSON.
          headers: { 'Content-Type': 'text/plain;charset=UTF-8' },
          body: body,
          keepalive: body.length < BEACON_MAX_BYTES, // lets it finish if the page closes
          credentials: 'omit'
        }));
      } catch (e) {
        request = Promise.reject(e);
      }

      return request.then(function (res) {
        done();
        if (res.ok) {
          removeFromQueue(ids);
          remember(ids);
          attempts = 0;
          nextAttemptAt = 0;
          if (typeof cfg.onResponse === 'function' && typeof res.json === 'function') {
            res.json().then(function (b) { emit('onResponse', res.status, b); }, function () {});
          }
          // A full batch means there's a backlog (after an outage or a 413 split): keep draining.
          var left = loadQueue().length;
          if (left && (left >= cfg.flushAt || batch.length >= cfg.maxBatchSize)) return flush();
          return;
        }
        if (res.status === 429 || res.status >= 500) {
          return retryLater('HTTP ' + res.status, retryAfterMs(res));
        }
        if (res.status === 413 && batch.length > 1) {
          cfg.maxBatchSize = Math.max(1, Math.floor(batch.length / 2));
          log('payload too large, batch size now ' + cfg.maxBatchSize);
          return flush();
        }
        // Any other 4xx: the request itself is malformed and a retry would fail
        // the same way. (Bad individual events don't land here: the collector
        // answers 200 and stores them in rejected_events.)
        removeFromQueue(ids);
        report('batch_rejected', { status: res.status, count: batch.length });
      }, function (err) {
        done();
        return retryLater('network error' + (err && err.message ? ': ' + err.message : ''));
      });
    }

    // On page hide, hand whatever is left to sendBeacon: the browser delivers it
    // after the page is gone. visibilitychange matters more than pagehide on
    // mobile, where pagehide often never fires.
    function flushBeacon() {
      if (!cfg.endpoint) return;
      var beacon = env.sendBeacon || (nav.sendBeacon ? nav.sendBeacon.bind(nav) : null);
      var pending = loadQueue().filter(function (e) { return !inflight[e.event_id]; });
      if (!pending.length) return;
      if (!beacon || !win.Blob) {
        flush();
        return;
      }
      // A beacon is fire-and-forget: "true" means the browser queued it, not that
      // it arrived. If the collector has just been failing, the beacon will most
      // likely fail too, so send it but KEEP the events; the next page load
      // resends them and the collector drops whichever copy arrives second.
      var keep = attempts > 0 || stalled;
      while (pending.length) {
        var size = Math.min(cfg.maxBatchSize, pending.length);
        var chunk, payload, body;
        do {
          chunk = pending.slice(0, size);
          payload = { batch: chunk, sent_at: new Date().toISOString() };
          body = JSON.stringify(payload);
          size = Math.floor(size / 2);
        } while (body.length > BEACON_MAX_BYTES && size >= 1);

        var accepted = false;
        try {
          accepted = beacon(cfg.endpoint, new win.Blob([body], { type: 'text/plain;charset=UTF-8' }));
        } catch (e) {
          accepted = false;
        }
        if (!accepted) break; // browser refused it: keep the rest queued for the next page load
        if (!keep) {
          var ids = idsOf(chunk);
          removeFromQueue(ids);
          remember(ids);
        }
        emit('onSend', payload, keep ? 'beacon (kept for resend)' : 'beacon');
        pending = pending.slice(chunk.length);
      }
    }

    function onVisibility() {
      if (doc.visibilityState === 'hidden') flushBeacon();
    }

    function tick() {
      if (!stalled && loadQueue().length) flush();
    }

    // ---- cross-site handoff

    function linkParams() {
      var p = {};
      p[LINK_PARAMS.anon] = anonymousId();
      var s = store.get(KEYS.session);
      if (s) p[LINK_PARAMS.session] = s.id;
      p[LINK_PARAMS.time] = String(Date.now());
      return p;
    }

    function decorate(url) {
      try {
        var u = new URL(url, win.location.href);
        var p = linkParams();
        for (var k in p) u.searchParams.set(k, p[k]);
        return u.toString();
      } catch (e) {
        return url;
      }
    }

    function isCrossDomain(a) {
      var hosts = cfg.crossDomainLinks || [];
      return !!(a && a.hostname && a.hostname !== win.location.hostname && hosts.indexOf(a.hostname) !== -1);
    }

    // Decorate at click time, not on page load: the timestamp must be fresh.
    function onLinkClick(e) {
      var el = e.target;
      while (el && el.tagName !== 'A') el = el.parentNode;
      if (el && el.href && isCrossDomain(el)) el.href = decorate(el.href);
    }

    // Arriving from our other site: adopt its anonymous_id and session, then strip
    // the parameters from the address bar so a copied URL doesn't carry them.
    function readIncomingLink() {
      var params;
      try {
        params = new URLSearchParams(win.location.search);
      } catch (e) {
        return;
      }
      var aid = params.get(LINK_PARAMS.anon);
      if (!aid) return;
      var ts = parseInt(params.get(LINK_PARAMS.time), 10);
      var fresh = !isNaN(ts) && Math.abs(Date.now() - ts) <= LINK_MAX_AGE_MS;
      if (fresh && aid.length <= 128) {
        if (!store.get(KEYS.user)) store.set(KEYS.anon, aid); // a known user keeps their own id
        var sid = params.get(LINK_PARAMS.session);
        if (sid && sid.length <= 128) incomingSession = sid;
        log('adopted ids from incoming link');
      } else {
        log('ignored a stale or malformed handoff link');
      }
      params.delete(LINK_PARAMS.anon);
      params.delete(LINK_PARAMS.session);
      params.delete(LINK_PARAMS.time);
      try {
        var q = params.toString();
        win.history.replaceState(win.history.state, '', win.location.pathname + (q ? '?' + q : '') + win.location.hash);
      } catch (e) {
        /* not fatal */
      }
    }

    // ---- public API

    var api = {
      version: VERSION,

      init: function (options) {
        assign(cfg, options);
        if (!initialized) {
          initialized = true;
          readIncomingLink();
          win.addEventListener('pagehide', flushBeacon);
          if (doc) {
            doc.addEventListener('click', onLinkClick, true);
            doc.addEventListener('auxclick', onLinkClick, true); // middle-click, new tab
          }
          if (doc) doc.addEventListener('visibilitychange', onVisibility);
          intervalTimer = setInterval(tick, cfg.flushIntervalMs);
        }
        if (!store.persistent) log('localStorage unavailable: identity lasts for this page only');
        flush(); // anything left over from the previous page
        return api;
      },

      // options.transport = 'beacon': send right now via sendBeacon. Use it for clicks
      // on links that leave the page: waiting for page exit loses some of those.
      track: function (event, properties, options) {
        stalled = false;
        var evt = buildEvent('track', event, properties, options);
        enqueue(evt);
        if (options && options.transport === 'beacon') flushBeacon();
        return evt.event_id;
      },

      // Fires "Page Viewed". path and title are filled in; pass page_type yourself.
      page: function (properties, options) {
        stalled = false;
        var props = assign({ path: win.location.pathname, title: (doc && doc.title) || '' }, properties);
        var evt = buildEvent('page', 'Page Viewed', props, options);
        enqueue(evt);
        return evt.event_id;
      },

      // Links this browser's anonymous_id to a known user. The identify event
      // carries both ids: that pair is what the warehouse uses to merge history.
      identify: function (userId, traits) {
        if (userId === null || userId === undefined || userId === '') {
          report('identify_without_user_id');
          return null;
        }
        userId = String(userId);
        var current = store.get(KEYS.user);
        if (current && current !== userId) {
          // A different person on the same browser (shared laptop). Start a
          // fresh anonymous_id so their histories don't get stitched together.
          store.set(KEYS.anon, uuid(win));
          store.remove(KEYS.traits);
        }
        store.set(KEYS.user, userId);
        var merged = assign({}, store.get(KEYS.traits), traits);
        store.set(KEYS.traits, merged);
        stalled = false;
        var evt = buildEvent('identify', null, {}, null);
        evt.traits = merged;
        enqueue(evt);
        return evt.event_id;
      },

      // Log out: forget the user and start over as a new anonymous visitor.
      reset: function () {
        store.remove(KEYS.user);
        store.remove(KEYS.traits);
        store.remove(KEYS.session);
        store.set(KEYS.anon, uuid(win));
      },

      flush: function () {
        return flush();
      },

      // For links built in code: decorate(url) adds the handoff parameters.
      decorate: function (url) { return decorate(url); },

      anonymousId: function () { return anonymousId(); },
      userId: function () { return store.get(KEYS.user) || null; },
      sessionId: function () {
        var s = store.get(KEYS.session);
        return s ? s.id : null;
      },
      queue: function () { return loadQueue().slice(); },

      // Stops timers and listeners (tests, or single-page apps tearing down).
      shutdown: function () {
        clearInterval(intervalTimer);
        clearTimeout(retryTimer);
        win.removeEventListener('pagehide', flushBeacon);
        if (doc) {
          doc.removeEventListener('visibilitychange', onVisibility);
          doc.removeEventListener('click', onLinkClick, true);
          doc.removeEventListener('auxclick', onLinkClick, true);
        }
        initialized = false;
      }
    };
    return api;
  }

  return { createTracker: createTracker, version: VERSION };
});
