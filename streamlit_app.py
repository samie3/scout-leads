import os, io, csv, time, random, sys, zipfile, urllib.request, pathlib
import streamlit as st

# Fetch the open-source Scout scrapers (github.com/kiryano/Scout, MIT) on first run
_SRC = pathlib.Path("/tmp/scout_src")
if not (_SRC / "Scout-main" / "app").exists():
    _SRC.mkdir(parents=True, exist_ok=True)
    _z = _SRC / "scout.zip"
    urllib.request.urlretrieve("https://github.com/kiryano/Scout/archive/refs/heads/main.zip", _z)
    zipfile.ZipFile(_z).extractall(_SRC)
sys.path.insert(0, str(_SRC / "Scout-main"))

# Cap SMTP checks at 4s (free hosts block port 25, so long waits only slow things down)
import smtplib as _smtplib
_OrigSMTP = _smtplib.SMTP
class _FastSMTP(_OrigSMTP):
    def __init__(self, *a, **k):
        k["timeout"] = min(k.get("timeout", 4) or 4, 4)
        super().__init__(*a, **k)
_smtplib.SMTP = _FastSMTP

# Pass Streamlit secrets into env vars the scrapers read
try:
    for k in ("LINKEDIN_COOKIE", "HUNTER_API_KEY", "GITHUB_TOKEN", "SCOUT_PROXY", "SCOUT_FREE_PROXY"):
        if k in st.secrets and st.secrets[k]:
            os.environ[k] = str(st.secrets[k])
except Exception:
    pass

from app.scrapers import (scrape_instagram, scrape_tiktok, scrape_linkedin, scrape_github,
                          scrape_youtube, scrape_twitch, scrape_linkbio, scrape_pinterest)
from app.scrapers.enrichment import LeadEnricher

PLATFORMS = {
    "Instagram": scrape_instagram,
    "TikTok": scrape_tiktok,
    "YouTube": scrape_youtube,
    "LinkedIn (needs cookie in settings)": scrape_linkedin,
    "GitHub": scrape_github,
    "Twitch": scrape_twitch,
    "Pinterest": scrape_pinterest,
    "Linktree / Stan / Bio.link": scrape_linkbio,
}

st.set_page_config(page_title="Scout Leads", page_icon="🔎", layout="wide")

_pw = ""
try:
    _pw = str(st.secrets.get("APP_PASSWORD", ""))
except Exception:
    pass
if _pw and not st.session_state.get("authed"):
    st.title("🔎 Scout Leads")
    entered = st.text_input("Password", type="password")
    if entered:
        if entered == _pw:
            st.session_state.authed = True
            st.rerun()
        else:
            st.error("Wrong password")
    st.stop()
st.title("🔎 Scout Leads")
st.caption("Search by keywords or paste usernames, get profiles with emails and phones, download CSV.")


import re as _re
SITE = {
    "Instagram": ("instagram.com", r"instagram\.com/([A-Za-z0-9_.]{2,30})/?"),
    "TikTok": ("tiktok.com", r"tiktok\.com/@([A-Za-z0-9_.]{2,30})"),
    "YouTube": ("youtube.com", r"youtube\.com/(@[A-Za-z0-9_.-]{2,40})"),
    "LinkedIn (needs cookie in settings)": ("linkedin.com/in", r"linkedin\.com/in/([A-Za-z0-9_-]{2,100})"),
    "GitHub": ("github.com", r"github\.com/([A-Za-z0-9-]{2,39})/?$"),
    "Twitch": ("twitch.tv", r"twitch\.tv/([A-Za-z0-9_]{2,30})/?$"),
    "Pinterest": ("pinterest.com", r"pinterest\.[a-z.]+/([A-Za-z0-9_]{2,30})/?$"),
    "Linktree / Stan / Bio.link": ("linktr.ee", r"linktr\.ee/([A-Za-z0-9_.]{2,30})"),
}
_SKIP = {"p", "reel", "reels", "explore", "stories", "tv", "accounts", "about", "legal", "tag", "music",
         "discover", "video", "channel", "c", "user", "watch", "shorts", "topics", "features", "pin", "search", "directory"}
_EMAIL = _re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

def keyword_search(platform, keywords, location, max_results, need_email):
    from ddgs import DDGS
    domain, pat = SITE[platform]
    base = f"site:{domain} {keywords} {location}".strip()
    queries = [base + ' "@gmail.com"', base + ' email', base + ' contact'] if need_email else [base, base + ' email', base + ' contact']
    found = {}
    for q in queries:
        if len(found) >= max_results:
            break
        try:
            res = DDGS().text(q, max_results=min(100, max_results * 2))
        except Exception:
            res = []
        for r in res:
            m = _re.search(pat, r.get("href", ""))
            if not m:
                continue
            u = m.group(1)
            if u.lower().strip("@") in _SKIP:
                continue
            emails = [e for e in _EMAIL.findall((r.get("body") or "") + " " + (r.get("title") or "")) if not e.lower().endswith((".png", ".jpg"))]
            if u not in found:
                found[u] = {"username": u, "search_title": r.get("title", ""), "search_snippet": r.get("body", ""),
                            "snippet_email": emails[0] if emails else "", "profile_url": r.get("href", "")}
            elif emails and not found[u]["snippet_email"]:
                found[u]["snippet_email"] = emails[0]
            if len(found) >= max_results:
                break
        time.sleep(1)
    return list(found.values())

if "rows" not in st.session_state:
    st.session_state.rows = []

mode = st.radio("Find leads by", ["Keywords (search)", "Usernames"], horizontal=True)

c1, c2 = st.columns([1, 2])
with c1:
    platform = st.selectbox("Platform", list(PLATFORMS))
    enrich = st.checkbox("Open each profile and find emails (bio, website, company domain)", value=True)
    delay = st.slider("Delay between profiles (seconds)", 0.0, 6.0, 1.5, 0.5)

users, kw_hits = [], {}
keywords = ""
with c2:
    if mode.startswith("Keywords"):
        keywords = st.text_input("Keywords", placeholder="real estate agent")
        location = st.text_input("Location (optional)", placeholder="Dubai")
        max_results = st.slider("How many profiles", 10, 200, 50, 10)
        need_email = st.checkbox("Only profiles that mention an email", value=True)
    else:
        names = st.text_area("Usernames (one per line, or a CSV/TXT upload)", height=170,
                             placeholder="natgeo\n@mkbhd\nnasa")
        up = st.file_uploader("Upload list", type=["csv", "txt"])
        if up is not None:
            txt = up.read().decode("utf-8", "ignore")
            names += "\n" + "\n".join(line.split(",")[0] for line in txt.splitlines())
        for n in names.splitlines():
            n = n.strip().strip("@").strip()
            if n and n.lower() not in ("username", "usernames") and n not in users:
                users.append(n)

go_label = "Search & scrape" if mode.startswith("Keywords") else f"Scrape {len(users)} profile(s)"
go_disabled = (not keywords.strip()) if mode.startswith("Keywords") else (not users)

if st.button(go_label, type="primary", disabled=go_disabled):
    if mode.startswith("Keywords"):
        with st.spinner("Searching the web for matching profiles…"):
            hits = keyword_search(platform, keywords.strip(), location.strip(), max_results, need_email)
        st.write(f"Found **{len(hits)}** profiles for your keywords.")
        kw_hits = {h["username"]: h for h in hits}
        users = list(kw_hits)
    func = PLATFORMS[platform]
    enricher = LeadEnricher(hunter_api_key=os.environ.get("HUNTER_API_KEY") or None) if enrich else None
    prog = st.progress(0.0)
    log = st.empty()
    new = []
    for i, u in enumerate(users):
        base = dict(kw_hits.get(u, {}))
        p = None
        if enrich or not base:
            log.write(f"Working on **{u}** ({i+1}/{len(users)})…")
            try:
                p = func(u if platform != "YouTube" or u.startswith("@") or u.startswith("UC") else "@" + u)
            except Exception:
                p = None
            if p and enricher:
                try:
                    p = enricher.enrich_lead(p)
                except Exception:
                    pass
        if p:
            for k, v in base.items():
                if not p.get(k):
                    p[k] = v
        elif base:
            p = base
        if p:
            if not p.get("full_name") and p.get("search_title"):
                p["full_name"] = p["search_title"].split("•")[0].split("(")[0].split("|")[0].strip()[:60]
            if not p.get("email") and p.get("snippet_email"):
                p["email"] = p["snippet_email"]
                p.setdefault("email_source", "search snippet")
            p.setdefault("platform", platform.split(" ")[0].lower())
            new.append(p)
        prog.progress((i + 1) / max(len(users), 1))
        if enrich and i < len(users) - 1 and delay:
            time.sleep(delay + random.uniform(0, 0.8))
    log.write(f"Done: {len(new)} leads, {sum(1 for r in new if r.get('email'))} with email.")
    st.session_state.rows.extend(new)

rows = st.session_state.rows
if rows:
    st.subheader(f"Leads ({len(rows)})")
    preferred = ["platform", "username", "full_name", "email", "email_score", "email_verified",
                 "email_source", "phone", "website", "follower_count", "lead_score", "bio", "profile_url"]
    keys = preferred + sorted({k for r in rows for k in r} - set(preferred))
    flat = [{k: (", ".join(map(str, v)) if isinstance(v, (list, tuple)) else
                 (str(v) if isinstance(v, dict) else v)) for k, v in r.items()} for r in rows]
    st.dataframe([{k: r.get(k, "") for k in preferred} for r in flat], width="stretch")
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=keys, extrasaction="ignore")
    w.writeheader()
    for r in flat:
        w.writerow({k: r.get(k, "") for k in keys})
    b1, b2 = st.columns(2)
    b1.download_button("⬇️ Download CSV", buf.getvalue().encode("utf-8-sig"),
                       file_name=f"scout_leads_{time.strftime('%Y%m%d_%H%M')}.csv", mime="text/csv")
    if b2.button("Clear results"):
        st.session_state.rows = []
        st.rerun()

with st.expander("Notes"):
    st.markdown(
        "- Snapchat and X/Twitter aren't supported by Scout.\n"
        "- Instagram and TikTok sometimes block cloud servers; retry later or add a proxy.\n"
        "- SMTP verification needs outbound port 25, which free cloud hosts block, so emails show as found but not SMTP-verified.\n"
        "- LinkedIn needs your `li_at` cookie saved as a secret named LINKEDIN_COOKIE."
    )
