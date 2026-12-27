"""Collect drive announcements & news from official fresher pages, Google News RSS, and placement news feeds."""
from __future__ import annotations

import logging
from urllib.parse import quote_plus
import feedparser
import requests
from bs4 import BeautifulSoup

from src.config import REQUEST_TIMEOUT, TARGET_BATCH, USER_AGENT
from src.filters import detect_payment_flag, stable_id
from src.schemas import RawNewsItem, utc_now_iso

logger = logging.getLogger(__name__)

# Official fresher hiring pages checked during Stage 1.
# Pages returning 403/404/DNS failures are logged and skipped cleanly.
OFFICIAL_FRESHER_PAGES: dict[str, list[dict[str, str]]] = {
    "TCS": [
        {
            "name": "TCS Entry Level Careers",
            "url": "https://www.tcs.com/careers/india/entry-level",
        },
    ],
    "Infosys": [
        {
            "name": "Infosys Careers Graduates",
            "url": "https://www.infosys.com/careers/graduates.html",
        },
    ],
    "Wipro": [
        {
            "name": "Wipro Careers India",
            "url": "https://careers.wipro.com/early-careers",
        },
    ],
}

# Trusted Indian placement news RSS feeds (public, no login)
PLACEMENT_RSS_FEEDS: list[dict[str, str]] = [
    {"name": "PrepInsta Prime / Blog", "url": "https://prepinsta.com/feed/"},
    {"name": "GeeksforGeeks Jobs/News", "url": "https://www.geeksforgeeks.org/feed/"},
]


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "en-IN,en;q=0.9"})
    return s


def fetch_official_pages(companies: list[str], errors: list[str]) -> list[dict]:
    items: list[dict] = []
    sess = _session()
    for company in companies:
        pages = OFFICIAL_FRESHER_PAGES.get(company, [])
        for page in pages:
            url = page["url"]
            try:
                resp = sess.get(url, timeout=REQUEST_TIMEOUT)
                if resp.status_code != 200:
                    errors.append(f"Official page {url} returned HTTP {resp.status_code}")
                    continue
                soup = BeautifulSoup(resp.text, "html.parser")
                for tag in soup(["script", "style", "noscript", "svg"]):
                    tag.decompose()
                title = (soup.title.string.strip() if soup.title and soup.title.string else page["name"])
                text = " ".join(soup.get_text(" ", strip=True).split())
                snippet = text[:3500]
                if len(snippet) < 80:
                    # Likely JS-rendered shell; log so user knows
                    errors.append(f"Official page {url} appears JS-rendered (too little static text)")
                    continue
                pay_flag, _ = detect_payment_flag(snippet)
                item = RawNewsItem(
                    id=stable_id("official", company, url),
                    company_hint=company,
                    title=title,
                    url=url,
                    source_name=page["name"],
                    source_type="official",
                    published_at=None,
                    snippet=snippet,
                    fetched_at=utc_now_iso(),
                    asks_for_payment=pay_flag,
                )
                items.append(item.model_dump())
            except Exception as exc:
                msg = f"Failed official page {url}: {exc}"
                logger.warning(msg)
                errors.append(msg)
    return items


def fetch_google_news_rss(companies: list[str], errors: list[str], per_company_limit: int = 8) -> list[dict]:
    items: list[dict] = []
    sess = _session()
    for company in companies:
        query = f'"{company}" (fresher OR "off campus" OR hiring OR drive OR NQT OR intern OR "admit card" OR "test date") {TARGET_BATCH} OR 2026'
        rss_url = f"https://news.google.com/rss/search?q={quote_plus(query)}&hl=en-IN&gl=IN&ceid=IN:en"
        try:
            resp = sess.get(rss_url, timeout=REQUEST_TIMEOUT)
            if resp.status_code != 200:
                errors.append(f"Google News RSS for {company} returned HTTP {resp.status_code}")
                continue
            parsed = feedparser.parse(resp.content)
            for entry in parsed.entries[:per_company_limit]:
                title = (entry.get("title") or "").strip()
                link = (entry.get("link") or "").strip()
                if not title or not link:
                    continue
                source_name = "Google News"
                if isinstance(entry.get("source"), dict) and entry["source"].get("title"):
                    source_name = entry["source"]["title"]
                summary_html = entry.get("summary") or ""
                snippet = BeautifulSoup(summary_html, "html.parser").get_text(" ", strip=True)
                published = entry.get("published") or entry.get("updated")
                pay_flag, _ = detect_payment_flag(f"{title} {snippet}")
                item = RawNewsItem(
                    id=stable_id("gnews", company, link),
                    company_hint=company,
                    title=title,
                    url=link,
                    source_name=source_name,
                    source_type="google_news_rss",
                    published_at=published,
                    snippet=snippet[:2000],
                    fetched_at=utc_now_iso(),
                    asks_for_payment=pay_flag,
                )
                items.append(item.model_dump())
        except Exception as exc:
            msg = f"Failed Google News RSS for {company}: {exc}"
            logger.warning(msg)
            errors.append(msg)
    return items


def fetch_placement_rss(companies: list[str], errors: list[str], per_feed_limit: int = 20) -> list[dict]:
    items: list[dict] = []
    sess = _session()
    company_lowers = [(c, c.lower()) for c in companies]
    for feed in PLACEMENT_RSS_FEEDS:
        try:
            resp = sess.get(feed["url"], timeout=REQUEST_TIMEOUT)
            if resp.status_code != 200:
                errors.append(f"Placement RSS {feed['name']} returned HTTP {resp.status_code}")
                continue
            parsed = feedparser.parse(resp.content)
            for entry in parsed.entries[:per_feed_limit]:
                title = (entry.get("title") or "").strip()
                link = (entry.get("link") or "").strip()
                summary_html = entry.get("summary") or ""
                snippet = BeautifulSoup(summary_html, "html.parser").get_text(" ", strip=True)
                combined_lower = f"{title} {snippet}".lower()
                matched_company = next((c for c, cl in company_lowers if cl in combined_lower), None)
                if not matched_company:
                    continue
                pay_flag, _ = detect_payment_flag(f"{title} {snippet}")
                item = RawNewsItem(
                    id=stable_id("placement", matched_company, link),
                    company_hint=matched_company,
                    title=title,
                    url=link,
                    source_name=feed["name"],
                    source_type="placement_rss",
                    published_at=entry.get("published") or entry.get("updated"),
                    snippet=snippet[:2000],
                    fetched_at=utc_now_iso(),
                    asks_for_payment=pay_flag,
                )
                items.append(item.model_dump())
        except Exception as exc:
            msg = f"Failed placement RSS {feed['name']}: {exc}"
            logger.warning(msg)
            errors.append(msg)
    return items


def collect_drives_and_news(companies: list[str], errors: list[str]) -> list[dict]:
    collected: list[dict] = []
    collected.extend(fetch_official_pages(companies, errors))
    collected.extend(fetch_google_news_rss(companies, errors))
    collected.extend(fetch_placement_rss(companies, errors))
    return collected
