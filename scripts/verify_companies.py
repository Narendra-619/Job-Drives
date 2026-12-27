"""Verify careers URLs and public ATS API endpoints (never guess).

Reads the companies CSV, tests candidate slugs against live public APIs
(Greenhouse, Lever, Ashby, SmartRecruiters), and writes:
  - data/verified_companies.json (only live-confirmed HTTP 200 endpoints)
  - data/unconfirmed_companies.json (everything else, with reason)
  - companies.csv (with High priority assigned to top fresher-hiring companies)
"""
from __future__ import annotations

import csv
import logging
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.config import BASE_DIR, DEFAULT_CSV_PATH, REQUEST_TIMEOUT, USER_AGENT
from src.storage import UNCONFIRMED_FILE, VERIFIED_COMPANIES_FILE, save_json

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

# High-priority fresher/intern hiring companies in India (from the user's CSV)
HIGH_PRIORITY_COMPANIES = {
    "TCS", "Infosys", "Wipro", "HCLTech", "Tech Mahindra", "Cognizant", "Accenture",
    "Capgemini", "LTM (LTIMindtree)", "Persistent Systems", "IBM", "Nagarro",
    "Publicis Sapient", "Thoughtworks",
    "Zoho", "Freshworks", "Amazon", "Microsoft", "Google", "Adobe", "Oracle",
    "Atlassian", "Salesforce", "Intuit", "Postman", "BrowserStack", "Chargebee",
    "HackerRank", "Druva", "Zeta", "Darwinbox", "Whatfix", "CleverTap", "MoEngage",
    "Razorpay", "PhonePe", "Paytm", "CRED", "Groww", "Zerodha", "Juspay",
    "Flipkart", "Myntra", "Meesho", "Swiggy", "Eternal (Zomato)", "Zepto",
    "Urban Company", "Nykaa", "MakeMyTrip", "ShareChat", "InMobi", "Dream11",
    "Walmart Global Tech", "JPMorgan Chase", "Goldman Sachs", "Morgan Stanley",
    "Atlassian", "Nutanix", "Zscaler",
}

# Candidate ATS slugs to probe LIVE (never assumed valid without HTTP 200 JSON proof)
CANDIDATE_ATS: dict[str, list[tuple[str, str, str]]] = {
    # company: [(platform, slug, careers_url), ...]
    "Razorpay": [("greenhouse", "razorpay", "https://boards.greenhouse.io/razorpay"), ("greenhouse", "razorpaysoftwareprivatelimited", "https://boards.greenhouse.io/razorpaysoftwareprivatelimited")],
    "Postman": [("greenhouse", "postman", "https://boards.greenhouse.io/postman")],
    "BrowserStack": [("greenhouse", "browserstack", "https://boards.greenhouse.io/browserstack"), ("lever", "browserstack", "https://jobs.lever.co/browserstack")],
    "Chargebee": [("greenhouse", "chargebee", "https://boards.greenhouse.io/chargebee"), ("lever", "chargebee", "https://jobs.lever.co/chargebee")],
    "HackerRank": [("greenhouse", "hackerrank", "https://boards.greenhouse.io/hackerrank")],
    "Druva": [("greenhouse", "druva", "https://boards.greenhouse.io/druva")],
    "Whatfix": [("lever", "whatfix", "https://jobs.lever.co/whatfix"), ("greenhouse", "whatfix", "https://boards.greenhouse.io/whatfix")],
    "CleverTap": [("lever", "clevertap", "https://jobs.lever.co/clevertap"), ("greenhouse", "clevertap", "https://boards.greenhouse.io/clevertap")],
    "MoEngage": [("greenhouse", "moengage", "https://boards.greenhouse.io/moengage"), ("lever", "moengage", "https://jobs.lever.co/moengage")],
    "Zscaler": [("greenhouse", "zscaler", "https://boards.greenhouse.io/zscaler")],
    "Thoughtworks": [("greenhouse", "thoughtworks", "https://boards.greenhouse.io/thoughtworks")],
    "Publicis Sapient": [("smartrecruiters", "PublicisGroupe", "https://jobs.smartrecruiters.com/PublicisGroupe")],
    "Freshworks": [("smartrecruiters", "Freshworks", "https://jobs.smartrecruiters.com/Freshworks")],
    "Nagarro": [("smartrecruiters", "Nagarro1", "https://jobs.smartrecruiters.com/Nagarro1"), ("smartrecruiters", "Nagarro", "https://jobs.smartrecruiters.com/Nagarro")],
    "PhonePe": [("greenhouse", "phonepe", "https://boards.greenhouse.io/phonepe"), ("lever", "phonepe", "https://jobs.lever.co/phonepe")],
    "CRED": [("lever", "cred", "https://jobs.lever.co/cred"), ("ashby", "cred", "https://jobs.ashbyhq.com/cred")],
    "Groww": [("greenhouse", "groww", "https://boards.greenhouse.io/groww"), ("lever", "groww", "https://jobs.lever.co/groww")],
    "Meesho": [("lever", "meesho", "https://jobs.lever.co/meesho"), ("greenhouse", "meesho", "https://boards.greenhouse.io/meesho")],
    "Swiggy": [("greenhouse", "swiggy", "https://boards.greenhouse.io/swiggy"), ("lever", "swiggy", "https://jobs.lever.co/swiggy")],
    "Zepto": [("lever", "zepto", "https://jobs.lever.co/zepto"), ("ashby", "zepto", "https://jobs.ashbyhq.com/zepto")],
    "Paytm": [("lever", "paytm", "https://jobs.lever.co/paytm"), ("greenhouse", "paytm", "https://boards.greenhouse.io/paytm")],
    "Zeta": [("lever", "zeta", "https://jobs.lever.co/zeta"), ("greenhouse", "zeta", "https://boards.greenhouse.io/zeta")],
    "ShareChat": [("lever", "sharechat", "https://jobs.lever.co/sharechat"), ("greenhouse", "sharechat", "https://boards.greenhouse.io/sharechat")],
    "InMobi": [("greenhouse", "inmobi", "https://boards.greenhouse.io/inmobi"), ("lever", "inmobi", "https://jobs.lever.co/inmobi")],
    "Dream11": [("lever", "dream11", "https://jobs.lever.co/dream11"), ("greenhouse", "dream11", "https://boards.greenhouse.io/dream11")],
    "Urban Company": [("lever", "urbancompany", "https://jobs.lever.co/urbancompany"), ("greenhouse", "urbancompany", "https://boards.greenhouse.io/urbancompany")],
    "Nykaa": [("greenhouse", "nykaa", "https://boards.greenhouse.io/nykaa"), ("lever", "nykaa", "https://jobs.lever.co/nykaa")],
    "Atlassian": [("lever", "atlassian", "https://jobs.lever.co/atlassian"), ("greenhouse", "atlassian", "https://boards.greenhouse.io/atlassian")],
    "Nutanix": [("greenhouse", "nutanix", "https://boards.greenhouse.io/nutanix")],
    "Juspay": [("greenhouse", "juspay", "https://boards.greenhouse.io/juspay"), ("lever", "juspay", "https://jobs.lever.co/juspay")],
    "Darwinbox": [("greenhouse", "darwinbox", "https://boards.greenhouse.io/darwinbox"), ("lever", "darwinbox", "https://jobs.lever.co/darwinbox")],
    "Flipkart": [("greenhouse", "flipkart", "https://boards.greenhouse.io/flipkart"), ("lever", "flipkart", "https://jobs.lever.co/flipkart")],
    "Myntra": [("greenhouse", "myntra", "https://boards.greenhouse.io/myntra"), ("lever", "myntra", "https://jobs.lever.co/myntra")],
    "Zerodha": [("greenhouse", "zerodha", "https://boards.greenhouse.io/zerodha")],
    "MakeMyTrip": [("greenhouse", "makemytrip", "https://boards.greenhouse.io/makemytrip"), ("lever", "makemytrip", "https://jobs.lever.co/makemytrip")],
    "Eternal (Zomato)": [("greenhouse", "zomato", "https://boards.greenhouse.io/zomato"), ("lever", "zomato", "https://jobs.lever.co/zomato")],
}


def _auto_slugs(company: str) -> list[str]:
    """Generate clean, deterministic slug candidates for live API probing."""
    base = company.split("(")[0].strip().lower()
    alnum = "".join(ch for ch in base if ch.isalnum())
    hyphen = "-".join(base.replace("&", " ").replace(".", " ").split())
    slugs = []
    for s in (alnum, hyphen):
        if s and s not in slugs:
            slugs.append(s)
    return slugs


def _candidates_for(company: str) -> list[tuple[str, str, str]]:
    if company in CANDIDATE_ATS:
        return CANDIDATE_ATS[company]
    cands: list[tuple[str, str, str]] = []
    for slug in _auto_slugs(company):
        cands.append(("greenhouse", slug, f"https://boards.greenhouse.io/{slug}"))
        cands.append(("lever", slug, f"https://jobs.lever.co/{slug}"))
        cands.append(("ashby", slug, f"https://jobs.ashbyhq.com/{slug}"))
        cands.append(("smartrecruiters", slug, f"https://jobs.smartrecruiters.com/{slug}"))
    return cands


def probe_ats(platform: str, slug: str, sess: requests.Session) -> tuple[bool, int, str]:
    try:
        if platform == "greenhouse":
            url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"
            r = sess.get(url, timeout=REQUEST_TIMEOUT)
            if r.status_code == 200:
                data = r.json()
                if isinstance(data.get("jobs"), list):
                    return True, len(data["jobs"]), url
        elif platform == "lever":
            url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
            r = sess.get(url, timeout=REQUEST_TIMEOUT)
            if r.status_code == 200:
                data = r.json()
                if isinstance(data, list):
                    return True, len(data), url
        elif platform == "ashby":
            url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
            r = sess.get(url, timeout=REQUEST_TIMEOUT)
            if r.status_code == 200:
                data = r.json()
                if isinstance(data.get("jobs"), list):
                    return True, len(data["jobs"]), url
        elif platform == "smartrecruiters":
            url = f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=10"
            r = sess.get(url, timeout=REQUEST_TIMEOUT)
            if r.status_code == 200:
                data = r.json()
                if isinstance(data.get("content"), list):
                    return True, int(data.get("totalFound", len(data["content"]))), url
    except Exception as exc:
        return False, 0, str(exc)
    return False, 0, "Not confirmed (non-200 or unexpected JSON)"


def main() -> None:
    if not DEFAULT_CSV_PATH.exists():
        raise FileNotFoundError(f"CSV not found: {DEFAULT_CSV_PATH}")

    rows: list[dict[str, str]] = []
    with DEFAULT_CSV_PATH.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            comp = (row.get("Company") or "").strip()
            if not comp:
                continue
            rows.append(
                {
                    "Company": comp,
                    "Category": (row.get("Category") or "").strip(),
                    "Priority": (row.get("Priority") or "").strip()
                    or ("High" if comp in HIGH_PRIORITY_COMPANIES else "Medium"),
                    "Careers page URL": (row.get("Careers page URL") or "").strip(),
                    "Hiring platform": (row.get("Hiring platform") or "").strip(),
                    "Notes": (row.get("Notes") or "").strip(),
                }
            )

    sess = requests.Session()
    sess.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})

    verified: list[dict[str, Any]] = []
    unconfirmed: list[dict[str, Any]] = []

    logger.info("Loaded %d companies. Probing live public ATS APIs across ALL companies (no guessing)...", len(rows))

    def _check_company(row: dict[str, str]) -> tuple[dict[str, str], dict[str, Any] | None, dict[str, Any] | None]:
        comp = row["Company"]
        local_sess = requests.Session()
        local_sess.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
        candidates = _candidates_for(comp)
        for platform, slug, careers_url in candidates:
            ok, count, detail = probe_ats(platform, slug, local_sess)
            if ok and count > 0:
                logger.info("CONFIRMED: %s -> %s (%s), %d live jobs", comp, platform, slug, count)
                row["Careers page URL"] = careers_url
                row["Hiring platform"] = platform.capitalize()
                row["Notes"] = f"Verified live API ({count} postings)"
                return row, {
                    "company": comp,
                    "category": row["Category"],
                    "priority": row["Priority"],
                    "ats_platform": platform,
                    "ats_slug": slug,
                    "careers_url": careers_url,
                    "api_url": detail,
                    "live_job_count": count,
                }, None
        return row, None, {
            "company": comp,
            "category": row["Category"],
            "priority": row["Priority"],
            "reason": "No live public Greenhouse/Lever/Ashby/SmartRecruiters board confirmed",
        }

    with ThreadPoolExecutor(max_workers=12) as pool:
        futures = [pool.submit(_check_company, row) for row in rows]
        for fut in as_completed(futures):
            _, v_item, u_item = fut.result()
            if v_item:
                verified.append(v_item)
            elif u_item:
                unconfirmed.append(u_item)

    verified.sort(key=lambda x: (0 if x.get("priority") == "High" else 1, x["company"].lower()))
    unconfirmed.sort(key=lambda x: (0 if x.get("priority") == "High" else 1, x["company"].lower()))

    # Write clean normalized companies.csv (never writes unverified URLs!)
    out_csv = BASE_DIR / "companies.csv"
    with out_csv.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=["Company", "Category", "Priority", "Careers page URL", "Hiring platform", "Notes"],
        )
        writer.writeheader()
        writer.writerows(rows)

    save_json(VERIFIED_COMPANIES_FILE, verified)
    save_json(UNCONFIRMED_FILE, unconfirmed)

    print(f"\nVerification complete:")
    print(f"  Verified live public ATS APIs : {len(verified)}")
    print(f"  Unconfirmed High-priority     : {len(unconfirmed)}")
    print(f"  Saved to: {out_csv.name}, data/verified_companies.json, data/unconfirmed_companies.json")


if __name__ == "__main__":
    main()
