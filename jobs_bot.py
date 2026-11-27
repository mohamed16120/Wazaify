#!/usr/bin/env python3
"""Gulf + Egypt jobs aggregator -> Telegram channel. Free, stdlib only."""
import os, re, json, time, html, hashlib, unicodedata, sys
import urllib.request, urllib.parse, urllib.error
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")          # e.g. @MyJobsChannel
ADMIN_ID = os.environ.get("ADMIN_CHAT_ID", "")            # optional, your personal chat id
DRY_RUN = os.environ.get("DRY_RUN") == "1"
HERE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(HERE, "seen.json")
CONFIG_FILE = os.path.join(HERE, "sources.json")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"

COUNTRIES = {
    "SA": ("🇸🇦", "Saudi", "السعودية"),
    "AE": ("🇦🇪", "UAE", "الإمارات"),
    "KW": ("🇰🇼", "Kuwait", "الكويت"),
    "QA": ("🇶🇦", "Qatar", "قطر"),
    "BH": ("🇧🇭", "Bahrain", "البحرين"),
    "JO": ("🇯🇴", "Jordan", "الأردن"),
    "LY": ("🇱🇾", "Libya", "ليبيا"),
    "EG": ("🇪🇬", "Egypt", "مصر"),
}
GULF = {"SA", "AE", "KW", "QA", "BH"}

# Keywords are matched on normalized text (see norm()). Latin words use word boundaries.
KEYWORDS = {
    "SA": ["السعوديه", "سعودي", "ksa", "saudi", "riyadh", "الرياض", "جده", "jeddah", "الدمام", "dammam",
           "الخبر", "khobar", "neom", "نيوم", "الجبيل", "jubail", "تبوك", "ابها", "المدينه المنوره", "مكه المكرمه", "🇸🇦", "+966"],
    "AE": ["الامارات", "emirates", "uae", "dubai", "دبي", "ابوظبي", "abu dhabi", "الشارقه", "sharjah",
           "عجمان", "ajman", "راس الخيمه", "🇦🇪", "+971"],
    "KW": ["الكويت", "kuwait", "حولي", "الفروانيه", "الاحمدي", "🇰🇼", "+965"],
    "QA": ["قطر", "qatar", "الدوحه", "doha", "🇶🇦", "+974"],
    "BH": ["البحرين", "bahrain", "المنامه", "manama", "🇧🇭", "+973"],
    "JO": ["الاردن", "jordan", "amman", "aqaba", "العقبه", "اربد", "الزرقاء", "🇯🇴", "+962"],
    "LY": ["ليبيا", "libya", "بنغازي", "benghazi", "مصراته", "misrata", "🇱🇾", "+218"],
    "EG": ["مصر(?!ف|ات|ي)", "egypt", "القاهره", "cairo", "الجيزه", "giza", "الاسكندريه", "alexandria",
           "العاشر من رمضان", "اكتوبر", "التجمع الخامس", "🇪🇬", r"\+20 ?1\d"],
}
OMAN = ["سلطنه عمان", "oman", "مسقط", "muscat", "🇴🇲", "+968"]
GULF_WORDS = ["الخليج", "gulf", "gcc"]

JOB_WORDS = ["وظيف", "وظائف", "مطلوب", "شاغر", "شواغر", "توظيف", "تعلن", "يعلن", "فرص عمل", "فرصه عمل", "فرصة عمل",
             "hiring", "vacanc", "job", "career", "apply", "recruit", "we are looking", "looking for", "opening", "urgent"]
BLOCK_WORDS = ["دوره", "دورات", "course", "webinar", "للبيع", "اعلان ممول", "ad اعلان", "sponsored", "قرض", "تمويل شخصي", "forex", "فوركس", "crypto", "ارفع سيرتك"]
SCAM_PATTERNS = [r"رسوم (?:تسجيل|تامين|تاشير|اجراءات)", r"registration fee", r"processing fee", r"visa fee",
                 r"western union", r"ادفع", r"تحويل مبلغ", r"send money", r"security deposit"]
PROMO_LINE = re.compile(r"(t\.me/|telegram\.me|wa\.me|whatsapp\.com|linktr\.ee|انضم|اشترك|اشتراك|follow|join us|join the|share this|"
                        r"تابع جديد|قناتنا|للنشر|انشر|رابط القناة|subscribe|تابعنا|شارك|للاعلان|للإعلان)", re.I)
URL_RE = re.compile(r"https?://[^\s<>\"')]+")
BAD_URL = re.compile(r"(t\.me|telegram\.me|wa\.me|whatsapp\.com|linktr\.ee|facebook\.com|instagram\.com|twitter\.com|x\.com|youtube\.com|tiktok\.com)", re.I)


def log(*a):
    print(*a, flush=True)


def http_get(url, timeout=25, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def tg_api(method, payload):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    data = urllib.parse.urlencode(payload).encode()
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=30) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            if e.code == 429:
                try:
                    wait = json.loads(body)["parameters"]["retry_after"]
                except Exception:
                    wait = 10
                time.sleep(min(wait + 1, 60))
                continue
            log("telegram error", e.code, body[:200])
            return None
        except Exception as e:
            log("telegram exception", e)
            time.sleep(3)
    return None


def notify_admin(text):
    if ADMIN_ID and BOT_TOKEN and not DRY_RUN:
        tg_api("sendMessage", {"chat_id": ADMIN_ID, "text": text[:3500]})


# ---------- text helpers ----------
def norm(s):
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = re.sub(r"[\u064B-\u065F\u0670\u0640]", "", s)          # tashkeel + tatweel
    s = re.sub("[أإآ]", "ا", s)
    s = s.replace("ى", "ي").replace("ة", "ه")
    return s


def kw_match(text, kw):
    k = norm(kw) if not any(c in kw for c in "(\\") else kw
    if re.fullmatch(r"[a-z0-9 ]+", k):
        return re.search(r"\b" + re.escape(k) + r"\b", text) is not None
    if k.startswith("+"):
        return k in text.replace(" ", "")
    if any(c in k for c in "(\\"):
        return re.search(k, text) is not None
    return k in text


def detect_countries(text, default=None):
    t = norm(text)
    scores = {}
    for code, kws in KEYWORDS.items():
        n = sum(1 for k in kws if kw_match(t, k))
        if n:
            scores[code] = n
    if not scores:
        if any(kw_match(t, k) for k in OMAN):
            return []                       # Oman only: not in our list
        if default:
            return [default]
        if any(w in t for w in GULF_WORDS):
            return ["GULF"]
        return []
    ranked = sorted(scores, key=lambda c: -scores[c])[:3]
    return ranked


def hashtags(codes):
    tags = []
    if codes == ["GULF"]:
        return "#Gulf #الخليج"
    for c in codes:
        _, en, ar = COUNTRIES[c]
        tags += ["#" + en, "#" + ar.replace(" ", "_")]
    if len([c for c in codes if c in GULF]) > 1:
        tags.append("#Gulf")
    return " ".join(tags)


def flags(codes):
    return "".join(COUNTRIES[c][0] for c in codes if c in COUNTRIES) or "🌍"


def is_job(text):
    t = norm(text)
    if len(t) < 25:
        return False
    if re.search(r"\d+ new .{0,30}jobs? added", t):
        return False
    if any(norm(b) in t for b in BLOCK_WORDS):
        return False
    if any(re.search(p, t) for p in SCAM_PATTERNS):
        return False
    return any(norm(w) in t for w in JOB_WORDS)


def fingerprint(text):
    t = re.sub(r"https?://\S+", "", norm(text))
    t = re.sub(r"[^\w]+", " ", t).strip()
    return hashlib.sha1(t[:300].encode()).hexdigest()[:16]


# ---------- Telegram public channel source ----------
MSG_SPLIT = re.compile(r'<div class="tgme_widget_message_wrap')


def parse_channel(page):
    out = []
    for block in MSG_SPLIT.split(page)[1:]:
        m_post = re.search(r'data-post="([^"]+)"', block)
        m_time = re.search(r'<time[^>]*datetime="([^"]+)"', block)
        m_txt = re.search(r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', block, re.S)
        if not (m_post and m_txt):
            continue
        raw = m_txt.group(1)
        urls = [html.unescape(u) for u in re.findall(r'<a [^>]*href="([^"]+)"', raw)]
        raw = re.sub(r"<br\s*/?>", "\n", raw)
        raw = re.sub(r"<[^>]+>", "", raw)
        text = html.unescape(raw).strip()
        try:
            ts = datetime.fromisoformat(m_time.group(1)) if m_time else datetime.now(timezone.utc)
        except Exception:
            ts = datetime.now(timezone.utc)
        out.append({"post": m_post.group(1), "text": text, "urls": urls, "ts": ts})
    return out


def clean_body(text):
    lines = []
    text = re.sub(r"[\u200e\u200f\u202a-\u202e]", "", text)
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln:
            if lines and lines[-1] != "":
                lines.append("")
            continue
        if PROMO_LINE.search(ln):
            continue
        had_url = bool(URL_RE.search(ln))
        ln = URL_RE.sub("", ln)
        ln = re.sub(r"\(\s*\)|\[\s*\]", "", ln).strip()
        if had_url and len(re.sub(r"[\W_]+", "", ln)) < 25:
            continue                                # leftover label of a removed link
        if not re.sub(r"[\W_]+", "", ln):
            continue
        lines.append(ln)
    body = "\n".join(lines).strip()
    body = re.sub(r"^[\W_]+(?=\w)", "", body)       # strip leading emoji/brackets from title
    first, _, rest = body.partition("\n")
    if ")" in first and "(" not in first:
        first = first.replace(")", "", 1).strip()
    body = first + ("\n" + rest if rest else "")
    if len(body) > 700:
        cut = body[:700]
        body = cut[: cut.rfind("\n")] if "\n" in cut[300:] else cut
        body = body.rstrip() + "…"
    return body


def pick_apply_url(text, urls):
    cands = [u for u in urls if u.startswith("http")] + URL_RE.findall(text)
    for u in cands:
        if not BAD_URL.search(u):
            return u.rstrip(".,)")
    return None


def build_post(body, codes, apply_url, source_label, source_url):
    esc = lambda x, quote=False: html.escape(x, quote=quote)
    lines = body.split("\n")
    title = esc(lines[0])
    rest = esc("\n".join(lines[1:]).strip())
    parts = [f"{flags(codes)} <b>{title}</b>"]
    if rest:
        parts.append(rest)
    links = []
    if apply_url:
        links.append(f'🔗 <a href="{esc(apply_url, quote=True)}">رابط التقديم / التفاصيل</a>')
    links.append(f'📢 المصدر: <a href="{esc(source_url, quote=True)}">{esc(source_label)}</a>')
    parts.append("\n".join(links))
    parts.append(hashtags(codes) + " #وظائف #Jobs")
    footer = os.environ.get("FOOTER_TEXT", "").strip()
    if footer:
        parts.append(esc(footer))
    return "\n\n".join(parts)


def collect_telegram(cfg, state, stats):
    items = []
    for ch in cfg.get("telegram_channels", []):
        if not ch.get("enabled", True):
            continue
        name = ch["username"]
        try:
            page = http_get(f"https://t.me/s/{name}")
            msgs = parse_channel(page)
            if not msgs:
                raise RuntimeError("no messages parsed")
            state["fails"][name] = 0
        except Exception as e:
            state["fails"][name] = state["fails"].get(name, 0) + 1
            stats["errors"].append(f"{name}: {e}")
            if state["fails"][name] == 8:
                notify_admin(f"⚠️ مصدر @{name} فشل 8 مرات متتالية ({e}). قد تحتاج تعطيله في sources.json")
            continue
        for m in msgs:
            items.append({
                "key": m["post"], "text": m["text"], "urls": m["urls"], "ts": m["ts"],
                "default": ch.get("country"), "label": "@" + name,
                "url": f"https://t.me/{m['post']}",
            })
        time.sleep(0.4)
    return items


# ---------- Remote job feeds (attribution required by their terms) ----------
def collect_remote(cfg, state, stats):
    items = []
    r = cfg.get("remote", {})
    if r.get("weworkremotely", True):
        try:
            root = ET.fromstring(http_get("https://weworkremotely.com/remote-jobs.rss"))
            for it in root.iter("item"):
                title = (it.findtext("title") or "").strip()
                link = (it.findtext("link") or "").strip()
                guid = (it.findtext("guid") or link)
                try:
                    ts = datetime.strptime(it.findtext("pubDate"), "%a, %d %b %Y %H:%M:%S %z")
                except Exception:
                    ts = datetime.now(timezone.utc)
                items.append({"key": "wwr:" + guid, "remote": True, "title": title, "link": link,
                              "ts": ts, "label": "We Work Remotely", "url": link, "region": it.findtext("region") or ""})
        except Exception as e:
            stats["errors"].append(f"weworkremotely: {e}")
    if r.get("jobicy", True):
        try:
            data = json.loads(http_get("https://jobicy.com/api/v2/remote-jobs?count=30"))
            for j in data.get("jobs", []):
                try:
                    ts = datetime.fromisoformat(j.get("pubDate", "").replace(" ", "T")).replace(tzinfo=timezone.utc)
                except Exception:
                    ts = datetime.now(timezone.utc)
                geo = j.get("jobGeo", "")
                if isinstance(geo, list):
                    geo = ", ".join(geo)
                items.append({"key": "jobicy:" + str(j.get("id")), "remote": True,
                              "title": f"{j.get('jobTitle','')} - {html.unescape(j.get('companyName',''))}",
                              "link": j.get("url"), "ts": ts, "label": "Jobicy", "url": j.get("url"), "region": geo})
        except Exception as e:
            stats["errors"].append(f"jobicy: {e}")
    if r.get("remoteok", True):
        try:
            data = json.loads(http_get("https://remoteok.com/api"))
            for j in data[1:]:
                try:
                    ts = datetime.fromisoformat(j["date"])
                except Exception:
                    ts = datetime.now(timezone.utc)
                items.append({"key": "rok:" + str(j.get("id")), "remote": True,
                              "title": f"{j.get('position','')} - {j.get('company','')}",
                              "link": j.get("url"), "ts": ts, "label": "Remote OK", "url": j.get("url"),
                              "region": j.get("location", "")})
        except Exception as e:
            stats["errors"].append(f"remoteok: {e}")
    return items


REMOTE_OK_REGION = re.compile(r"worldwide|anywhere|global|mena|middle east|egypt|saudi|uae|emirates|kuwait|qatar|jordan|bahrain|libya|africa|emea|^$", re.I)


def build_remote_post(it):
    esc = lambda x, quote=False: html.escape(x, quote=quote)
    region = it.get("region") or "Worldwide"
    return (f"🌍 <b>{esc(it['title'])}</b>\n\n📍 Remote · {esc(region)}\n\n"
            f'🔗 <a href="{esc(it["link"], quote=True)}">Apply / details</a>\n'
            f'📢 Source: <a href="{esc(it["url"], quote=True)}">{esc(it["label"])}</a>\n\n'
            f"#Remote #عن_بعد #وظائف #Jobs")


# ---------- Official company career-board APIs (free, public, meant for embedding) ----------
def parse_ts(v):
    try:
        v = (v or "").replace("Z", "+00:00")
        d = datetime.fromisoformat(v)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return datetime.now(timezone.utc)


def collect_company_boards(cfg, state, stats):
    items = []
    for b in cfg.get("company_boards", []):
        if not b.get("enabled", True):
            continue
        kind, bid, comp = b["type"], b["id"], b.get("name", b["id"])
        try:
            if kind == "greenhouse":
                data = json.loads(http_get(f"https://boards-api.greenhouse.io/v1/boards/{bid}/jobs"))
                for j in data.get("jobs", []):
                    items.append({"key": f"gh:{bid}:{j['id']}", "ats": True, "title": j["title"], "company": comp,
                                  "location": (j.get("location") or {}).get("name", ""), "link": j["absolute_url"],
                                  "ts": parse_ts(j.get("first_published") or j.get("updated_at")),
                                  "label": f"{comp} Careers", "url": j["absolute_url"], "default": b.get("country")})
            elif kind == "workable":
                data = json.loads(http_get(f"https://apply.workable.com/api/v1/widget/accounts/{bid}"))
                for j in data.get("jobs", []):
                    loc = ", ".join(x for x in [j.get("city"), j.get("country")] if x)
                    items.append({"key": f"wk:{bid}:{j['shortcode']}", "ats": True, "title": j["title"], "company": comp,
                                  "location": loc, "link": j.get("url") or j.get("shortlink"),
                                  "ts": parse_ts(j.get("published_on") or j.get("created_at")),
                                  "label": f"{comp} Careers", "url": j.get("url") or j.get("shortlink"),
                                  "default": b.get("country")})
            elif kind == "ashby":
                data = json.loads(http_get(f"https://api.ashbyhq.com/posting-api/job-board/{bid}"))
                for j in data.get("jobs", []):
                    if not j.get("isListed", True):
                        continue
                    addr = ((j.get("address") or {}).get("postalAddress") or {}).get("addressCountry", "")
                    loc = ", ".join(x for x in [j.get("location"), addr] if x)
                    items.append({"key": f"ab:{bid}:{j['id']}", "ats": True, "title": j["title"], "company": comp,
                                  "location": loc, "link": j["jobUrl"], "ts": parse_ts(j.get("publishedAt")),
                                  "label": f"{comp} Careers", "url": j["jobUrl"], "default": b.get("country")})
        except Exception as e:
            stats["errors"].append(f"board {kind}/{bid}: {e}")
        time.sleep(0.3)
    return items


def build_ats_post(it, codes):
    esc = lambda x, quote=False: html.escape(x, quote=quote)
    parts = [f"{flags(codes)} <b>{esc(it['title'])}</b>",
             f"🏢 {esc(it['company'])}\n📍 {esc(it['location'] or '-')}",
             f'🔗 <a href="{esc(it["link"], quote=True)}">رابط التقديم الرسمي</a>\n'
             f'📢 المصدر: <a href="{esc(it["url"], quote=True)}">{esc(it["label"])}</a>',
             hashtags(codes) + " #وظائف #Jobs"]
    footer = os.environ.get("FOOTER_TEXT", "").strip()
    if footer:
        parts.append(esc(footer))
    return "\n\n".join(parts)


# ---------- Optional: JSearch (RapidAPI). Free plan = ~200 requests/month, so we ration it. ----------
JSEARCH_QUERIES = [("sa", "Saudi Arabia", "SA"), ("ae", "United Arab Emirates", "AE"), ("eg", "Egypt", "EG"),
                   ("kw", "Kuwait", "KW"), ("qa", "Qatar", "QA"), ("bh", "Bahrain", "BH"),
                   ("jo", "Jordan", "JO"), ("ly", "Libya", "LY")]


def collect_jsearch(cfg, state, stats):
    key = os.environ.get("JSEARCH_API_KEY", "")
    conf = cfg.get("jsearch", {})
    if not key or not conf.get("enabled", False):
        return []
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    js = state.setdefault("jsearch", {"month": month, "used": 0, "last": "", "idx": 0})
    if js["month"] != month:
        js.update({"month": month, "used": 0})
    if js["used"] >= conf.get("monthly_budget", 180):
        return []
    last = parse_ts(js["last"]) if js["last"] else datetime(2000, 1, 1, tzinfo=timezone.utc)
    if datetime.now(timezone.utc) - last < timedelta(hours=conf.get("min_hours_between_calls", 4)):
        return []
    code, country, cc = JSEARCH_QUERIES[js["idx"] % len(JSEARCH_QUERIES)]
    js["idx"] += 1
    js["last"] = datetime.now(timezone.utc).isoformat()
    js["used"] += 1
    items = []
    try:
        q = urllib.parse.urlencode({"query": f"jobs in {country}", "country": code, "date_posted": "today",
                                    "page": "1", "num_pages": "1"})
        req = urllib.request.Request("https://jsearch.p.rapidapi.com/search?" + q, headers={
            "X-RapidAPI-Key": key, "X-RapidAPI-Host": "jsearch.p.rapidapi.com", "User-Agent": UA})
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read().decode())
        for j in data.get("data", [])[: conf.get("max_per_call", 8)]:
            loc = ", ".join(x for x in [j.get("job_city"), j.get("job_country")] if x)
            link = j.get("job_apply_link") or ""
            if not link:
                continue
            items.append({"key": "js:" + str(j.get("job_id")), "ats": True, "title": j.get("job_title", ""),
                          "company": j.get("employer_name", ""), "location": loc or country, "link": link,
                          "ts": parse_ts(j.get("job_posted_at_datetime_utc")),
                          "label": "JSearch" + (f" / {j['job_publisher']}" if j.get("job_publisher") else ""),
                          "url": link, "default": cc})
    except Exception as e:
        stats["errors"].append(f"jsearch: {e}")
    return items


# ---------- state ----------
def load_state():
    try:
        with open(STATE_FILE, encoding="utf8") as f:
            s = json.load(f)
        s.setdefault("fails", {})
        s["initialized"] = True
        return s
    except Exception:
        return {"ids": [], "hashes": [], "fails": {}, "initialized": False}


def save_state(s):
    s["ids"] = s["ids"][-12000:]
    s["hashes"] = s["hashes"][-6000:]
    s.pop("initialized", None)
    with open(STATE_FILE, "w", encoding="utf8") as f:
        json.dump(s, f, ensure_ascii=False)


def make_message(it):
    """Return (message, fingerprint) for an item, or None if it should not be posted."""
    if it.get("remote"):
        return build_remote_post(it), fingerprint(it["title"])
    if it.get("ats"):
        codes = detect_countries(it["location"], None) or detect_countries(it["title"] + " " + it["location"], it.get("default"))
        if not codes or any(re.search(p, norm(it["title"])) for p in SCAM_PATTERNS):
            return None
        return build_ats_post(it, codes), fingerprint(it["title"] + it["company"] + it["location"])
    if not is_job(it["text"]):
        return None
    codes = detect_countries(it["text"], it.get("default"))
    if not codes:
        return None
    body = clean_body(it["text"])
    if len(body) < 20:
        return None
    msg = build_post(body, codes, pick_apply_url(it["text"], it["urls"]), it["label"], it["url"])
    return msg, fingerprint(it["text"])


def send_post(msg):
    if DRY_RUN:
        log("-----\n" + msg)
        return True
    res = tg_api("sendMessage", {"chat_id": CHAT_ID, "text": msg, "parse_mode": "HTML",
                                 "disable_web_page_preview": "true"})
    time.sleep(3.2)
    return bool(res and res.get("ok"))


def run_backfill(items, state, cfg):
    """One-time: post the latest N valid jobs per source, even if already marked seen."""
    n = int(cfg.get("backfill_per_source", 0))
    total_cap = int(cfg.get("backfill_max_total", 40))
    age = timedelta(hours=cfg.get("backfill_max_age_hours", 72))
    now = datetime.now(timezone.utc)
    seen_hashes = set(state["hashes"])
    picked, per = [], {}
    for it in sorted(items, key=lambda i: i["ts"], reverse=True):
        if it.get("remote") or now - it["ts"] > age:
            continue
        lab = it["label"]
        if per.get(lab, 0) >= n:
            continue
        r = make_message(it)
        if not r or r[1] in seen_hashes:
            continue
        seen_hashes.add(r[1])
        per[lab] = per.get(lab, 0) + 1
        picked.append((it, r[0], r[1]))
        if len(picked) >= total_cap:
            break
    picked.sort(key=lambda x: x[0]["ts"])
    log(f"backfill: posting {len(picked)} jobs from {len(per)} sources")
    for it, msg, fp in picked:
        if not send_post(msg):
            notify_admin("⚠️ التعبئة الأولية وقفت بسبب خطأ إرسال. هتكمل في التشغيل الجاي.")
            return False
        state["ids"].append(it["key"]); state["hashes"].append(fp)
    state["backfilled"] = True
    notify_admin(f"✅ التعبئة الأولية خلصت: {len(picked)} وظيفة اتنشرت. اتقفلت تلقائيا ومش هتتكرر.")
    return True


def main():
    with open(CONFIG_FILE, encoding="utf8") as f:
        cfg = json.load(f)
    if not DRY_RUN and not (BOT_TOKEN and CHAT_ID):
        log("Missing TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID")
        sys.exit(1)
    state = load_state()
    first_run = not state["initialized"]
    stats = {"errors": []}
    max_age = timedelta(hours=cfg.get("max_age_hours", 24))
    max_posts = cfg.get("max_posts_per_run", 12)
    remote_max = cfg.get("remote_max_per_run", 2)
    now = datetime.now(timezone.utc)

    items = (collect_telegram(cfg, state, stats) + collect_remote(cfg, state, stats)
             + collect_company_boards(cfg, state, stats) + collect_jsearch(cfg, state, stats))
    seen_ids, seen_hashes = set(state["ids"]), set(state["hashes"])
    items.sort(key=lambda i: i["ts"])
    log(f"fetched {len(items)} items, errors: {stats['errors'][:5]}")

    backfill_due = int(cfg.get("backfill_per_source", 0)) > 0 and not state.get("backfilled")
    if first_run:
        for it in items:
            state["ids"].append(it["key"])
        if not backfill_due:
            if not DRY_RUN:
                save_state(state)
            notify_admin(f"✅ البوت اشتغل لأول مرة. تم تسجيل {len(items)} منشور قديم بدون نشر. من الدورة الجاية هينشر الجديد فقط.")
            log("first run: baseline saved, nothing posted")
            return
        seen_ids = set(state["ids"])
    if backfill_due:
        run_backfill(items, state, cfg)
        if not DRY_RUN:
            save_state(state)
        return                                      # normal posting resumes next run

    posted = remote_posted = 0
    for it in items:
        if it["key"] in seen_ids:
            continue
        if posted >= max_posts:
            break                                   # stays unseen, goes out next run
        if now - it["ts"] > max_age:
            state["ids"].append(it["key"]); continue

        if it.get("remote"):
            if remote_posted >= remote_max:
                continue
            if not REMOTE_OK_REGION.search(it.get("region") or ""):
                state["ids"].append(it["key"]); continue   # e.g. "USA only"
        r = make_message(it)
        if not r:
            state["ids"].append(it["key"]); continue
        msg, fp = r
        if fp in seen_hashes:
            state["ids"].append(it["key"]); continue

        if DRY_RUN:
            log("-----\n" + msg)
            ok = True
        else:
            res = tg_api("sendMessage", {"chat_id": CHAT_ID, "text": msg, "parse_mode": "HTML",
                                         "disable_web_page_preview": "true"})
            ok = bool(res and res.get("ok"))
            time.sleep(3.2)
        if ok:
            state["ids"].append(it["key"]); state["hashes"].append(fp); seen_hashes.add(fp)
            posted += 1
            if it.get("remote"):
                remote_posted += 1
        else:
            stats["errors"].append(f"send failed {it['key']}")
            break

    if not DRY_RUN:
        save_state(state)
    log(f"posted {posted}")
    if any("send failed" in e for e in stats["errors"]):
        notify_admin("⚠️ فشل إرسال منشور للقناة. اتأكد إن البوت أدمن وصلاحية النشر شغالة.")


if __name__ == "__main__":
    main()
