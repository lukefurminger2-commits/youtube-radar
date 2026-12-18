#!/usr/bin/env python3
"""Daily radar: finds recent YouTube videos that are beating their channel's usual views.

Standard library only, so GitHub Actions can run it with nothing installed.
Cost per run (YouTube Data API units): 100 per search query + about 1 per 50 new videos.
Channel scoring uses YouTube's public channel feeds, which are free.

Environment:
  YT_API_KEY  your YouTube Data API key (a GitHub secret)
  YT_BASE / FEED_BASE  only for testing against a fake server
"""
import concurrent.futures as cf
import datetime as dt
import json
import os
import re
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
KEY = os.environ.get("YT_API_KEY", "").strip()
YT = os.environ.get("YT_BASE", "https://www.googleapis.com/youtube/v3/")
FEED = os.environ.get("FEED_BASE", "https://www.youtube.com/feeds/videos.xml")
NOW = dt.datetime.now(dt.timezone.utc)
TODAY = NOW.strftime("%Y-%m-%d")
CFG = json.load(open(os.path.join(ROOT, "radar_config.json"), encoding="utf-8"))
units = 0


class QuotaError(Exception):
    pass


def http(url, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "youtube-research-radar/1"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            if e.code == 404:
                return None
            if e.code in (400, 401, 403):
                safe = re.sub(r"(?i)key=[^&\" ]+", "key=***", body)[:300]
                raise QuotaError(f"YouTube said {e.code}: {safe}")
            time.sleep(2 * (i + 1))
        except Exception:
            time.sleep(2 * (i + 1))
    return None


def yt(endpoint, cost, **params):
    global units
    params["key"] = KEY
    raw = http(YT + endpoint + "?" + urllib.parse.urlencode(params))
    units += cost
    return json.loads(raw) if raw else {}


def iso_dur(s):
    m = re.match(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", s or "")
    if not m:
        return None
    d, h, mi, se = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + se


def age_days(iso):
    try:
        return max(0, (NOW - dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))).days)
    except Exception:
        return None


def load(path, default):
    try:
        return json.load(open(os.path.join(ROOT, path), encoding="utf-8"))
    except Exception:
        return default


def get_lock():
    """With a RADAR_PASSWORD secret everything is saved encrypted (safe for a public repo)."""
    pw = os.environ.get("RADAR_PASSWORD", "")
    if not pw:
        if os.path.exists(os.path.join(ROOT, "docs", "data", "salt.json")):
            sys.exit("This repository's data is encrypted but the RADAR_PASSWORD secret is missing. "
                     "Add it in Settings > Secrets and variables > Actions. Nothing was saved.")
        return None
    from lock import Lock
    return Lock(ROOT, pw)


def drop(path):
    full = os.path.join(ROOT, path)
    if os.path.isdir(full):
        import shutil
        shutil.rmtree(full)
    elif os.path.exists(full):
        os.remove(full)


def save(path, data, indent=None):
    full = os.path.join(ROOT, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=indent, separators=None if indent else (",", ":"))


def video_details(ids):
    """Title, channel, views, length and date for up to 50 videos per unit."""
    out = {}
    ids = list(dict.fromkeys(ids))
    for i in range(0, len(ids), 50):
        d = yt("videos", 1, part="snippet,statistics,contentDetails", id=",".join(ids[i:i + 50]))
        for it in d.get("items", []):
            sn, st = it["snippet"], it.get("statistics", {})
            out[it["id"]] = {
                "id": it["id"], "title": sn["title"], "channel_id": sn["channelId"], "channel_name": sn["channelTitle"],
                "posted_at": sn["publishedAt"], "views": int(st.get("viewCount", 0)),
                "duration_s": iso_dur(it.get("contentDetails", {}).get("duration")),
                "thumb": (sn.get("thumbnails", {}).get("medium") or {}).get("url", ""),
                "lang": (sn.get("defaultAudioLanguage") or sn.get("defaultLanguage") or "").lower(),
            }
    return out


ENTRY = re.compile(r"<entry>(.*?)</entry>", re.S)
# Japanese, Chinese, Korean, Thai, Arabic, Cyrillic, Hebrew and Devanagari scripts
FOREIGN = re.compile(r"[\u0400-\u04ff\u0590-\u06ff\u0900-\u097f\u0e00-\u0e7f\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")


def feed(cid):
    """Latest 15 uploads of a channel, with views. Free: no key, no units."""
    x = http(f"{FEED}?channel_id={cid}")
    if not x:
        return cid, None
    out = []
    for e in ENTRY.findall(x):
        g = lambda p: (re.search(p, e, re.S) or [None, None])[1]
        vid = g(r"<yt:videoId>(.*?)</yt:videoId>")
        if not vid:
            continue
        title = g(r"<title>(.*?)</title>") or ""
        for a, b in (("&amp;", "&"), ("&quot;", '"'), ("&#39;", "'"), ("&lt;", "<"), ("&gt;", ">")):
            title = title.replace(a, b)
        out.append({"id": vid, "title": title, "posted_at": g(r"<published>(.*?)</published>"),
                    "views": int(g(r'views="(\d+)"') or 0), "channel_name": g(r"<name>(.*?)</name>") or ""})
    return cid, out


def write_summary(out, rows):
    """radar/TODAY.md: a page you can read on GitHub, phone included."""
    on = [r for r in rows if r["on_topic"]]
    lines = [f"# Radar: {TODAY}", "",
             f"{out['searches']} searches, {out['channels_checked']} channels checked, about {out['units_used']} YouTube units. "
             "Score = views / median of the channel's last 10 long videos. Hottest = score x2 this week, x1.5 last fortnight.", ""]
    for n in out["notes"]:
        lines += [f"> **Note:** {n}", ""]

    def table(title, items):
        nonlocal lines
        lines += [f"## {title}", "", "| Score | Views | Age | Channel | Video |", "|---:|---:|---:|---|---|"]
        for r in items:
            sc = f"{r['x']:.1f}x" if r["x"] else "new channel"
            t = r["title"].replace("|", "/")
            lines.append(f"| {sc} | {r['views']:,} | {r['age']}d | {r['channel_name'].replace('|', '/')} | [{t}]({r['url']}) |")
        lines.append("")

    table("Hottest this week", [r for r in on if r["age"] <= 7][:30])
    table("New today", [r for r in on if r["first_seen"] == TODAY][:30])
    table("Small or new channels", [r for r in on if r["small_channel"] or r["x"] is None][:20])
    with open(os.path.join(ROOT, "radar", "TODAY.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def main():
    if not KEY:
        sys.exit("No YT_API_KEY. Add it as a repository secret (Settings > Secrets and variables > Actions).")
    lock = get_lock()
    empty = {"channels": {}, "durations": {}, "first_seen": {}}
    lib = lock.load("data/library.enc.json", None) if lock else None
    lib = lib or load("data/library.json", empty)
    chans, durs, first = lib["channels"], lib["durations"], lib["first_seen"]
    for c in CFG.get("seed_channels", []):
        chans.setdefault(c["id"], {"name": c["name"], "added": TODAY, "via": "seed"})
    notes, found_by = [], {}

    # 1. Sweep: most-viewed videos of the last few days for each query, from any channel.
    after = (NOW - dt.timedelta(days=CFG["recent_days"])).strftime("%Y-%m-%dT%H:%M:%SZ")
    bands = CFG.get("duration_rotation") or ["any"]
    band = bands[NOW.timetuple().tm_yday % len(bands)]
    done = 0
    for q in CFG["queries"]:
        if units + 101 > CFG["unit_budget"]:
            notes.append(f"Stopped searching at the unit budget ({CFG['unit_budget']}).")
            break
        try:
            d = yt("search", 100, part="id", type="video", q=q, order="viewCount", publishedAfter=after,
                   maxResults=50, relevanceLanguage="en", videoDuration=band)
        except QuotaError as e:
            notes.append(f"Searches stopped: {e}")
            break
        done += 1
        for it in d.get("items", []):
            vid = it.get("id", {}).get("videoId")
            if vid:
                found_by.setdefault(vid, []).append(q)
    vids = {}
    try:
        vids = video_details(list(found_by))
    except QuotaError as e:
        notes.append(f"Video details failed: {e}")
    for v in vids.values():
        v["found_by"] = found_by.get(v["id"], [])
        durs[v["id"]] = v["duration_s"]
        if v["channel_id"] not in chans:
            chans[v["channel_id"]] = {"name": v["channel_name"], "added": TODAY, "via": "search: " + v["found_by"][0]}

    # 2. Free scoring: every library channel's public feed.
    feeds = {}
    with cf.ThreadPoolExecutor(8) as pool:
        for cid, items in pool.map(feed, list(chans)):
            if items is not None:
                feeds[cid] = items
    need = [e["id"] for items in feeds.values() for e in items if e["id"] not in durs]
    try:
        for vid, d in video_details(need).items():
            durs[vid] = d["duration_s"]
    except QuotaError as e:
        notes.append(f"Length check stopped: {e}. Some Shorts may be counted.")

    def is_long(vid):
        d = durs.get(vid)
        return d is None or d > 180

    for cid, items in feeds.items():
        c = chans[cid]
        c["name"] = (items[0]["channel_name"] if items else "") or c["name"]
        basis = [e["views"] for e in items if is_long(e["id"]) and (age_days(e["posted_at"]) or 0) >= 3][:10]
        med = statistics.median(basis) if len(basis) >= CFG.get("min_basis", 5) else None
        c["median"] = med if med and med >= CFG.get("min_median", 1000) else None
        c["tiny"] = bool(med is not None and med < CFG.get("min_median", 1000))
        c["basis"] = len(basis)
        c["feed_size"] = len(items)
        c["checked"] = TODAY

    # 3. Candidates: sweep results plus recent uploads from every library channel.
    cand = dict(vids)
    for cid, items in feeds.items():
        for e in items:
            if e["id"] not in cand and (age_days(e["posted_at"]) or 99) <= CFG["max_age_days"]:
                cand[e["id"]] = {**e, "channel_id": cid, "duration_s": durs.get(e["id"]),
                                 "thumb": f"https://i.ytimg.com/vi/{e['id']}/mqdefault.jpg", "found_by": []}
    topic = re.compile(CFG["keywords"], re.I)
    rows = []
    for v in cand.values():
        age = age_days(v["posted_at"])
        if age is None or age > CFG["max_age_days"]:
            continue
        c = chans.get(v["channel_id"], {})
        med = c.get("median")
        x = v["views"] / med if med else None
        if (x is not None and x < CFG["min_x"]) or (x is None and v["views"] < CFG["unscored_min_views"]):
            continue
        if v["views"] < CFG.get("min_views", 10000):
            continue
        short = bool(v.get("duration_s") and v["duration_s"] <= 180)
        if short and not CFG.get("include_shorts", False):
            continue
        if CFG.get("english_only", True) and (FOREIGN.search(v["title"]) or
                                              (v.get("lang") and not v["lang"].startswith("en"))):
            continue
        boost = 2 if age <= 7 else 1.5 if age <= 14 else 1
        first.setdefault(v["id"], TODAY)
        rows.append({
            "id": v["id"], "url": "https://www.youtube.com/watch?v=" + v["id"], "title": v["title"],
            "channel_id": v["channel_id"], "channel_name": c.get("name") or v.get("channel_name", ""),
            "views": v["views"], "posted_at": v["posted_at"], "age": age, "duration_s": v.get("duration_s"),
            "thumb": v.get("thumb", ""), "median": med, "x": round(x, 2) if x else None,
            "heat": round((x if x else v["views"] / 25000) * boost, 2),
            "short": bool(v.get("duration_s") and v["duration_s"] <= 180),
            "on_topic": bool(topic.search(v["title"])), "found_by": v.get("found_by", []),
            "small_channel": c.get("feed_size", 15) < 15, "first_seen": first[v["id"]],
            "channel_added": c.get("added"),
        })
        if x and x >= 3:
            c["last_hit"] = TODAY
    rows.sort(key=lambda r: -r["heat"])
    rows = rows[: CFG["keep"]]

    # 4. Tidy the library so it stays small enough to check every day.
    keep_since = (NOW - dt.timedelta(days=90)).strftime("%Y-%m-%d")
    if len(chans) > CFG["max_channels"]:
        spare = sorted((k for k, c in chans.items() if c.get("via") != "seed"),
                       key=lambda k: chans[k].get("last_hit") or chans[k].get("added") or "")
        for k in spare[: len(chans) - CFG["max_channels"]]:
            del chans[k]
    live = {r["id"] for r in rows} | {e["id"] for items in feeds.values() for e in items}
    lib["durations"] = {k: v for k, v in durs.items() if k in live or k in vids}
    lib["first_seen"] = {k: v for k, v in first.items() if v >= keep_since}

    out = {"generated": NOW.strftime("%Y-%m-%dT%H:%M:%SZ"), "units_used": units, "searches": done,
           "queries": CFG["queries"][:done], "channels_tracked": len(chans), "channels_checked": len(feeds),
           "notes": notes, "videos": rows}
    if lock:
        lock.save("docs/data/latest.enc.json", out)
        lock.save(f"docs/data/history/{TODAY}.enc.json", {**out, "videos": rows[:100]})
        lock.save("data/library.enc.json", lib)
        tests = load("data/tests.json", None)
        if tests is not None:
            have = lock.load("docs/data/tests.enc.json", {"runs": []})
            lock.save("docs/data/tests.enc.json", {"runs": (have["runs"] + tests.get("runs", []))[:20]})
        for old in ("radar", "data/library.json", "data/tests.json"):
            drop(old)
    else:
        save("radar/latest.json", out)
        save(f"radar/history/{TODAY}.json", {**out, "videos": rows[:100]})
        write_summary(out, rows)
        save("data/library.json", lib)
    print(f"Radar {TODAY}: {done} searches, {len(feeds)}/{len(chans)} channel feeds, {len(rows)} videos kept, "
          f"about {units} units used.")
    for n in notes:
        print("NOTE:", n)
    if done == 0 and CFG["queries"]:
        sys.exit("No searches worked (see NOTE above). Check the YT_API_KEY secret and the key's allowance.")
    if lock:
        print("Results saved encrypted; open the web page to read them.")
        return
    for r in rows[:15]:
        print(f"  {('%.1fx' % r['x']) if r['x'] else 'new ch':>7}  {r['views']:>10,}  {r['age']:>2}d  "
              f"{r['channel_name'][:20]:20}  {r['title'][:60]}")


if __name__ == "__main__":
    main()
