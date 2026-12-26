"""
Universal Open-Web Job Search Engine Scraper:
- Layer 1: Google Jobs (udm=8) aggregator (indexes LinkedIn, Naukri, Shine, Indeed, Glassdoor, company career pages)
- Layer 2: Real-time Open Job Feeds (Remotive, Jobicy, Arbeitnow) for fresh remote/global roles
- Layer 3: Strict ATS & Career-Page Discovery (schema.org/JobPosting JSON-LD + individual /job/ pages)
- 2-Layer HR Email & Phone crawler + Skill Match % scorer
"""

from __future__ import annotations

import base64
import json
import re
import shutil
import tempfile
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import requests
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")
PHONE_RE = re.compile(r"(?:\+?\d{1,3}[\s\-]?)?(?:\(?\d{2,5}\)?[\s\-]?)?\d{5}[\s\-]?\d{5}")
SKIP_EMAIL_DOMAINS = (
    "example.com", "test.com", "sentry.io", "wixpress.com", "schema.org", "w3.org",
    "googleapis.com", "gstatic.com", "cloudflare.com", "google.com",
    "duckduckgo.com", "bing.com", "microsoft.com", "apple.com",
)
SKIP_EMAIL_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js")

SKIP_JOB_DOMAINS = (
    "w3schools.com", "programiz.com", "online-python.com", "geeksforgeeks.org",
    "python.org", "wikipedia.org", "stackoverflow.com", "youtube.com", "github.com",
    "tutorialspoint.com", "freecodecamp.org", "mongodb.com", "oracle.com",
    "trainings.internshala.com", "coursera.org", "udemy.com", "medium.com",
    "riseflake.com", "ambitionbox.com", "quantmemo.com", "dreamworkhq.com",
)
SKIP_URL_PARTS = ("/blog/", "/tutorial", "/news/", "/docs/", "/resources/", "/guide", "/roadmap", "/jobs/browse/", "srch_")
ATS_JOB_URL_HINTS = (
    "/job/", "/jobs/", "/opening", "/position", "/careers/",
    "greenhouse.io", "lever.co", "workable.com", "ashbyhq.com",
    "myworkdayjobs.com", "smartrecruiters.com", "zohorecruit.com", "keka.com", "bamboohr.com",
)

JOB_BOARD_DOMAINS = (
    "linkedin.com", "naukri.com", "glassdoor.", "indeed.com", "shine.com",
    "apna.co", "foundit.in", "internshala.com", "timesjobs.com", "monsterindia.com",
    "instahyre.com", "cutshort.io", "wellfound.com", "iitjobs.com", "ziprecruiter.com",
)
SKIP_EMAIL_PREFIXES = ("noreply@", "no-reply@", "donotreply@", "privacy@", "legal@", "abuse@", "support@")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-IN,en;q=0.9",
}


def _wait_if_paused(pause_ev: threading.Event, stop_ev: threading.Event) -> bool:
    while pause_ev.is_set():
        if stop_ev.is_set():
            return False
        time.sleep(0.25)
    return not stop_ev.is_set()


def extract_emails_from_text(text: str) -> List[str]:
    found: List[str] = []
    seen: Set[str] = set()
    for em in EMAIL_RE.findall(text or ""):
        low = em.lower()
        if any(low.endswith(ext) for ext in SKIP_EMAIL_EXTS):
            continue
        if any(low.startswith(pref) for pref in SKIP_EMAIL_PREFIXES):
            continue
        if any(bad in low for bad in SKIP_EMAIL_DOMAINS):
            continue
        tld = low.rsplit(".", 1)[-1]
        if len(tld) < 2 or len(tld) > 10:
            continue
        if low not in seen:
            seen.add(low)
            found.append(em)
            if len(found) >= 2:
                break
    return found


def extract_phones_from_text(text: str) -> List[str]:
    """Extract only realistic phone numbers (+91 / +country / 10-digit starting 6-9)."""
    found: List[str] = []
    seen: Set[str] = set()
    for raw in PHONE_RE.findall(text or ""):
        s = raw.strip()
        digits = re.sub(r"\D", "", s)
        if len(digits) == 10 and digits[0] in "6789":
            pass
        elif len(digits) == 12 and digits.startswith("91") and digits[2] in "6789":
            pass
        elif s.startswith("+") and 10 <= len(digits) <= 13:
            pass
        else:
            continue
        if digits not in seen:
            seen.add(digits)
            found.append(s)
            if len(found) >= 2:
                break
    return found


def crawl_company_contacts(website_url: str, timeout: int = 5) -> Tuple[str, str]:
    """Visit company URL + /careers + /contact (skipping job-board portals) for HR contacts."""
    if not website_url or not website_url.startswith("http"):
        return "", ""
    parsed = urllib.parse.urlparse(website_url)
    host = parsed.netloc.lower()
    if any(jb in host for jb in JOB_BOARD_DOMAINS):
        return "", ""
    root = f"{parsed.scheme}://{parsed.netloc}"
    emails: List[str] = []
    phones: List[str] = []
    for candidate in (website_url, f"{root}/careers", f"{root}/contact", f"{root}/contact-us"):
        try:
            r = requests.get(candidate, headers=HEADERS, timeout=timeout, allow_redirects=True)
            if not r.ok or "text/html" not in r.headers.get("content-type", "").lower():
                continue
            soup = BeautifulSoup(r.text, "html.parser")
            for a in soup.select('a[href^="mailto:"]'):
                addr = a.get("href", "").replace("mailto:", "").split("?")[0].strip()
                for clean_em in extract_emails_from_text(addr):
                    if clean_em.lower() not in [e.lower() for e in emails]:
                        emails.append(clean_em)
            for a in soup.select('a[href^="tel:"]'):
                num = a.get("href", "").replace("tel:", "").strip()
                for clean_ph in extract_phones_from_text(num):
                    if clean_ph not in phones:
                        phones.append(clean_ph)
            txt = soup.get_text(" ", strip=True)
            for e in extract_emails_from_text(txt):
                if e.lower() not in [x.lower() for x in emails]:
                    emails.append(e)
            for p in extract_phones_from_text(txt):
                if p not in phones:
                    phones.append(p)
            if emails:
                break
        except Exception:
            continue
    return ", ".join(emails[:2]), ", ".join(phones[:2])


_COMPANY_CONTACT_CACHE: Dict[str, Tuple[str, str, str]] = {}


def lookup_company_contacts(company: str, city: str, lookup_page=None) -> Tuple[str, str, str]:
    """Find a company's official website via Bing and crawl it for HR emails & phones (cached)."""
    comp = re.sub(r"\s+", " ", (company or "")).strip()
    if not comp or len(comp) < 2:
        return "", "", ""
    key = comp.lower()
    if key in _COMPANY_CONTACT_CACHE:
        return _COMPANY_CONTACT_CACHE[key]

    email_out, phone_out, web_out = "", "", ""
    if lookup_page is not None:
        try:
            q = f"{comp} {city} official website"
            lookup_page.goto(f"https://www.bing.com/search?q={urllib.parse.quote_plus(q)}", wait_until="domcontentloaded", timeout=10000)
            lookup_page.wait_for_selector("li.b_algo h2 a", timeout=4000)
            raw_links = lookup_page.eval_on_selector_all("li.b_algo h2 a", "els => els.slice(0, 4).map(e => e.href || '')")
            for raw in raw_links:
                u = _decode_bing_url(raw)
                host = urllib.parse.urlparse(u).netloc.lower()
                if not u.startswith("http") or "bing.com" in host:
                    continue
                if any(jb in host for jb in JOB_BOARD_DOMAINS) or any(b in host for b in SKIP_JOB_DOMAINS):
                    continue
                web_out = f"https://{host}"
                email_out, phone_out = crawl_company_contacts(web_out, timeout=4)
                if email_out or phone_out:
                    break
        except Exception:
            pass

    _COMPANY_CONTACT_CACHE[key] = (email_out, phone_out, web_out)
    return email_out, phone_out, web_out


def compute_match_pct(skills_csv: str, text: str) -> str:
    skills = [s.strip().lower() for s in re.split(r"[,;\n]+", skills_csv or "") if s.strip()]
    if not skills:
        return ""
    hay = (text or "").lower()
    hits = sum(1 for s in skills if s in hay)
    pct = round((hits / len(skills)) * 100)
    return f"{pct}%"


def _freshness_days(freshness: str) -> int:
    return {"24h": 1, "3d": 3, "7d": 7, "30d": 30}.get(freshness, 7)


def _posted_within_freshness(posted_text: str, max_days: int) -> bool:
    low = (posted_text or "").strip().lower()
    if not low:
        return True
    iso_m = re.match(r"(\d{4}-\d{2}-\d{2})", low)
    if iso_m:
        try:
            dt = datetime.strptime(iso_m.group(1), "%Y-%m-%d").replace(tzinfo=timezone.utc)
            delta = (datetime.now(timezone.utc) - dt).days
            return delta <= max_days
        except Exception:
            pass
    if any(w in low for w in ("just now", "today", "yesterday", "few hours", "hour", "minute", "active")):
        return True
    m = re.search(r"(\d+)\s*\+?\s*day", low)
    if m:
        return int(m.group(1)) <= max_days
    m_wk = re.search(r"(\d+)\s*week", low)
    if m_wk:
        return int(m_wk.group(1)) * 7 <= max_days
    if "month" in low:
        return max_days >= 30
    return True


def _extract_jsonld_jobpostings(soup: BeautifulSoup) -> List[Dict[str, Any]]:
    found: List[Dict[str, Any]] = []

    def _walk(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                _walk(item)
        elif isinstance(node, dict):
            t = node.get("@type")
            types = [t] if isinstance(t, str) else (t if isinstance(t, list) else [])
            if any(str(x).lower() == "jobposting" for x in types):
                found.append(node)
            if "@graph" in node:
                _walk(node["@graph"])

    for sc in soup.select('script[type="application/ld+json"]'):
        raw = sc.string or sc.get_text() or ""
        if not raw.strip():
            continue
        try:
            _walk(json.loads(raw))
        except Exception:
            continue
    return found


def _parse_jobposting_node(node: Dict[str, Any], page_url: str, fallback_city: str) -> Dict[str, str]:
    title = str(node.get("title") or "").strip()
    org = node.get("hiringOrganization") or {}
    if isinstance(org, list):
        org = org[0] if org else {}
    company = str(org.get("name") or "").strip() if isinstance(org, dict) else str(org or "").strip()
    website = str(org.get("sameAs") or org.get("url") or "").strip() if isinstance(org, dict) else ""

    loc = fallback_city
    jloc = node.get("jobLocation")
    if isinstance(jloc, list) and jloc:
        jloc = jloc[0]
    if isinstance(jloc, dict):
        addr = jloc.get("address") or {}
        if isinstance(addr, dict):
            parts = [addr.get("addressLocality"), addr.get("addressRegion"), addr.get("addressCountry")]
            joined = ", ".join(str(p).strip() for p in parts if p)
            if joined:
                loc = joined

    posted = str(node.get("datePosted") or "").strip()[:10]
    emp_type = str(node.get("employmentType") or "").strip()
    if str(node.get("jobLocationType") or "").upper() == "TELECOMMUTE":
        emp_type = "Remote"

    salary = ""
    bs = node.get("baseSalary")
    if isinstance(bs, dict):
        val = bs.get("value")
        cur = bs.get("currency") or ""
        if isinstance(val, dict):
            mn = val.get("minValue") or val.get("value") or ""
            mx = val.get("maxValue") or ""
            salary = f"{cur} {mn}" + (f"-{mx}" if mx else "")
        elif val:
            salary = f"{cur} {val}".strip()

    desc_html = str(node.get("description") or "")
    desc_txt = BeautifulSoup(desc_html, "html.parser").get_text(" ", strip=True) if desc_html else ""
    apply_url = str(node.get("url") or page_url).strip()

    return {
        "title": title,
        "company": company,
        "location": loc,
        "posted": posted or "Recent",
        "work_mode": emp_type or "Full-time",
        "salary": salary.strip(),
        "desc_txt": desc_txt,
        "apply_url": apply_url,
        "website": website,
    }


def _launch_chrome_context(p, profile_dir: str, headless: bool):
    launch_args = ["--disable-blink-features=AutomationControlled"]
    try:
        return p.chromium.launch_persistent_context(
            user_data_dir=profile_dir,
            channel="chrome",
            headless=headless,
            ignore_default_args=["--enable-automation"],
            args=launch_args,
        )
    except Exception:
        return p.chromium.launch_persistent_context(
            user_data_dir=profile_dir,
            headless=headless,
            ignore_default_args=["--enable-automation"],
            args=launch_args,
        )


def _scrape_google_jobs_udm8(
    page,
    lookup_page,
    role: str,
    city: str,
    freshness: str,
    work_mode: str,
    skills: str,
    cap: int,
    delay: float,
    fetch_contacts: bool,
    seen_keys: Set[Tuple[str, str, str]],
    pause_ev: threading.Event,
    stop_ev: threading.Event,
    log: Callable[[str], None],
    emit: Callable[[Dict[str, str]], None],
) -> int:
    q = f"{role} jobs in {city}"
    if work_mode == "remote" or city.strip().lower() in ("remote", "wfh", "work from home"):
        q = f"remote {role} jobs"
    elif work_mode == "internship":
        q = f"{role} internship in {city}"

    fresh_suffix = {
        "24h": "since yesterday",
        "3d": "in the last 3 days",
        "7d": "in the last week",
        "30d": "in the last month",
    }.get(freshness, "")
    url = f"https://www.google.com/search?q={urllib.parse.quote_plus(f'{q} {fresh_suffix}'.strip())}&udm=8"
    log(f"[Google Jobs] Searching ({freshness}): {q}")
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=25000)
        page.wait_for_selector("div.L5NwLd, div.EimVGf", timeout=10000)
        time.sleep(delay)
    except Exception as exc:
        log(f"[Google Jobs] Could not load cards for {city}: {exc}")
        return 0

    cards = page.locator("div.L5NwLd")
    if cards.count() == 0:
        cards = page.locator("div.EimVGf")
    total_cards = cards.count()
    log(f"[Google Jobs] Found {total_cards} individual job cards in {city}.")
    max_days = _freshness_days(freshness)
    city_low = city.strip().lower()
    added = 0

    for i in range(total_cards):
        if added >= cap or not _wait_if_paused(pause_ev, stop_ev):
            break
        card = cards.nth(i)
        try:
            card_txt = card.inner_text(timeout=1500)
            lines = [ln.strip() for ln in card_txt.splitlines() if ln.strip()]
            # Skip single-letter monogram avatar badge if present (e.g. "S", "I", "G")
            if lines and len(lines[0]) <= 2 and len(lines) >= 3:
                lines = lines[1:]
            if len(lines) < 2:
                continue
            title = lines[0]
            company = lines[1]
            loc_line = lines[2] if len(lines) > 2 else city
            loc_txt = loc_line.split("•")[0].strip() if "•" in loc_line else loc_line
            source_name = loc_line.split("via ")[-1].strip() if "via " in loc_line else "Google Jobs"

            posted = ""
            salary = ""
            emp_mode = ""
            for ln in lines[3:]:
                low = ln.lower()
                if any(w in low for w in ("ago", "yesterday", "today", "hour", "day", "week")):
                    posted = ln
                elif any(c in ln for c in ("₹", "$", "€", "£", "L–", "a year", "a month")):
                    salary = ln
                elif any(w in low for w in ("full", "part", "intern", "contract", "remote")):
                    emp_mode = ln

            if posted and not _posted_within_freshness(posted, max_days):
                continue

            key = (title.lower(), company.lower(), city_low)
            if key in seen_keys:
                continue
            seen_keys.add(key)

            card.click(timeout=2500)
            time.sleep(0.9)

            apply_links = page.evaluate("""() => {
                return [...document.querySelectorAll('a')]
                    .filter(a => {
                        if (!a.href || a.offsetParent === null) return false;
                        const r = a.getBoundingClientRect();
                        if (r.width <= 0 || r.height <= 0) return false;
                        return /apply/i.test(a.innerText || '') && (a.href.includes('/goto?') || !a.href.includes('google.com'));
                    })
                    .map(a => ({txt: a.innerText.trim(), href: a.href}));
            }""")
            apply_url = apply_links[0]["href"] if apply_links else page.url
            if "google.com/goto?" in apply_url:
                try:
                    gr = requests.get(apply_url, headers=HEADERS, allow_redirects=True, stream=True, timeout=4)
                    if gr.url and "google.com" not in gr.url:
                        apply_url = gr.url.split("?utm_")[0]
                    gr.close()
                except Exception:
                    pass
            if apply_links and "on " in apply_links[0]["txt"].lower():
                source_name = apply_links[0]["txt"].split("on ", 1)[-1].strip()

            detail_txt = page.evaluate("""(jobTitle) => {
                const panels = [...document.querySelectorAll('div[jsname], div.whazf, div#tl_ditsc, c-wiz')];
                const match = panels.find(el => el.innerText && el.innerText.includes(jobTitle) && el.innerText.length > 250 && el.innerText.length < 15000);
                return match ? match.innerText : '';
            }""", title) or card_txt

            emails = extract_emails_from_text(detail_txt)
            phones = extract_phones_from_text(detail_txt)
            company_website = ""
            if fetch_contacts and (not emails or not phones):
                ce, cp, cw = lookup_company_contacts(company, city, lookup_page)
                if ce and not emails:
                    emails = [ce]
                if cp and not phones:
                    phones = [cp]
                if cw:
                    company_website = cw

            item = {
                "title": title,
                "company": company,
                "location": loc_txt or city,
                "posted": posted or f"<= {max_days}d",
                "work_mode": emp_mode or (work_mode.title() if work_mode != "all" else "Full-time"),
                "salary": salary,
                "match_pct": compute_match_pct(skills, f"{title} {detail_txt[:3000]}"),
                "email": ", ".join(emails[:2]),
                "phone": ", ".join(phones[:2]),
                "apply_url": apply_url,
                "website": company_website,
                "source": source_name,
            }
            emit(item)
            added += 1
            log(f"  [Google Jobs {added}/{cap}] {title} @ {company} ({source_name})")
        except Exception:
            continue
    return added


def _scrape_open_feeds(
    role: str,
    city: str,
    freshness: str,
    skills: str,
    cap: int,
    seen_keys: Set[Tuple[str, str, str]],
    stop_ev: threading.Event,
    log: Callable[[str], None],
    emit: Callable[[Dict[str, str]], None],
) -> int:
    """Query free public real-time job APIs (Remotive, Jobicy, Arbeitnow) for fresh individual jobs."""
    max_days = _freshness_days(freshness)
    city_low = city.strip().lower()
    role_words = [w.lower() for w in role.split() if len(w) > 1]
    added = 0

    # 1. Remotive (remote/global tech & marketing jobs)
    if not stop_ev.is_set() and added < cap:
        try:
            r = requests.get(
                "https://remotive.com/api/remote-jobs",
                params={"search": role, "limit": 20},
                headers=HEADERS,
                timeout=8,
            )
            if r.ok:
                for j in r.json().get("jobs", []):
                    if added >= cap:
                        break
                    posted = str(j.get("publication_date") or "")[:10]
                    if not _posted_within_freshness(posted, max_days):
                        continue
                    title = str(j.get("title") or "").strip()
                    company = str(j.get("company_name") or "").strip()
                    loc = str(j.get("candidate_required_location") or "Remote").strip()
                    if city_low not in ("remote", "wfh", "anywhere", "india") and "worldwide" not in loc.lower() and "india" not in loc.lower() and city_low not in loc.lower():
                        continue
                    key = (title.lower(), company.lower(), city_low)
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    desc = BeautifulSoup(str(j.get("description") or ""), "html.parser").get_text(" ", strip=True)
                    item = {
                        "title": title,
                        "company": company,
                        "location": loc,
                        "posted": posted or "Recent",
                        "work_mode": "Remote",
                        "salary": str(j.get("salary") or ""),
                        "match_pct": compute_match_pct(skills, f"{title} {desc}"),
                        "email": ", ".join(extract_emails_from_text(desc)),
                        "phone": ", ".join(extract_phones_from_text(desc)),
                        "apply_url": str(j.get("url") or ""),
                        "website": "",
                        "source": "remotive.com",
                    }
                    emit(item)
                    added += 1
                    log(f"  [Remotive {added}/{cap}] {title} @ {company} ({posted})")
        except Exception:
            pass

    # 2. Arbeitnow (open job board API)
    if not stop_ev.is_set() and added < cap:
        try:
            r = requests.get("https://www.arbeitnow.com/api/job-board-api", headers=HEADERS, timeout=8)
            if r.ok:
                for j in r.json().get("data", []):
                    if added >= cap:
                        break
                    title = str(j.get("title") or "").strip()
                    desc = BeautifulSoup(str(j.get("description") or ""), "html.parser").get_text(" ", strip=True)
                    if not all(w in title.lower() for w in role_words[:2]):
                        continue
                    loc = str(j.get("location") or "").strip()
                    is_rem = bool(j.get("remote"))
                    if not is_rem and city_low not in loc.lower():
                        continue
                    ts = int(j.get("created_at") or 0)
                    posted = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d") if ts else "Recent"
                    if not _posted_within_freshness(posted, max_days):
                        continue
                    company = str(j.get("company_name") or "").strip()
                    key = (title.lower(), company.lower(), city_low)
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    item = {
                        "title": title,
                        "company": company,
                        "location": "Remote" if is_rem else loc,
                        "posted": posted,
                        "work_mode": "Remote" if is_rem else "Full-time",
                        "salary": "",
                        "match_pct": compute_match_pct(skills, f"{title} {desc}"),
                        "email": ", ".join(extract_emails_from_text(desc)),
                        "phone": ", ".join(extract_phones_from_text(desc)),
                        "apply_url": str(j.get("url") or ""),
                        "website": "",
                        "source": "arbeitnow.com",
                    }
                    emit(item)
                    added += 1
                    log(f"  [Arbeitnow {added}/{cap}] {title} @ {company} ({posted})")
        except Exception:
            pass

    return added


def _decode_bing_url(href: str) -> str:
    if "bing.com/ck/a" in href and "u=a1" in href:
        try:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
            u_val = qs.get("u", [""])[0]
            if u_val.startswith("a1"):
                b64 = u_val[2:]
                b64 += "=" * ((4 - len(b64) % 4) % 4)
                decoded = base64.urlsafe_b64decode(b64).decode("utf-8", errors="ignore")
                if decoded.startswith("http"):
                    return decoded
        except Exception:
            pass
    return href


def _scrape_ats_career_pages(
    page,
    role: str,
    city: str,
    freshness: str,
    skills: str,
    cap: int,
    fetch_contacts: bool,
    seen_keys: Set[Tuple[str, str, str]],
    pause_ev: threading.Event,
    stop_ev: threading.Event,
    log: Callable[[str], None],
    emit: Callable[[Dict[str, str]], None],
) -> int:
    """Discover individual ATS & company career job postings across the open web."""
    queries = [
        f'{role} {city} (site:greenhouse.io OR site:lever.co OR site:workable.com OR site:ashbyhq.com OR site:myworkdayjobs.com OR site:smartrecruiters.com OR site:zohorecruit.com OR site:keka.com)',
        f'"{role}" "{city}" (inurl:job OR inurl:careers) -tutorial -blog -course',
    ]
    urls: List[str] = []
    seen_u: Set[str] = set()
    for q in queries:
        try:
            search_url = f"https://www.bing.com/search?q={urllib.parse.quote_plus(q)}"
            page.goto(search_url, wait_until="domcontentloaded", timeout=15000)
            page.wait_for_selector("li.b_algo h2 a", timeout=6000)
            raw_links = page.eval_on_selector_all("li.b_algo h2 a", "els => els.map(e => e.href || '')")
            for raw in raw_links:
                u = _decode_bing_url(raw)
                low = u.lower()
                if u.startswith("http") and "bing.com" not in low and not any(b in low for b in SKIP_JOB_DOMAINS) and not any(p in low for p in SKIP_URL_PARTS):
                    if u not in seen_u:
                        seen_u.add(u)
                        urls.append(u)
        except Exception:
            continue

    log(f"[ATS & Career Pages] Checking {len(urls)} direct job URLs for {city}...")
    max_days = _freshness_days(freshness)
    city_low = city.strip().lower()
    added = 0

    for target_url in urls:
        if added >= cap or not _wait_if_paused(pause_ev, stop_ev):
            break
        try:
            r = requests.get(target_url, headers=HEADERS, timeout=7, allow_redirects=True)
            if not r.ok or "text/html" not in r.headers.get("content-type", "").lower():
                continue
            soup = BeautifulSoup(r.text, "html.parser")
            domain = urllib.parse.urlparse(target_url).netloc.replace("www.", "")
            postings = _extract_jsonld_jobpostings(soup)

            if postings:
                for node in postings[:2]:
                    if added >= cap:
                        break
                    parsed = _parse_jobposting_node(node, target_url, city)
                    if not parsed["title"] or not _posted_within_freshness(parsed["posted"], max_days):
                        continue
                    key = (parsed["title"].lower(), (parsed["company"] or domain).lower(), city_low)
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    page_txt = soup.get_text(" ", strip=True)
                    emails = extract_emails_from_text(parsed["desc_txt"] + " " + page_txt)
                    phones = extract_phones_from_text(parsed["desc_txt"] + " " + page_txt)
                    if fetch_contacts and not emails and parsed["website"]:
                        ce, cp = crawl_company_contacts(parsed["website"])
                        if ce:
                            emails = [ce]
                        if cp and not phones:
                            phones = [cp]
                    item = {
                        "title": parsed["title"],
                        "company": parsed["company"] or domain,
                        "location": parsed["location"] or city,
                        "posted": parsed["posted"],
                        "work_mode": parsed["work_mode"],
                        "salary": parsed["salary"],
                        "match_pct": compute_match_pct(skills, f"{parsed['title']} {parsed['desc_txt']}"),
                        "email": ", ".join(emails[:2]),
                        "phone": ", ".join(phones[:2]),
                        "apply_url": parsed["apply_url"],
                        "website": parsed["website"],
                        "source": domain,
                    }
                    emit(item)
                    added += 1
                    log(f"  [ATS {added}/{cap}] {item['title']} @ {item['company']} ({domain})")
            elif any(h in target_url.lower() for h in ATS_JOB_URL_HINTS):
                h1 = soup.select_one("h1")
                title = h1.get_text(" ", strip=True)[:100] if h1 else ""
                if not title or re.match(r"^\d[\d,]*\+?\s+", title) or role.split()[0].lower() not in title.lower():
                    continue
                body_txt = soup.get_text(" ", strip=True)
                key = (title.lower(), domain.lower(), city_low)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                emails = extract_emails_from_text(body_txt)
                phones = extract_phones_from_text(body_txt)
                item = {
                    "title": title,
                    "company": domain,
                    "location": city,
                    "posted": f"<= {max_days}d",
                    "work_mode": "Remote" if "remote" in body_txt[:1500].lower() else "Full-time",
                    "salary": "",
                    "match_pct": compute_match_pct(skills, f"{title} {body_txt[:2500]}"),
                    "email": ", ".join(emails[:2]),
                    "phone": ", ".join(phones[:2]),
                    "apply_url": target_url,
                    "website": f"https://{domain}",
                    "source": domain,
                }
                emit(item)
                added += 1
                log(f"  [Career {added}/{cap}] {title} ({domain})")
        except Exception:
            continue
    return added


def scrape_jobs(
    role: str,
    locations: List[str],
    source: str = "web",
    freshness: str = "7d",
    work_mode: str = "all",
    skills: str = "",
    scroll_delay: float = 2.0,
    max_per_location: int = 25,
    fetch_contacts: bool = True,
    headless: bool = False,
    pause_event: Optional[threading.Event] = None,
    stop_event: Optional[threading.Event] = None,
    on_log: Optional[Callable[[str], None]] = None,
    on_row: Optional[Callable[[Dict[str, str]], None]] = None,
    on_progress: Optional[Callable[[str, int, int], None]] = None,
) -> List[Dict[str, str]]:
    pause_ev = pause_event or threading.Event()
    stop_ev = stop_event or threading.Event()
    log = on_log or (lambda msg: None)
    emit = on_row or (lambda row: None)
    progress = on_progress or (lambda loc, idx, tot: None)

    clean_locs = [loc.strip() for loc in locations if loc and loc.strip()]
    if not clean_locs:
        return []

    cap = max(1, min(150, int(max_per_location or 25)))
    delay = max(1.0, float(scroll_delay or 2.0))
    results: List[Dict[str, str]] = []
    seen_keys: Set[Tuple[str, str, str]] = set()

    def _collect(item: Dict[str, str]) -> None:
        results.append(item)
        emit(item)

    profile_dir = tempfile.mkdtemp(prefix="job_prof_")
    with sync_playwright() as p:
        context = _launch_chrome_context(p, profile_dir, False)
        page = context.pages[0] if context.pages else context.new_page()
        lookup_page = context.new_page() if fetch_contacts else None

        try:
            for idx, city in enumerate(clean_locs, start=1):
                if not _wait_if_paused(pause_ev, stop_ev):
                    break
                progress(city, idx, len(clean_locs))

                gj_added = _scrape_google_jobs_udm8(
                    page, lookup_page, role, city, freshness, work_mode, skills,
                    cap, delay, fetch_contacts, seen_keys, pause_ev, stop_ev, log, _collect,
                )

                rem = max(0, cap - gj_added)
                if rem > 0 and _wait_if_paused(pause_ev, stop_ev):
                    feed_added = _scrape_open_feeds(
                        role, city, freshness, skills, rem, seen_keys, stop_ev, log, _collect,
                    )
                    rem = max(0, rem - feed_added)

                if rem > 0 and _wait_if_paused(pause_ev, stop_ev):
                    _scrape_ats_career_pages(
                        page, role, city, freshness, skills, rem,
                        fetch_contacts, seen_keys, pause_ev, stop_ev, log, _collect,
                    )
        finally:
            try:
                context.close()
            except Exception:
                pass
            shutil.rmtree(profile_dir, ignore_errors=True)

    log(f"Open-web job search finished. Total unique jobs: {len(results)}")
    return results
