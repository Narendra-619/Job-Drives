"""Public ATS API collectors: Greenhouse, Lever, Ashby, SmartRecruiters, Workday.

Never guesses unconfirmed endpoints: reads only verified company entries from
data/verified_companies.json. Logs failures and continues.
"""
from __future__ import annotations

import logging
from typing import Any

import requests

from bs4 import BeautifulSoup

from src.config import REQUEST_TIMEOUT, USER_AGENT
from src.filters import stable_id
from src.schemas import JobPosting, utc_now_iso

logger = logging.getLogger(__name__)


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
    return s


def fetch_greenhouse(company: str, board_token: str, sess: requests.Session) -> list[dict[str, Any]]:
    url = f"https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs?content=true"
    resp = sess.get(url, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    out: list[dict[str, Any]] = []
    for job in data.get("jobs", []):
        title = (job.get("title") or "").strip()
        loc = (job.get("location") or {}).get("name") or ""
        link = job.get("absolute_url") or ""
        if not title or not link:
            continue
        dept = None
        depts = job.get("departments") or []
        if depts and isinstance(depts[0], dict):
            dept = depts[0].get("name")
        raw_html = job.get("content") or ""
        snippet = BeautifulSoup(raw_html, "html.parser").get_text(" ", strip=True)[:900] if raw_html else ""
        out.append(
            JobPosting(
                id=stable_id(company, "greenhouse", str(job.get("id", link))),
                company=company,
                title=title,
                location=loc,
                url=link,
                ats_platform="Greenhouse",
                department=dept,
                posted_at=job.get("updated_at"),
                description_snippet=snippet,
                last_seen_at=utc_now_iso(),
            ).model_dump()
        )
    return out


def fetch_lever(company: str, site_slug: str, sess: requests.Session) -> list[dict[str, Any]]:
    url = f"https://api.lever.co/v0/postings/{site_slug}?mode=json"
    resp = sess.get(url, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    out: list[dict[str, Any]] = []
    if not isinstance(data, list):
        return out
    for job in data:
        title = (job.get("text") or "").strip()
        cats = job.get("categories") or {}
        loc = cats.get("location") or ""
        link = job.get("hostedUrl") or job.get("applyUrl") or ""
        if not title or not link:
            continue
        out.append(
            JobPosting(
                id=stable_id(company, "lever", str(job.get("id", link))),
                company=company,
                title=title,
                location=loc,
                url=link,
                ats_platform="Lever",
                department=cats.get("team") or cats.get("department"),
                work_type=cats.get("commitment"),
                description_snippet=(job.get("descriptionPlain") or "")[:900],
                last_seen_at=utc_now_iso(),
            ).model_dump()
        )
    return out


def fetch_ashby(company: str, job_board_name: str, sess: requests.Session) -> list[dict[str, Any]]:
    url = f"https://api.ashbyhq.com/posting-api/job-board/{job_board_name}"
    resp = sess.get(url, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    out: list[dict[str, Any]] = []
    for job in data.get("jobs", []):
        title = (job.get("title") or "").strip()
        loc = job.get("location") or ""
        link = job.get("jobUrl") or ""
        if not title or not link:
            continue
        out.append(
            JobPosting(
                id=stable_id(company, "ashby", str(job.get("id", link))),
                company=company,
                title=title,
                location=loc,
                url=link,
                ats_platform="Ashby",
                department=job.get("department"),
                posted_at=job.get("publishedAt"),
                work_type=job.get("employmentType"),
                description_snippet=(job.get("descriptionPlain") or "")[:900],
                last_seen_at=utc_now_iso(),
            ).model_dump()
        )
    return out


def fetch_smartrecruiters(company: str, company_id: str, sess: requests.Session) -> list[dict[str, Any]]:
    url = f"https://api.smartrecruiters.com/v1/companies/{company_id}/postings?limit=100"
    resp = sess.get(url, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    out: list[dict[str, Any]] = []
    for job in data.get("content", []):
        title = (job.get("name") or "").strip()
        loc_obj = job.get("location") or {}
        loc = ", ".join(p for p in [loc_obj.get("city"), loc_obj.get("region"), loc_obj.get("country")] if p)
        job_id = str(job.get("id", ""))
        link = job.get("ref") or f"https://jobs.smartrecruiters.com/{company_id}/{job_id}"
        if not title or not job_id:
            continue
        out.append(
            JobPosting(
                id=stable_id(company, "smartrecruiters", job_id),
                company=company,
                title=title,
                location=loc,
                url=f"https://jobs.smartrecruiters.com/{company_id}/{job_id}",
                ats_platform="SmartRecruiters",
                department=(job.get("department") or {}).get("label"),
                posted_at=job.get("releasedDate"),
                work_type=(job.get("typeOfEmployment") or {}).get("label"),
                last_seen_at=utc_now_iso(),
            ).model_dump()
        )
    return out


def fetch_workday(company: str, endpoint_url: str, base_careers_url: str, sess: requests.Session) -> list[dict[str, Any]]:
    payload = {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "software"}
    resp = sess.post(endpoint_url, json=payload, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    out: list[dict[str, Any]] = []
    for job in data.get("jobPostings", []):
        title = (job.get("title") or "").strip()
        loc = job.get("locationsText") or ""
        ext_path = job.get("externalPath") or ""
        link = base_careers_url.rstrip("/") + ext_path if ext_path else base_careers_url
        if not title:
            continue
        out.append(
            JobPosting(
                id=stable_id(company, "workday", ext_path or title),
                company=company,
                title=title,
                location=loc,
                url=link,
                ats_platform="Workday",
                posted_at=job.get("postedOn"),
                last_seen_at=utc_now_iso(),
            ).model_dump()
        )
    return out


def collect_jobs_from_verified(verified_companies: list[dict[str, Any]], errors: list[str]) -> list[dict[str, Any]]:
    sess = _session()
    all_jobs: list[dict[str, Any]] = []

    for entry in verified_companies:
        company = entry["company"]
        platform = (entry.get("ats_platform") or "").lower()
        slug = entry.get("ats_slug") or ""
        if not platform or not slug:
            continue
        try:
            if platform == "greenhouse":
                jobs = fetch_greenhouse(company, slug, sess)
            elif platform == "lever":
                jobs = fetch_lever(company, slug, sess)
            elif platform == "ashby":
                jobs = fetch_ashby(company, slug, sess)
            elif platform == "smartrecruiters":
                jobs = fetch_smartrecruiters(company, slug, sess)
            elif platform == "workday":
                jobs = fetch_workday(company, slug, entry.get("careers_url", ""), sess)
            else:
                continue
            logger.info("%s (%s): fetched %d jobs", company, platform, len(jobs))
            all_jobs.extend(jobs)
        except Exception as exc:
            msg = f"Job fetch failed for {company} ({platform}:{slug}): {exc}"
            logger.warning(msg)
            errors.append(msg)
    return all_jobs
