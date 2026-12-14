# run2.py — 發文前重複檢查版（依【發文前重複檢查】1–5）
# 用法：python3 run2.py post.json [--dry]   --dry 只比對不發文
# post.json: key, img, fb, ig, th, title, source_url(可空), skip_platforms(可空 list)
import json, subprocess, time, sys, re, unicodedata, datetime
from urllib.parse import urlsplit, parse_qsl, urlencode
G = "https://graph.facebook.com/v21.0"; T = "https://graph.threads.net/v1.0"
PAGE, IGU, THU = "474377299081315", "17841401534615689", "40328618893449539"
PH = re.compile(r"^\s*（(見網站 API|已發佈|見網站)")

def curl(args):
    o = subprocess.run(['curl', '-sS', '-m', '60'] + args, capture_output=True, text=True).stdout
    try: return json.loads(o)
    except Exception: return {"raw": o[:300]}
def get(u): return curl([u])
def post(u, d):
    a = ['-X', 'POST', u]
    for k, v in d.items(): a += ['--data-urlencode', f'{k}={v}']
    return curl(a)

URL_RE = re.compile(r"https?://\S+")
def norm_url(u):
    s = urlsplit(u.rstrip('）)」，。'))
    return (s.netloc.lower().removeprefix("www.") + s.path.rstrip('/')).lower()
def urls(t): return {norm_url(u) for u in URL_RE.findall(t or "")}
def norm(t):
    t = unicodedata.normalize("NFKC", t or "")
    t = URL_RE.sub("", t)
    t = re.sub(r"#\S+", "", t)
    t = "".join(ch for ch in t if unicodedata.category(ch)[0] in "LN")  # 去空白、標點、emoji、符號
    return t.lower()
BOILER = re.compile(r"(資料來源|不構成投資建議|完整分析|完整文章|個人檔案有連結|^\s*#)")
def body(t):
    """去掉免責、資料來源、導流、hashtag 這類每篇都一樣的樣板行，只留內容"""
    return "\n".join(ln for ln in (t or "").splitlines() if not BOILER.search(ln))
def grams(t, n=4):
    t = norm(body(t)); return {t[i:i+n] for i in range(max(0, len(t)-n+1))}
def sim(a, b):
    A, B = grams(a), grams(b); return len(A & B) / max(1, len(A | B))
SIM_TH = 0.6   # 3f 門檻：近 30 天不同貼文實測最高約 0.3，完全重複為 1.0
def first_line(t):
    for ln in (t or "").splitlines():
        if ln.strip(): return norm(ln)
    return ""

FEEDS = {
    "fb": (f"{G}/{PAGE}/posts", "message,created_time,id", "message", "created_time"),
    "ig": (f"{G}/{IGU}/media", "caption,timestamp,id", "caption", "timestamp"),
    "th": (f"{T}/{THU}/threads", "text,timestamp,id", "text", "timestamp"),
}
def recent(pf, hours=48, minimum=30, cap=100):
    base, fields, tf, ts = FEEDS[pf]; out = []; after = None
    cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=hours)
    while len(out) < cap:
        u = f"{base}?fields={fields}&limit=25" + (f"&after={after}" if after else "")
        d = get(u); rows = d.get("data")
        if rows is None: return None, d.get("error", d)   # 讀取失敗
        for r in rows:
            t = datetime.datetime.fromisoformat(r[ts].replace("Z", "+00:00").replace("+0000", "+00:00"))
            out.append({"id": r["id"], "text": r.get(tf) or "", "time": t})
        after = d.get("paging", {}).get("cursors", {}).get("after")
        oldest = out[-1]["time"] if out else cutoff
        if not after or not rows or (len(out) >= minimum and oldest < cutoff): break
    inwin = [x for x in out if x["time"] >= cutoff]
    return (inwin if len(inwin) >= minimum else out[:minimum]), None

def check(p, pf, posts, n=None):
    """回傳命中規則（3b/3c/3d/3f）與貼文 id；None 表示沒命中"""
    mytext = {"fb": p["fb"], "ig": p["ig"], "th": p["th"]}[pf]
    heads = {h for h in [norm(p.get("title", "")), first_line(p["fb"]), first_line(p["ig"]), first_line(p["th"])] if len(h) >= 6}
    src = {norm_url(p["source_url"])} if p.get("source_url") else set()
    src |= {u for u in urls(p["fb"]) | urls(p["th"]) if "buytwstock" in u or "buyusstock" in u}
    my60 = norm(mytext)[:60]
    for x in (posts if n is None else posts[:n]):
        if src & urls(x["text"]): return "3b", x["id"]
        fl = first_line(x["text"])
        if fl and any(h == fl or h in fl or (len(fl) >= 6 and fl in h) for h in heads): return "3c", x["id"]
        if len(my60) >= 30 and norm(x["text"])[:60] == my60: return "3d", x["id"]
        if len(norm(body(mytext))) >= 20 and sim(mytext, x["text"]) >= SIM_TH: return "3f", x["id"]
    return None

def fb_pub(p):
    r = post(f"{G}/{PAGE}/photos", {"url": p['img'], "message": p['fb']}); return r.get("post_id") or r.get("id"), r
def last_check(p, pf):
    """真正 publish 前再讀最新 10 則比對一次，擋住同時間另一個程序先發出的情況"""
    latest, err = recent(pf, hours=1, minimum=10, cap=10)
    if latest is None: return ("讀不到", None)
    return check(p, pf, latest, n=10)
class Dup(Exception): pass
def ig_pub(p):
    r = post(f"{G}/{IGU}/media", {"image_url": p['img'], "caption": p['ig']}); c = r.get("id")
    if not c: return None, r
    for _ in range(12):
        s = get(f"{G}/{c}?fields=status_code").get("status_code")
        if s in ("FINISHED", "ERROR"): break
        time.sleep(5)
    h = last_check(p, "ig")
    if h: raise Dup(h)
    r = post(f"{G}/{IGU}/media_publish", {"creation_id": c}); return r.get("id"), r
def th_pub(p):
    r = post(f"{T}/{THU}/threads", {"media_type": "IMAGE", "image_url": p['img'], "text": p['th']}); c = r.get("id")
    if not c: return None, r
    time.sleep(30)
    h = last_check(p, "th")
    if h: raise Dup(h)
    r = post(f"{T}/{THU}/threads_publish", {"creation_id": c}); return r.get("id"), r
PUB = {"fb": fb_pub, "ig": ig_pub, "th": th_pub}

def main():
    p = json.load(open(sys.argv[1])); dry = "--dry" in sys.argv
    for k in ("fb", "ig", "th"):
        if not (p.get(k) or "").strip() or PH.match(p[k]):
            print(json.dumps({"abort": f"{k} 是佔位文字或空白，依第 1 條不發"}, ensure_ascii=False)); sys.exit(2)
    res = {}
    for pf in ("fb", "ig", "th"):
        if pf in p.get("skip_platforms", []): res[pf] = {"skipped": True}; continue
        posts, err = recent(pf)
        if posts is None: res[pf] = {"not_sent": "讀不到最近貼文，不確定就不發", "err": err}; continue
        hit = check(p, pf, posts)
        if hit: res[pf] = {"dup": hit[0], "id": hit[1]}; continue
        if dry: res[pf] = {"dry_run": "未命中，會發", "checked": len(posts)}; continue
        calls = []
        for attempt in (1, 2):
            try:
                i, r = PUB[pf](p)
            except Dup as e:
                i = None; calls.append({"attempt": attempt, "dup_at_last_check": e.args[0][0], "id": e.args[0][1]})
                res[pf] = {"dup": "發佈前最後比對:" + str(e.args[0][0]), "id": e.args[0][1]}; break
            calls.append({"attempt": attempt, "id": i, "resp": r if not i else None})
            if i: break
            time.sleep(60)                                   # 第 5 條：先等 60 秒再查最新 10 則
            latest, _ = recent(pf, minimum=10, cap=10)
            h = check(p, pf, latest or [], n=10)
            if h: i = h[1]; calls.append({"found_after_error": h[0], "id": i}); break
        if pf in res and "dup" in res[pf]: pass
        else: res[pf] = {"id": i, "calls": calls} if i else {"err": calls}
        json.dump(res, open('result.json', 'w'), ensure_ascii=False)   # 拿到 id 立刻落地
        print(pf, json.dumps(res[pf], ensure_ascii=False), flush=True)
    json.dump(res, open('result.json', 'w'), ensure_ascii=False)
    print(json.dumps(res, ensure_ascii=False))
main()
