#!/usr/bin/env python3
"""Post the Zart Instagram post that is due now.

Reads ../data.js (window.ZART_FEED). Slots: 08:00, 13:00, 19:00 Lagos time.
Media files come from ../export/<date>/ and must also be online at
BASE_URL/<date>/<file> (Instagram fetches them from there).

  python3 post.py --dry-run            show what is due now, post nothing
  python3 post.py --dry-run --next 3   show the next 3 posts
  python3 post.py --key d22-1 --dry-run
  python3 post.py                      post what is due now (cron uses this)

The token is never printed.
"""
import argparse, datetime as dt, json, os, sys, time, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LAGOS = dt.timezone(dt.timedelta(hours=1))  # Lagos has no daylight saving
DAY0 = dt.date(2026, 12, 1)                 # day 1 = 1 Dec 2026
API = "https://graph.facebook.com/v21.0"
VIDEO_STYLES = {"motion", "video"}
LOG = os.path.join(HERE, "posted.log")


def load_env():
    env = {}
    path = os.path.join(HERE, ".env")
    if os.path.exists(path):
        with open(path) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip()
    # In GitHub Actions the values come from secrets / variables instead.
    for k in ("IG_USER_ID", "IG_TOKEN", "BASE_URL", "AUTOPOST_ENABLED"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    return env


def load_feed():
    s = open(os.path.join(ROOT, "data.js"), encoding="utf-8").read()
    return json.loads(s[s.index("{"):s.rindex("}") + 1])


def when(p):
    d = DAY0 + dt.timedelta(days=p["day"] - 1)
    h, m = map(int, p["time"].split(":"))
    return dt.datetime(d.year, d.month, d.day, h, m, tzinfo=LAGOS)


def media_file(p):
    w = when(p)
    ext = "mp4" if p.get("style") in VIDEO_STYLES else "png"
    folder = w.strftime("%Y-%m-%d")
    name = f"zart-{w.day}{w.strftime('%b').lower()}-{w.strftime('%H-%M')}.{ext}"
    return folder, name


def posted_keys():
    if not os.path.exists(LOG):
        return set()
    return {line.split("\t")[1] for line in open(LOG) if "\t" in line}


def api(method, path, token, params=None):
    url = f"{API}/{path}"
    data = None
    if method == "GET" and params:
        url += "?" + urllib.parse.urlencode(params)
    elif params:
        data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        raise SystemExit(f"API error {e.code} on {method} {path}: {body}")


def publish(key, p, env, url):
    ig, token = env["IG_USER_ID"], env["IG_TOKEN"]
    params = {"caption": p.get("caption", "")}
    if p.get("style") in VIDEO_STYLES:
        params.update(media_type="REELS", video_url=url, share_to_feed="true",
                      cover_url=url[:-4] + ".png")  # cover = finished design
    else:
        params["image_url"] = url
    cid = api("POST", f"{ig}/media", token, params)["id"]
    for _ in range(60):  # wait up to ~5 min for Instagram to process it
        st = api("GET", cid, token, {"fields": "status_code"}).get("status_code")
        if st == "FINISHED":
            break
        if st in ("ERROR", "EXPIRED"):
            raise SystemExit(f"{key}: Instagram could not process the media ({st})")
        time.sleep(5)
    else:
        raise SystemExit(f"{key}: media still processing after 5 min")
    # Log BEFORE publishing: if the reply times out, the post may still go live,
    # and we must never post it twice.
    with open(LOG, "a") as f:
        f.write(f"{dt.datetime.now(LAGOS).isoformat(timespec='seconds')}\t{key}\tcontainer:{cid}\n")
    return api("POST", f"{ig}/media_publish", token, {"creation_id": cid})["id"]


def describe(key, p, env):
    folder, name = media_file(p)
    local = os.path.join(ROOT, "export", folder, name)
    base = env.get("BASE_URL", "TBD").rstrip("/")
    kind = "REEL" if p.get("style") in VIDEO_STYLES else "PHOTO"
    cap = p.get("caption", "")
    print(f"--- {key} · {when(p):%a %d %b %H:%M} Lagos · {kind} ({p.get('style')})")
    print(f"file:    {local} {'(ready)' if os.path.exists(local) else '(MISSING: run render.sh)'}")
    print(f"url:     {base}/{folder}/{name}")
    print(f"caption: {cap[:90].replace(chr(10), ' / ')}{'...' if len(cap) > 90 else ''}")
    return local, f"{base}/{folder}/{name}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="show, don't post")
    ap.add_argument("--key", help="post this one, e.g. d22-1")
    ap.add_argument("--next", type=int, default=0, help="list the next N posts")
    ap.add_argument("--window", type=int, default=45,
                    help="minutes after a slot it may still post (default 45)")
    a = ap.parse_args()

    env, feed, done = load_env(), load_feed(), posted_keys()
    now = dt.datetime.now(LAGOS)
    order = sorted(feed, key=lambda k: when(feed[k]))
    live = [k for k in order if feed[k].get("status") != "reserve"]

    if a.key:
        picks = [a.key] if a.key in feed else sys.exit(f"no post {a.key}")
    elif a.next:
        picks = [k for k in live if when(feed[k]) >= now - dt.timedelta(minutes=a.window)
                 and k not in done][:a.next]
    else:
        picks = [k for k in live if k not in done and
                 dt.timedelta(0) <= now - when(feed[k]) <= dt.timedelta(minutes=a.window)]

    if not picks:
        print(f"{now:%a %d %b %H:%M} Lagos: nothing due.")
        return
    for k in picks:
        if k in done:
            print(f"{k}: already posted, skipping.")
            continue
        local, url = describe(k, feed[k], env)
        if a.dry_run:
            print("dry run: nothing posted.")
            continue
        if env.get("AUTOPOST_ENABLED") != "1" and not a.key:
            print("AUTOPOST_ENABLED is not 1: switched off, nothing posted.")
            continue
        if env.get("BASE_URL", "TBD") in ("", "TBD"):
            sys.exit("BASE_URL is not set in .env, so Instagram can't fetch the file.")
        if not os.path.exists(local):
            sys.exit(f"{k}: media file missing, run render.sh first.")
        print(f"posted {k}: media id {publish(k, feed[k], env, url)}")


if __name__ == "__main__":
    main()
