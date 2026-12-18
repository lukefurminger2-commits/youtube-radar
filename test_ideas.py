#!/usr/bin/env python3
"""Tests video ideas against what already exists on YouTube (the app's rules).

For each idea: one search (15 results, English), Shorts dropped, then a verdict:
  big = 100K+ views; recent = posted within 730 days
  busy = 3+ recent big | with room = 1-2 recent big | old supply = big but none recent
  some interest = a 20K+ video | unproven = none of those
  flag: 3+ videos under 1,000 views from the last year (people tried, nobody watched)
The top 3 videos are scored against their channel's median (last 10 long videos, free feeds).

Input (env IDEAS, from the workflow's "payload" box), either:
  encrypted {"v":1,"iv":..,"ct":..} made by the web page, holding {"req":..,"ideas":[{"title","query"}]}
  or plain text, one idea per line: "title | search words"
Idea text is never printed to the log.
"""
import datetime as dt
import json
import os
import re
import statistics
import sys

import sweep
from sweep import QuotaError, age_days, feed, video_details, yt

ROOT = sweep.ROOT
STOP = set("the a an of in to and for is was were has have with on at by it its this that how why what every "
           "time times you your be got get".split())


def parse(raw, lock):
    raw = raw.strip()
    if raw.startswith("{"):
        blob = json.loads(raw)
        body = lock.dec(blob) if "ct" in blob else blob
        return body.get("req") or "", body["ideas"]
    ideas = []
    for line in raw.splitlines():
        if line.strip():
            t, _, q = line.partition("|")
            ideas.append({"title": t.strip(), "query": (q or t).strip()})
    return "", ideas


def words(s):
    return {w for w in re.findall(r"[a-z0-9]+", s.lower().replace("é", "e")) if w not in STOP and len(w) > 1}


def verdict(vs):
    big = [v for v in vs if v["views"] >= 100000]
    recent_big = [v for v in big if v["age"] is not None and v["age"] <= 730]
    tiny_new = [v for v in vs if v["views"] < 1000 and v["age"] is not None and v["age"] <= 365]
    if len(recent_big) >= 3:
        verd = "busy"
    elif recent_big:
        verd = "with room"
    elif big:
        verd = "old supply"
    elif any(v["views"] >= 20000 for v in vs):
        verd = "some interest"
    else:
        verd = "unproven"
    return verd, len(big), len(recent_big), len(tiny_new) >= 3


def main():
    lock = sweep.get_lock()
    if not sweep.KEY:
        sys.exit("No YT_API_KEY secret.")
    req, ideas = parse(os.environ.get("IDEAS", ""), lock)
    if not ideas:
        sys.exit("No ideas given.")
    results, left, medians = [], [], {}
    for n, idea in enumerate(ideas):
        try:
            d = yt("search", 100, part="id", type="video", q=idea["query"], maxResults=15, relevanceLanguage="en")
            ids = [it["id"]["videoId"] for it in d.get("items", []) if it.get("id", {}).get("videoId")]
            det = video_details(ids)
        except QuotaError as e:
            left = ideas[n:]
            print(f"Stopped at idea {n + 1} of {len(ideas)}: {str(e)[:160]}")
            break
        qw = words(idea["query"])
        vs = []
        for vid in ids:
            v = det.get(vid)
            if not v:
                continue
            short = bool(v["duration_s"] and v["duration_s"] <= 180)
            match = round(len(qw & words(v["title"])) / max(1, len(qw)), 2)
            vs.append({"id": vid, "title": v["title"], "channel": v["channel_name"], "channel_id": v["channel_id"],
                       "views": v["views"], "age": age_days(v["posted_at"]), "posted": v["posted_at"][:10],
                       "dur": v["duration_s"], "short": short, "match": match,
                       "keep": (not short) and match >= 0.34})
        kept = [v for v in vs if v["keep"]]
        verd, big, rbig, flag = verdict(kept)
        top = sorted(kept, key=lambda v: -v["views"])[:3]
        results.append({"title": idea["title"], "query": idea["query"], "verdict": verd, "big": big,
                        "recent_big": rbig, "tiny_flag": flag, "kept": len(kept), "videos": vs,
                        "top": [v["id"] for v in top]})
        print(f"Idea {n + 1}: {len(vs)} results, {len(kept)} kept, verdict {verd}")

    # Score the top videos against their channel's usual views (free feeds + 1 unit per 50 lengths).
    chans = {vid_ch for r in results for v in r["videos"] if v["id"] in r["top"] for vid_ch in [v["channel_id"]]}
    feeds = dict(feed(c) for c in chans)
    need = [e["id"] for items in feeds.values() if items for e in items]
    try:
        durs = {k: v["duration_s"] for k, v in video_details(need).items()}
    except QuotaError:
        durs = {}
    for c, items in feeds.items():
        if not items:
            continue
        basis = [e["views"] for e in items
                 if (durs.get(e["id"]) or 999) > 180 and (age_days(e["posted_at"]) or 0) >= 3][:10]
        medians[c] = {"median": statistics.median(basis) if len(basis) >= 3 else None, "basis": len(basis)}
    for r in results:
        for v in r["videos"]:
            m = medians.get(v["channel_id"], {})
            if v["id"] in r["top"] and m.get("median"):
                v["median"], v["x"] = m["median"], round(v["views"] / m["median"], 2)

    run = {"req": req, "generated": sweep.NOW.strftime("%Y-%m-%dT%H:%M:%SZ"), "units_used": sweep.units,
           "results": results, "not_tested": left}
    if lock:
        path, store = "docs/data/tests.enc.json", lock.load("docs/data/tests.enc.json", {"runs": []})
    else:
        path, store = "data/tests.json", sweep.load("data/tests.json", {"runs": []})
    store["runs"] = [run] + store["runs"][:19]
    (lock.save if lock else sweep.save)(path, store)
    print(f"Tested {len(results)} of {len(ideas)} ideas, about {sweep.units} units.")


if __name__ == "__main__":
    main()
