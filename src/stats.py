"""Works out Anki stats from the review log, bucketed over time.

Only uses `db.scalar`, `db.list` and `db.all`, so this file has no Anki imports.
"""

import datetime
import time

DAY = 86400
WEEK = 7 * DAY

YEAR_START = "2026-11-01"


def _periods(day_start, now, year_start):
    """(name, start, bucket size, buckets, buckets so far, title, from, to)"""
    lt = time.localtime(day_start)
    today = datetime.date(lt.tm_year, lt.tm_mon, lt.tm_mday)

    out = []
    hours = min(24, int((now - day_start) // 3600) + 1)
    out.append(("day", day_start, 3600, hours, hours, "Today", "", ""))

    wd = today.weekday()  # Monday = 0
    out.append(("week", day_start - wd * DAY, DAY, wd + 1, wd + 1, "This week", "Mon", "today"))

    md = today.day - 1
    out.append(("month", day_start - md * DAY, DAY, md + 1, md + 1,
                today.strftime("%B"), "1 " + today.strftime("%b"), "today"))

    try:
        ys = datetime.date.fromisoformat(year_start)
    except (TypeError, ValueError):
        ys = datetime.date.fromisoformat(YEAR_START)
    elapsed = max(0, (today - ys).days)
    size, step = (DAY, 1) if elapsed < 120 else (7 * DAY, 7)
    so_far = elapsed // step + 1
    out.append(("year", day_start - (so_far - 1) * size if step == 1 else
                day_start + DAY - so_far * size, size, so_far, so_far,
                "Since " + ys.strftime("%B"), "%d %s" % (ys.day, ys.strftime("%b")), "today"))
    return out


def _all_time(db, day_start):
    """From the Anki day of your first ever review up to today."""
    first = db.scalar("select min(id) from revlog where ease > 0")
    first_s = first / 1000 if first else day_start
    elapsed = max(0, int(-(-(day_start - first_s) // DAY)))  # days back, rounded up
    size, step = (DAY, 1) if elapsed < 120 else (7 * DAY, 7)
    so_far = elapsed // step + 1
    start = day_start - (so_far - 1) * size if step == 1 else day_start + DAY - so_far * size
    lt = time.localtime(max(start, first_s))
    label = "%d %s" % (lt.tm_mday, time.strftime("%b", lt))
    return ("all", start, size, so_far, so_far, "Since " + time.strftime("%B", lt), label, "today")


def compute_stats(db, day_cutoff, now=None, year_start=YEAR_START):
    """day_cutoff: unix seconds when the current Anki day ends."""
    now = now or time.time()
    day_start = day_cutoff - DAY
    periods_def = _periods(day_start, now, year_start)
    periods_def.append(_all_time(db, day_start))
    earliest = min(p[1] for p in periods_def)

    # first-ever answer of every card first studied in the window
    firsts = db.list(
        "select min(id) from revlog where ease > 0 group by cid having min(id) >= ?",
        earliest * 1000,
    )

    # cards you know: every card that has been studied and not reset to new.
    # `learned` spreads the ones first studied in the window over its buckets.
    known_now = db.scalar("select count() from cards where type != 0") or 0
    known_firsts = db.list(
        "select min(r.id) from revlog r join cards c on c.id = r.cid "
        "where r.ease > 0 and c.type != 0 group by r.cid having min(r.id) >= ?",
        earliest * 1000,
    )

    periods = {}
    for name, start, size, n, so_far, title, first_label, last_label in periods_def:
        reviews = [0] * so_far
        seconds = [0] * so_far
        new = [0] * so_far
        rev = [0] * so_far      # review-card answers (not new/learning cards)
        passed = [0] * so_far   # of those, answered Hard/Good/Easy
        for b, cnt, ok in db.all(
            "select (id / 1000 - ?) / ?, count(), sum(ease > 1) "
            "from revlog where ease > 0 and type = 1 and id >= ? group by 1",
            start, size, start * 1000,
        ):
            if 0 <= b < so_far:
                rev[b] = cnt
                passed[b] = ok or 0
        rows = db.all(
            "select (id / 1000 - ?) / ?, count(), coalesce(sum(time), 0) "
            "from revlog where ease > 0 and id >= ? group by 1",
            start, size, start * 1000,
        )
        for b, cnt, ms in rows:
            if 0 <= b < so_far:
                reviews[b] = cnt
                seconds[b] = round(ms / 1000)
        for first in firsts:
            b = int((first / 1000 - start) // size)
            if 0 <= b < so_far:
                new[b] += 1
        learned = [0] * so_far
        later = 0
        for first in known_firsts:
            if first >= start * 1000:
                later += 1
                b = int((first / 1000 - start) // size)
                if 0 <= b < so_far:
                    learned[b] += 1
        periods[name] = {
            "learned": learned, "known_start": max(0, known_now - later),
            "reviews": reviews, "seconds": seconds, "new": new, "n": n,
            "rev": rev, "passed": passed,
            "title": title, "from": first_label, "to": last_label,
            "start": time.strftime("%Y-%m-%d", time.localtime(start)),
            "size": size,
        }

    # Review-card answers per day, from 6 days before the earliest period up to
    # today, so a rolling 7-day retention can be worked out for every point.
    dstart = earliest - 6 * DAY
    ndays = int((day_start - dstart) // DAY) + 1
    drev, dpass = [0] * ndays, [0] * ndays
    for b, cnt, ok in db.all(
        "select (id / 1000 - ?) / ?, count(), sum(ease > 1) "
        "from revlog where ease > 0 and type = 1 and id >= ? group by 1",
        dstart, DAY, dstart * 1000,
    ):
        if 0 <= b < ndays:
            drev[b] = cnt
            dpass[b] = ok or 0

    return {"streak": _streak(db, day_cutoff), "periods": periods,
            "day": time.strftime("%Y-%m-%d", time.localtime(day_start)),
            "known": known_now,
            "daily": {"start": time.strftime("%Y-%m-%d", time.localtime(dstart)),
                      "rev": drev, "passed": dpass}}


def _streak(db, day_cutoff):
    # Number every Anki day so today is `today_idx`; all indexes stay positive.
    span = 20000
    base = day_cutoff - DAY * span
    today_idx = span - 1
    days = set(
        db.list(
            "select distinct (id / 1000 - ?) / ? from revlog where ease > 0 and id > ?",
            base, DAY, base * 1000,
        )
    )
    # Not studied yet today: yesterday's streak is still alive.
    day = today_idx if today_idx in days else today_idx - 1
    streak = 0
    while day in days:
        streak += 1
        day -= 1
    return streak
