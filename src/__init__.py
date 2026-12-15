"""Friends Leaderboard: a corner button on Anki's main screen that opens
a leaderboard showing how you and your friends' progress stacks up over
the week, month and year. Stats are shared through a small online database,
and the add-on updates itself when a new version is published."""

import json
import os
import time

from aqt import gui_hooks, mw
from aqt.qt import QTimer
from aqt.utils import tooltip

from . import sync
from .stats import compute_stats

STORE = sync.Store(os.path.join(os.path.dirname(__file__), "user_files"))
_cache = STORE.read("cache.json", {})
STATE = {
    "stats": _cache.get("stats") or {},   # friends' latest stats, by name
    "meta": _cache.get("meta") or {},
    "last_fetch": 0.0,
    "fetching": False,
    "sending": False,
    "sent": None,          # the last payload that reached the database
    "pending": None,       # the newest payload waiting to go
    "updated": False,
}
FETCH_EVERY = 60          # seconds between downloads while Anki is in use
TIMER_EVERY = 3 * 60 * 1000


def _config():
    cfg = mw.addonManager.getConfig(__name__) or {}
    me = STORE.read("me.json", {})
    return {
        "name": me.get("name") or cfg.get("name") or "Me",
        "year_start": cfg.get("year_start") or "2026-11-01",
    }


def _day_cutoff():
    sched = mw.col.sched
    cutoff = getattr(sched, "day_cutoff", None)
    if cutoff is None:
        cutoff = sched.dayCutoff
    return int(cutoff)


def _log(*args):
    print("Friends Leaderboard:", *args)


# --- background sync --------------------------------------------------------

def _send():
    if STATE["sending"] or STATE["pending"] is None:
        return
    if STATE["pending"] == STATE["sent"]:
        return
    name, body = STATE["pending"]
    STATE["sending"] = True

    def done(fut):
        STATE["sending"] = False
        try:
            fut.result()
            STATE["sent"] = (name, body)
        except Exception as e:
            _log("upload failed:", e)
            return
        if STATE["pending"] != STATE["sent"]:
            _send()

    payload = {"name": name, "v": sync.VERSION, "synced": int(time.time()),
               "stats": json.loads(body)}
    mw.taskman.run_in_background(lambda: sync.upload(name, payload), done)


def _fetch(force=False):
    if STATE["fetching"]:
        return
    if not force and time.time() - STATE["last_fetch"] < FETCH_EVERY:
        return
    STATE["fetching"] = True
    STATE["last_fetch"] = time.time()

    def done(fut):
        STATE["fetching"] = False
        try:
            stats, meta = fut.result()
        except Exception as e:
            _log("download failed:", e)
            return
        me = _config()["name"]
        stats.pop(me, None)
        meta = meta or STATE["meta"]
        changed = stats != STATE["stats"] or meta != STATE["meta"]
        STATE["stats"], STATE["meta"] = stats, meta
        if changed:
            try:
                STORE.write("cache.json", {"stats": stats, "meta": meta})
            except Exception as e:
                _log("couldn't save cache:", e)
            if getattr(mw, "state", None) == "deckBrowser" and mw.col:
                mw.deckBrowser.refresh()
        _check_update()

    mw.taskman.run_in_background(sync.download, done)


def _check_update():
    if STATE["updated"]:
        return
    STATE["updated"] = True

    def done(fut):
        try:
            path = fut.result()
        except Exception as e:
            _log("update check failed:", e)
            return
        if not path or not sync.package_ok(path):
            return
        try:
            result = mw.addonManager.install(path)
        except Exception as e:
            _log("update install failed:", e)
            return
        if getattr(result, "name", None):
            tooltip("Leaderboard updated. Restart Anki to use the new version.", period=6000)
        else:
            _log("update install refused:", result)

    meta = dict(STATE["meta"])
    mw.taskman.run_in_background(lambda: sync.check_update(meta), done)


def _tick():
    if getattr(mw, "col", None):
        _fetch()


_timer = None


def _start(*_):
    global _timer
    if _timer is None:
        _timer = QTimer(mw)
        _timer.timeout.connect(_tick)
        _timer.start(TIMER_EVERY)
    _fetch(force=True)


CSS = """
<style>
#flb-btn {
  position: fixed; right: 26px; bottom: 26px; z-index: 50;
  width: 58px; height: 58px; border-radius: 50%; cursor: pointer;
  display: flex; align-items: center; justify-content: center;
  background: rgba(255,255,255,.72); backdrop-filter: blur(10px);
  box-shadow: 0 2px 10px rgba(0,0,0,.10); border: 1px solid rgba(255,255,255,.6);
  transition: transform .15s ease, box-shadow .15s ease;
}
#flb-btn:hover { transform: translateY(-1px); box-shadow: 0 4px 14px rgba(0,0,0,.14); }
#flb-btn svg { width: 34px; height: 34px; }
#flb-btn svg path { fill: none; stroke: #222; stroke-width: 1.5; stroke-linecap: round; stroke-linejoin: round; }
#flb-btn svg .soft { stroke-width: .9; opacity: .55; }

#flb {
  position: fixed; right: 22px; bottom: 82px; z-index: 50; width: 400px; zoom: 1.2;
  text-align: left; color: #222; font-family: inherit;
  background: rgba(240,242,242,.88); backdrop-filter: blur(12px);
  border-radius: 12px; box-shadow: 0 6px 24px rgba(0,0,0,.12);
  padding: 16px 18px 10px;
  opacity: 0; transform: translateY(6px) scale(.98); pointer-events: none;
  transition: opacity .16s ease, transform .16s ease;
}
#flb.open { opacity: 1; transform: none; pointer-events: auto; }
#flb .flb-head { display: flex; align-items: baseline; justify-content: space-between; }
#flb .flb-title { font-weight: 700; font-size: 15px; }
#flb .flb-tabs { display: flex; gap: 12px; }
#flb .flb-tabs button { all: unset; cursor: pointer; font-size: 12px; color: #a0a0a0; }
#flb .flb-tabs button.on { color: #222; font-weight: 700; }
#flb .flb-tabs.small button { font-size: 11px; }
#flb .flb-sub-head { display: flex; justify-content: space-between; align-items: baseline; margin: 10px 0 2px; }
#flb .flb-range { font-size: 11px; color: #a0a0a0; }
#flb svg.flb-chart { display: block; width: 100%; height: 160px; overflow: visible; }
#flb .flb-list { margin-top: 4px; }
#flb .flb-row { display: flex; align-items: center; padding: 9px 0 8px; border-top: 1px solid rgba(0,0,0,.07); }
#flb .flb-rank { width: 18px; font-size: 12px; color: #aaa; font-variant-numeric: tabular-nums; }
#flb .flb-swatch { width: 18px; height: 4px; margin-right: 8px; flex: none; }
#flb .flb-who { flex: 1; min-width: 0; }
#flb .flb-name { font-size: 14px; }
#flb .flb-name small { font-size: 11px; color: #aaa; margin-left: 5px; }
#flb .flb-more { font-size: 11px; color: #9a9a9a; margin-top: 2px; font-variant-numeric: tabular-nums; }
#flb .flb-val { font-size: 22px; font-weight: 500; color: #333; font-variant-numeric: tabular-nums; white-space: nowrap; }
#flb .flb-val small { font-size: 11px; font-weight: 400; color: #999; margin-left: 4px; }
#flb .flb-row.pending .flb-name { color: #aaa; }
</style>
"""

ICON = """
<svg viewBox="0 0 32 32" aria-hidden="true">
  <path d="M4.2 27.1 L4.3 17.4 L11.9 17.1"/>
  <path d="M12.1 27.2 L11.9 12.2 L20.1 11.9 L19.9 27.1"/>
  <path d="M20 20.1 L27.7 19.8 L27.9 27.2"/>
  <path d="M2.8 27.3 Q16 26.6 29.3 27.4"/>
  <path class="soft" d="M3.6 27.9 Q16 27.4 28.4 28"/>
  <path d="M15.2 15.6 L16.3 14.8 L16.2 20.6"/>
  <path d="M13.6 9.6 L13.9 5.9 L15.4 7.7 L16.1 5.2 L17.5 7.6 L19 5.9 L18.7 9.7 Z"/>
  <path class="soft" d="M6.6 20.4 Q8 19.6 9.4 20.5 L6.8 23.4 L9.6 23.3"/>
  <path class="soft" d="M22.6 22.4 Q24.2 21.6 25.3 22.6 Q24 23.6 25.5 24.4 Q24.2 25.4 22.7 24.6"/>
</svg>
"""

HTML = """
<div id="flb-btn" title="Leaderboard">__ICON__</div>
<div id="flb">
  <div class="flb-head">
    <div class="flb-title">Leaderboard</div>
    <div class="flb-tabs flb-periods"></div>
  </div>
  <div class="flb-sub-head">
    <div class="flb-tabs small flb-stats"></div>
    <div class="flb-range"></div>
  </div>
  <svg class="flb-chart" viewBox="0 0 364 160" preserveAspectRatio="none"></svg>
  <div class="flb-list"></div>
</div>
"""

JS = """
<script>
(function () {
  var data = __DATA__;

  // Line friends' stats up with yours: a friend who last synced earlier in the
  // week gets zeros for the days since, and one who last synced in an older
  // week/month gets an empty period instead of last week's numbers.
  var mine = data.filter(function (p) { return p.you; })[0];
  // All time starts on each person's first review, so line a friend's buckets up
  // with yours by date. Anything they learned before your start counts as
  // already known at your start.
  function alignAllTime(m, f, known) {
    var len = m.n, keys = ["learned", "reviews", "seconds", "new", "rev", "passed"];
    var out = {n: m.n, title: m.title, from: m.from, to: m.to, start: m.start, size: m.size,
      known_start: known == null ? null : known};
    keys.forEach(function (key) { out[key] = []; for (var i = 0; i < len; i++) out[key].push(0); });
    if (f && f.start && f.size) {
      var step = Math.round(m.size / 86400) || 1, fstep = Math.round(f.size / 86400) || 1;
      var shift = dayGap(m.start, f.start);   // days from your start to theirs
      if (f.known_start != null) out.known_start = f.known_start;
      keys.forEach(function (key) {
        (f[key] || []).forEach(function (v, j) {
          var b = Math.floor((shift + j * fstep) / step);
          if (b >= 0 && b < len) out[key][b] += v;
          else if (b < 0 && key === "learned" && out.known_start != null) out.known_start += v;
        });
      });
    }
    return out;
  }
  function dayGap(a, b) { return Math.round((Date.parse(b) - Date.parse(a)) / 864e5); }
  data.forEach(function (p) {
    if (p.you || !p.stats || !mine || !mine.stats) return;
    var gap = p.stats.day ? dayGap(p.stats.day, mine.stats.day) : 99;
    p.seen = gap;
    if (gap > 1) p.stats.streak = 0;
    var theirs = p.stats.periods || {};
    p.stats.periods = {};
    Object.keys(mine.stats.periods).forEach(function (k) {
      var m = mine.stats.periods[k], f = theirs[k];
      if (k === "all") { p.stats.periods[k] = alignAllTime(m, f, p.stats.known); return; }
      var src = f && f.start === m.start ? f : {};
      var len = m.reviews.length;
      function fit(arr) {
        var out = [];
        for (var i = 0; i < len; i++) out.push((arr && arr[i]) || 0);
        return out;
      }
      // known cards at the period's start: theirs if it's the same period,
      // otherwise whatever they knew when they last synced
      var ks = src === f ? f.known_start : p.stats.known;
      p.stats.periods[k] = {reviews: fit(src.reviews), seconds: fit(src.seconds),
        "new": fit(src["new"]), rev: fit(src.rev), passed: fit(src.passed),
        learned: fit(src.learned), known_start: ks == null ? null : ks,
        n: m.n, title: m.title, from: m.from, to: m.to, start: m.start, size: m.size};
    });
  });
  var periods = [
    {k: "week", label: "Week"},
    {k: "month", label: "Month"}, {k: "year", label: "Year"}
  ];
  var stats = [
    {k: "new", label: "New"}, {k: "time", label: "Time"},
    {k: "retention", label: "Retention"}, {k: "known", label: "Total cards"}
  ];
  var per = "week", st = "new";
  try {
    per = localStorage.getItem("flb-per") || per;
    st = localStorage.getItem("flb-stat") || st;
  } catch (e) {}
  if (!periods.some(function (p) { return p.k === per; })) per = "week";
  if (!stats.some(function (x) { return x.k === st; })) st = "known";
  // Total cards is only shown over all time; the other tabs keep your choice.
  var userPer = per;

  var panel = document.getElementById("flb");
  var btn = document.getElementById("flb-btn");
  var perTabs = panel.querySelector(".flb-periods");
  var statTabs = panel.querySelector(".flb-stats");
  var range = panel.querySelector(".flb-range");
  var chart = panel.querySelector(".flb-chart");
  var list = panel.querySelector(".flb-list");
  var SVG = "http://www.w3.org/2000/svg";

  btn.onclick = function (e) { e.stopPropagation(); panel.classList.toggle("open"); };
  panel.onclick = function (e) { e.stopPropagation(); };
  document.addEventListener("click", function () { panel.classList.remove("open"); });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") panel.classList.remove("open");
  });

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }
  function sv(tag, attrs, text) {
    var e = document.createElementNS(SVG, tag);
    for (var k in attrs) e.setAttribute(k, attrs[k]);
    if (text !== undefined) e.textContent = text;
    return e;
  }
  // you: solid black; each friend gets their own grey line style
  var FRIEND_LOOKS = [
    {color: "#8a8a8a", dash: "4 3", width: 1.5},
    {color: "#6e6e6e", dash: "0.5 3", width: 1.8},
    {color: "#a3a3a3", dash: "8 3 1 3", width: 1.5}
  ];
  function look(p) {
    if (p.you) return {color: "#222", dash: "", width: 1.7};
    return FRIEND_LOOKS[(p.slot || 0) % FRIEND_LOOKS.length];
  }

  function save() {
    try { localStorage.setItem("flb-per", userPer); localStorage.setItem("flb-stat", st); } catch (e) {}
  }

  // per-bucket values for a player/period/stat (time in minutes)
  function buckets(p, key) {
    var pd = p.stats.periods[per];
    if (key === "time") return pd.seconds.map(function (s) { return s / 60; });
    if (key === "known") return pd.learned || [];
    return pd[key];
  }
  function cumulative(arr) {
    var out = [], t = 0;
    arr.forEach(function (v) { t += v; out.push(t); });
    return out;
  }
  function total(p, key) {
    if (key === "retention") {
      // the big number is the last 7 days, so it's blank if that's too few reviews
      var s = retention(p), last = s[s.length - 1];
      if (!last) return null;
      if (p.stats.daily && last.i !== p.stats.periods[per].n - 1) return null;
      return last.v;
    }
    var sum = buckets(p, key).reduce(function (a, b) { return a + b; }, 0);
    if (key === "known") {
      var ks = p.stats.periods[per].known_start;
      return ks == null ? null : ks + sum;
    }
    return sum;
  }
  // Retention: rolling 7 days. Each point is the pass rate on review cards over
  // the 7 days up to that point, so it shows how you're doing now rather than
  // being dragged down by earlier weeks. A point needs 10+ reviews to show.
  var ROLL = 7, MIN_REVIEWS = 10;
  function isoDays(iso) { return Math.round(Date.parse(iso) / 864e5); }
  function retention(p) {
    var pd = p.stats.periods[per], daily = p.stats.daily;
    if (!daily || !pd.size || !pd.start) return runningRetention(p);
    var base = isoDays(daily.start), first = isoDays(pd.start);
    var step = Math.round(pd.size / 86400), out = [];
    for (var i = 0; i < pd.n; i++) {
      var end = first + (i + 1) * step - 1 - base;   // index of the bucket's last day
      var r = 0, g = 0;
      for (var k = end - ROLL + 1; k <= end; k++) {
        if (k >= 0 && k < daily.rev.length) { r += daily.rev[k]; g += daily.passed[k] || 0; }
      }
      if (r >= MIN_REVIEWS) out.push({i: i, v: 100 * g / r});
    }
    return out;
  }
  // Older versions only sent per-period totals: running average from the start.
  function runningRetention(p) {
    var pd = p.stats.periods[per];
    var rev = pd.rev || [], ok = pd.passed || [];
    var all = rev.reduce(function (a, b) { return a + b; }, 0);
    var need = Math.min(20, all), r = 0, g = 0, out = [];
    rev.forEach(function (n, i) {
      r += n; g += ok[i] || 0;
      if (all && r >= need && r > 0) out.push({i: i, v: 100 * g / r});
    });
    return out;
  }
  function fmt(key, v) {
    if (v == null) return "–";
    if (key === "retention") return v.toFixed(1) + "%";
    if (key === "time") {
      var m = Math.round(v);
      return m >= 60 ? Math.floor(m / 60) + "h " + ("0" + (m % 60)).slice(-2) + "m" : m + "m";
    }
    return Math.round(v).toLocaleString();
  }
  var units = {known: "cards", time: "", new: "new", retention: ""};

  function tabsInto(box, items, cur, set) {
    box.textContent = "";
    items.forEach(function (it) {
      var b = el("button", it.k === cur ? "on" : "", it.label);
      b.onclick = function () { set(it.k); save(); render(); };
      box.appendChild(b);
    });
  }

  // Smooth curve through the points (monotone cubic, like d3's curveMonotoneX):
  // it never overshoots, so a running total never looks like it dips.
  function smoothPath(pts) {
    var n = pts.length;
    if (!n) return "";
    if (n < 3) return pts.map(function (q, i) { return (i ? "L" : "M") + q[0] + "," + q[1]; }).join(" ");
    var h = [], d = [], m = [], i;
    for (i = 0; i < n - 1; i++) {
      h.push(pts[i + 1][0] - pts[i][0]);
      d.push(h[i] ? (pts[i + 1][1] - pts[i][1]) / h[i] : 0);
    }
    m[0] = d[0];
    m[n - 1] = d[n - 2];
    for (i = 1; i < n - 1; i++) {
      if (d[i - 1] * d[i] <= 0) { m[i] = 0; continue; }
      var pp = (d[i - 1] * h[i] + d[i] * h[i - 1]) / (h[i - 1] + h[i]);
      m[i] = (d[i] > 0 ? 1 : -1) * Math.min(Math.abs(d[i - 1]), Math.abs(d[i]), 0.5 * Math.abs(pp)) * 2;
    }
    var out = "M" + pts[0][0] + "," + pts[0][1];
    for (i = 0; i < n - 1; i++) {
      var t = h[i] / 3;
      out += " C" + (pts[i][0] + t) + "," + (pts[i][1] + m[i] * t) + " " +
        (pts[i + 1][0] - t) + "," + (pts[i + 1][1] - m[i + 1] * t) + " " +
        pts[i + 1][0] + "," + pts[i + 1][1];
    }
    return out;
  }

  function drawChart(players) {
    chart.textContent = "";
    chart.onmouseleave = null;
    var W = 364, H = 160, L = 4, R = 300, T = 14, B = 136;
    var live = players.filter(function (p) { return p.stats; });
    var n = live.length ? live[0].stats.periods[per].n : 1;
    var isRet = st === "retention", isKnown = st === "known";
    // each series is a list of {x: bucket position, v: value}
    var series = live.map(function (p) {
      if (isRet) return retention(p).map(function (d) { return {x: d.i + 1, v: d.v}; });
      var start = 0;
      if (isKnown) {
        start = p.stats.periods[per].known_start;
        if (start == null) return [];
      }
      var c = cumulative(buckets(p, st));
      return [{x: 0, v: start}].concat(c.map(function (v, i) { return {x: i + 1, v: start + v}; }));
    });
    var lo = 0, max = 0;
    if (isRet) {
      var vals = [];
      series.forEach(function (s) { s.forEach(function (d) { vals.push(d.v); }); });
      if (vals.length) {
        lo = Math.floor(Math.min.apply(null, vals)) - 2;
        max = Math.ceil(Math.max.apply(null, vals)) + 2;
        if (max - lo < 10) { var mid = (max + lo) / 2; lo = mid - 5; max = mid + 5; }
        if (max > 100) { lo -= max - 100; max = 100; }
        if (lo < 0) lo = 0;
      } else { lo = 0; max = 100; }
    } else if (isKnown) {  // zoom in on the range people are actually in
      var kv = [];
      series.forEach(function (s) { s.forEach(function (d) { kv.push(d.v); }); });
      if (kv.length) {
        var mn = Math.min.apply(null, kv), mx = Math.max.apply(null, kv);
        var pad = Math.max(5, (mx - mn) * 0.1);
        lo = Math.max(0, Math.floor(mn - pad)); max = Math.ceil(mx + pad);
      } else { lo = 0; max = 1; }
    } else {
      series.forEach(function (s) { if (s.length && s[s.length - 1].v > max) max = s[s.length - 1].v; });
      if (!max) max = 1;
    }
    function X(i) { return L + (R - L) * i / n; }
    function Y(v) { return B - (B - T) * (v - lo) / (max - lo); }
    if (isRet || isKnown) {  // faint scale so small changes read correctly
      [lo, max].forEach(function (v) {
        chart.appendChild(sv("text", {x: L, y: Y(v) + (v === lo ? -3 : 9), "font-size": 9,
          fill: "#b0b0b0"}, Math.round(v).toLocaleString() + (isRet ? "%" : "")));
      });
      chart.appendChild(sv("line", {x1: L, y1: Y(max) + .5, x2: R, y2: Y(max) + .5,
        stroke: "rgba(0,0,0,.06)", "stroke-width": 1, "stroke-dasharray": "2 3"}));
    }

    chart.appendChild(sv("line", {x1: L, y1: B + .5, x2: R, y2: B + .5,
      stroke: "rgba(0,0,0,.18)", "stroke-width": 1}));
    var pd0 = live.length ? live[0].stats.periods[per] : null;
    if (pd0) {
      chart.appendChild(sv("text", {x: L, y: B + 16, "font-size": 10, fill: "#9a9a9a",
        "class": "flb-fade flb-axis"}, pd0.from));
      chart.appendChild(sv("text", {x: R, y: B + 16, "font-size": 10, fill: "#9a9a9a",
        "text-anchor": "end", "class": "flb-fade flb-axis"}, pd0.to));
    }

    // end labels, nudged apart so they don't overlap
    var ends = [];
    live.forEach(function (p, idx) {
      var s = series[idx];
      if (!s.length) return;
      var you = p.you;
      chart.appendChild(sv("path", {d: smoothPath(s.map(function (d) { return [X(d.x), Y(d.v)]; })), fill: "none",
        stroke: look(p).color, "stroke-width": look(p).width,
        "stroke-dasharray": look(p).dash, "stroke-linejoin": "round", "stroke-linecap": "round"}));
      var last = s[s.length - 1];
      var ex = X(last.x), ey = Y(last.v);
      chart.appendChild(sv("circle", {cx: ex, cy: ey, r: 3, fill: look(p).color}));
      ends.push({x: ex, y: ey, p: p, v: last.v});
    });
    ends.sort(function (a, b) { return a.y - b.y; });
    for (var i = 1; i < ends.length; i++) {
      if (ends[i].y - ends[i - 1].y < 26) ends[i].y = ends[i - 1].y + 26;
    }
    ends.forEach(function (e) {
      chart.appendChild(sv("text", {x: e.x + 7, y: e.y + 4, "font-size": 13,
        "font-weight": 600, fill: "#222", "class": "flb-fade"}, fmt(st, e.v)));
      chart.appendChild(sv("text", {x: e.x + 7, y: e.y + 16, "font-size": 10,
        fill: "#9a9a9a", "class": "flb-fade"}, e.p.name));
    });

    if (isKnown && pd0) addHover(live, series, n, X, Y, pd0, T, B);
  }

  // Total cards: hover the graph to see everyone's total on that date.
  // A hairline, a dot on each line, the date on the axis and each total beside
  // its dot; the end labels fade while you hover.
  function addHover(live, series, n, X, Y, pd, T, B) {
    var step = Math.round(pd.size / 86400) || 1;
    var startMs = Date.parse(pd.start);
    function dateAt(i) {
      var days = i === 0 ? 0 : i * step - 1;   // point i is the end of bucket i-1
      var d = new Date(startMs + days * 864e5);
      return d.getUTCDate() + " " + ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul",
        "Aug", "Sep", "Oct", "Nov", "Dec"][d.getUTCMonth()];
    }
    var hov = sv("g", {style: "display:none; pointer-events:none"});
    chart.appendChild(hov);
    function show(i) {
      hov.textContent = "";
      var x = X(i);
      hov.appendChild(sv("line", {x1: x, y1: T - 4, x2: x, y2: B, stroke: "rgba(0,0,0,.18)",
        "stroke-width": 1}));
      var tags = [];
      live.forEach(function (p, idx) {
        var pt = series[idx].filter(function (d) { return d.x === i; })[0];
        if (!pt) return;
        var y = Y(pt.v);
        hov.appendChild(sv("circle", {cx: x, cy: y, r: 2.6, fill: look(p).color}));
        tags.push({y: y, v: pt.v, you: p.you});
      });
      tags.sort(function (a, b) { return a.y - b.y; });
      for (var k = 1; k < tags.length; k++) {
        if (tags[k].y - tags[k - 1].y < 12) tags[k].y = tags[k - 1].y + 12;
      }
      var right = x < (X(n) + X(0)) / 2;   // labels on whichever side has room
      tags.forEach(function (t) {
        hov.appendChild(sv("text", {x: x + (right ? 6 : -6), y: t.y + 3.5, "font-size": 10,
          "font-weight": t.you ? 600 : 400, fill: t.you ? "#222" : "#777",
          "text-anchor": right ? "start" : "end", stroke: "#eef0f0", "stroke-width": 3,
          "paint-order": "stroke", "stroke-linejoin": "round"}, Math.round(t.v).toLocaleString()));
      });
      hov.appendChild(sv("text", {x: x, y: B + 16, "font-size": 10, fill: "#222",
        "text-anchor": i === 0 ? "start" : i === n ? "end" : "middle"}, dateAt(i)));
      hov.style.display = "";
      fade(true);
    }
    function fade(on) {
      chart.querySelectorAll(".flb-fade").forEach(function (e) {
        var axis = e.getAttribute("class").indexOf("flb-axis") >= 0;
        e.style.transition = "opacity .12s"; e.style.opacity = on ? (axis ? "0" : ".15") : "";
      });
    }
    // one invisible strip per point, so no mouse maths is needed
    var w = (X(n) - X(0)) / Math.max(n, 1);
    for (var i = 0; i <= n; i++) {
      (function (i) {
        var strip = sv("rect", {x: X(i) - w / 2, y: 0, width: w, height: B + 20,
          fill: "transparent"});
        strip.addEventListener("mouseenter", function () { show(i); });
        chart.appendChild(strip);
      })(i);
    }
    chart.onmouseleave = function () { hov.style.display = "none"; fade(false); };
  }

  function render() {
    per = st === "known" ? "all" : userPer;
    tabsInto(perTabs, st === "known" ? [{k: "all", label: "All time"}] : periods,
      per, function (k) { if (k !== "all") userPer = k; });
    tabsInto(statTabs, stats, st, function (k) { st = k; });

    var players = data.slice().sort(function (a, b) {
      if (!a.stats) return 1;
      if (!b.stats) return -1;
      var ta = total(a, st), tb = total(b, st);
      if (ta == null) return 1;
      if (tb == null) return -1;
      return tb - ta;
    });
    var live = players.filter(function (p) { return p.stats; });
    range.textContent = live.length ? live[0].stats.periods[per].title : "";
    drawChart(players);

    list.textContent = "";
    players.forEach(function (p, i) {
      var row = el("div", "flb-row" + (p.stats ? "" : " pending"));
      var hasVal = p.stats && total(p, st) != null;
      row.appendChild(el("div", "flb-rank", hasVal ? String(i + 1) : "–"));
      var sw = sv("svg", {class: "flb-swatch", viewBox: "0 0 18 4"});
      var lk = look(p);
      sw.appendChild(sv("line", {x1: 1, y1: 2, x2: 17, y2: 2, stroke: p.stats ? lk.color : "#c4c4c4",
        "stroke-width": 2, "stroke-dasharray": lk.dash, "stroke-linecap": "round"}));
      row.appendChild(sw);
      var who = el("div", "flb-who");
      var name = el("div", "flb-name", p.name);
      var tag = [];
      if (p.you) tag.push("you");
      if (p.stats) tag.push(p.stats.streak + "-day streak");
      if (p.stats && p.seen > 1) tag.push("last synced " + p.seen + "d ago");
      if (tag.length) name.appendChild(el("small", "", tag.join(" · ")));
      who.appendChild(name);
      var val = el("div", "flb-val");
      if (p.stats) {
        var others = stats.filter(function (s) { return s.k !== st; }).map(function (s) {
          var u = s.k === "retention" ? "retention" : units[s.k];
          return fmt(s.k, total(p, s.k)) + (u ? " " + u : "");
        });
        who.appendChild(el("div", "flb-more", others.join("  ·  ")));
        var tv = total(p, st);
        val.textContent = fmt(st, tv);
        if (units[st] && tv != null) val.appendChild(el("small", "", units[st]));
      } else {
        who.appendChild(el("div", "flb-more", "not connected yet"));
      }
      row.appendChild(who);
      row.appendChild(val);
      list.appendChild(row);
    });
  }
  render();
})();
</script>
"""


def _render(deck_browser, content):
    try:
        cfg = _config()
        mine = compute_stats(mw.col.db, _day_cutoff(), year_start=cfg["year_start"])
        me = {"name": cfg["name"], "you": True, "stats": mine}
        friends = sync.members(STATE["meta"], STATE["stats"], cfg["name"])
        players = [me] + [{"name": f, "stats": STATE["stats"].get(f, {}).get("stats"),
                           "slot": i} for i, f in enumerate(friends)]
        data = json.dumps(players).replace("<", "\\u003c")
        content.stats += (
            CSS
            + HTML.replace("__ICON__", ICON)
            + JS.replace("__DATA__", data)
        )
        STATE["pending"] = (cfg["name"], json.dumps(mine, sort_keys=True))
        _send()
        _fetch()
    except Exception as e:  # never break the main screen
        _log("error:", e)


gui_hooks.deck_browser_will_render_content.append(_render)
gui_hooks.profile_did_open.append(_start)
