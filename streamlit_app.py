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
st.caption("Paste usernames, pick a platform, get profiles with emails and phones, download CSV.")

if "rows" not in st.session_state:
    st.session_state.rows = []

c1, c2 = st.columns([1, 2])
with c1:
    platform = st.selectbox("Platform", list(PLATFORMS))
    enrich = st.checkbox("Find emails (bio, website, company domain)", value=True)
    delay = st.slider("Delay between profiles (seconds)", 0.0, 6.0, 1.5, 0.5)
with c2:
    names = st.text_area("Usernames (one per line, or a CSV/TXT upload)", height=170,
                         placeholder="natgeo\n@mkbhd\nnasa")
    up = st.file_uploader("Upload list", type=["csv", "txt"])

if up is not None:
    txt = up.read().decode("utf-8", "ignore")
    names += "\n" + "\n".join(line.split(",")[0] for line in txt.splitlines())

users = []
for n in names.splitlines():
    n = n.strip().strip("@").strip()
    if n and n.lower() not in ("username", "usernames") and n not in users:
        users.append(n)

if st.button(f"Scrape {len(users)} profile(s)", type="primary", disabled=not users):
    func = PLATFORMS[platform]
    enricher = LeadEnricher(hunter_api_key=os.environ.get("HUNTER_API_KEY") or None) if enrich else None
    prog = st.progress(0.0)
    log = st.empty()
    new = []
    for i, u in enumerate(users):
        log.write(f"Working on **{u}** ({i+1}/{len(users)})…")
        try:
            p = func(u if platform != "YouTube" or u.startswith("@") or u.startswith("UC") else "@" + u)
        except Exception as e:
            p = None
            st.warning(f"{u}: {e}")
        if p:
            if enricher:
                try:
                    p = enricher.enrich_lead(p)
                except Exception as e:
                    st.warning(f"{u} enrichment: {e}")
            p.setdefault("platform", platform.split(" ")[0].lower())
            new.append(p)
        else:
            st.info(f"No data for {u} (not found or the platform blocked the request).")
        prog.progress((i + 1) / len(users))
        if i < len(users) - 1 and delay:
            time.sleep(delay + random.uniform(0, 0.8))
    log.write(f"Done: {len(new)} of {len(users)} profiles.")
    st.session_state.rows.extend(new)

rows = st.session_state.rows
if rows:
    st.subheader(f"Leads ({len(rows)})")
    preferred = ["platform", "username", "full_name", "email", "email_score", "email_verified",
                 "email_source", "phone", "website", "follower_count", "lead_score", "bio", "profile_url"]
    keys = preferred + sorted({k for r in rows for k in r} - set(preferred))
    flat = [{k: (", ".join(map(str, v)) if isinstance(v, (list, tuple)) else
                 (str(v) if isinstance(v, dict) else v)) for k, v in r.items()} for r in rows]
    st.dataframe([{k: r.get(k, "") for k in preferred} for r in flat], use_container_width=True)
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
