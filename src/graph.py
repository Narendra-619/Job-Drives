"""LangGraph workflow: collect -> filter -> parse_llm -> verify -> save -> alert."""
from __future__ import annotations

import logging
from typing import Any

from langgraph.graph import END, START, StateGraph

from src.collectors.drives_news import collect_drives_and_news
from src.collectors.jobs import collect_jobs_from_verified
from src.config import TELEGRAM_DRY_RUN
from src.filters import (
    deduplicate_items,
    is_matching_job,
    is_news_relevant_prefilter,
)
from src.llm import GeminiExtractor
from src.schemas import AgentState, utc_now_iso
from src.storage import (
    DRIVES_FILE,
    JOBS_CACHE_FILE,
    JOBS_FILE,
    NEWS_FILE,
    VERIFIED_COMPANIES_FILE,
    append_run_log,
    load_json,
    save_json,
)
from src.telegram_notifier import (
    build_daily_summary_alert,
    build_instant_alerts,
    build_reminder_alerts,
    dispatch_alerts,
)
from src.verifier import merge_drives, verify_and_normalize_extracted

logger = logging.getLogger(__name__)


def collect_node(state: AgentState) -> dict[str, Any]:
    mode = state.get("mode", "all")
    companies = state.get("target_companies", [])
    errors = list(state.get("errors", []))
    raw_news: list[dict[str, Any]] = []
    raw_jobs: list[dict[str, Any]] = []

    if mode in ("all", "drives"):
        raw_news = collect_drives_and_news(companies, errors)
        logger.info("Collected %d raw drive/news items", len(raw_news))

    if mode in ("all", "jobs"):
        verified = load_json(VERIFIED_COMPANIES_FILE, [])
        if isinstance(verified, list) and verified:
            raw_jobs = collect_jobs_from_verified(verified, errors)
            logger.info("Collected %d raw job postings across %d verified companies", len(raw_jobs), len(verified))
        else:
            errors.append("No verified_companies.json found yet; run scripts/verify_companies.py first.")

    return {"raw_news": raw_news, "raw_jobs": raw_jobs, "errors": errors}


def filter_node(state: AgentState) -> dict[str, Any]:
    existing_news = load_json(NEWS_FILE, [])
    seen_news_ids = {n.get("id") for n in existing_news if isinstance(n, dict) and n.get("processed")}

    # Deduplicate and pre-filter news BEFORE hitting Gemini
    raw_news = deduplicate_items(state.get("raw_news", []), ("id",))
    filtered_news: list[dict[str, Any]] = []
    for item in raw_news:
        if item["id"] in seen_news_ids:
            continue
        if is_news_relevant_prefilter(
            item.get("title", ""),
            item.get("snippet", ""),
            item.get("source_type", ""),
        ):
            filtered_news.append(item)

    # Filter & deduplicate jobs strictly in code (no LLM needed for job API listings)
    raw_jobs = deduplicate_items(state.get("raw_jobs", []), ("company", "title", "location"))
    filtered_jobs: list[dict[str, Any]] = []
    for job in raw_jobs:
        matched, kws = is_matching_job(
            job.get("title", ""),
            job.get("location", ""),
            require_india=True,
        )
        if matched:
            job = dict(job)
            job["matched_keywords"] = kws
            filtered_jobs.append(job)

    logger.info(
        "Filtered news: %d/%d candidates; Filtered jobs: %d/%d matching fresher/intern India tech roles",
        len(filtered_news),
        len(raw_news),
        len(filtered_jobs),
        len(raw_jobs),
    )
    return {"filtered_news": filtered_news, "filtered_jobs": filtered_jobs}


def parse_llm_node(state: AgentState) -> dict[str, Any]:
    errors = list(state.get("errors", []))
    filtered_news = state.get("filtered_news", [])
    filtered_jobs = state.get("filtered_jobs", [])
    parsed_drives: list[dict[str, Any]] = []

    extractor = GeminiExtractor()
    if not extractor.is_configured:
        if filtered_news or filtered_jobs:
            errors.append("Gemini API key not configured; skipping LLM parsing.")
        return {
            "parsed_drives": [],
            "filtered_jobs": filtered_jobs,
            "llm_calls_used": 0,
            "errors": errors,
        }

    # 1) Parse drive/news items
    for item in filtered_news:
        if not extractor.can_call():
            logger.info("Reached Gemini per-run call cap (%d). Remaining items queued for next run.", extractor.max_calls)
            break
        result = extractor.extract_drive_event(item)
        if result is None:
            continue
        parsed_drives.append({"extracted": result.model_dump(), "raw_item": item})

    # 2) Classify job experience levels in batches (with persistent cache)
    job_cache = load_json(JOBS_CACHE_FILE, {})
    if not isinstance(job_cache, dict):
        job_cache = {}

    unclassified: list[dict[str, Any]] = []
    for job in filtered_jobs:
        if job["id"] in job_cache:
            cached = job_cache[job["id"]]
            job["experience_level"] = cached.get("experience_level", "unclear")
            job["experience_note"] = cached.get("experience_note", "Not stated")
            job["is_internship"] = bool(cached.get("is_internship", False))
            job["llm_checked"] = True
            job["_is_target_tech_role"] = bool(cached.get("is_target_tech_role", True))
        else:
            unclassified.append(job)

    BATCH_SIZE = 10
    for i in range(0, len(unclassified), BATCH_SIZE):
        if not extractor.can_call():
            logger.info("Reached Gemini per-run call cap (%d) while classifying jobs; keeping remaining as 'unclear'.", extractor.max_calls)
            break
        batch = unclassified[i : i + BATCH_SIZE]
        verdicts = extractor.classify_jobs_batch(batch)
        for job in batch:
            v = verdicts.get(job["id"])
            if v is not None:
                v_dict = v.model_dump()
                job_cache[job["id"]] = v_dict
                job["experience_level"] = v.experience_level
                job["experience_note"] = v.experience_note
                job["is_internship"] = v.is_internship
                job["llm_checked"] = True
                job["_is_target_tech_role"] = v.is_target_tech_role

    save_json(JOBS_CACHE_FILE, job_cache)

    # Keep fresher, intern, AND unclear roles; drop only confirmed experienced or non-tech roles
    kept_jobs: list[dict[str, Any]] = []
    dropped_exp = 0
    for job in filtered_jobs:
        level = job.get("experience_level", "unclear")
        is_tech = job.pop("_is_target_tech_role", True)
        if not is_tech:
            dropped_exp += 1
            continue
        if level == "experienced":
            dropped_exp += 1
            continue
        kept_jobs.append(job)

    logger.info(
        "LLM job screening: kept %d/%d (fresher/intern/unclear), dropped %d (experienced/non-tech)",
        len(kept_jobs),
        len(filtered_jobs),
        dropped_exp,
    )

    return {
        "parsed_drives": parsed_drives,
        "filtered_jobs": kept_jobs,
        "llm_calls_used": extractor.calls_used,
        "errors": errors,
    }


def verify_node(state: AgentState) -> dict[str, Any]:
    verified_incoming: list[dict[str, Any]] = []
    for entry in state.get("parsed_drives", []):
        norm = verify_and_normalize_extracted(entry["extracted"], entry["raw_item"])
        if norm:
            verified_incoming.append(norm)

    existing_drives = load_json(DRIVES_FILE, [])
    all_drives, new_drives, changed_drives = merge_drives(existing_drives, verified_incoming)

    # Merge jobs & identify brand new jobs
    existing_jobs = load_json(JOBS_FILE, [])
    by_job_id = {j["id"]: j for j in existing_jobs if isinstance(j, dict) and "id" in j}
    new_jobs: list[dict[str, Any]] = []
    now = utc_now_iso()
    for job in state.get("filtered_jobs", []):
        jid = job["id"]
        if jid not in by_job_id:
            job["first_seen_at"] = now
            job["last_seen_at"] = now
            job["is_active"] = True
            by_job_id[jid] = job
            new_jobs.append(job)
        else:
            by_job_id[jid]["last_seen_at"] = now
            by_job_id[jid]["is_active"] = True

    return {
        "verified_drives": all_drives,
        "new_drives": new_drives,
        "changed_drives": changed_drives,
        "new_jobs": new_jobs,
        "filtered_jobs": list(by_job_id.values()),
    }


def save_node(state: AgentState) -> dict[str, Any]:
    mode = state.get("mode", "all")
    now = utc_now_iso()

    if mode in ("all", "drives"):
        save_json(DRIVES_FILE, state.get("verified_drives", []))

        # Persist raw news items (marking LLM-processed ones so we don't spend quota twice)
        existing_news = load_json(NEWS_FILE, [])
        news_by_id = {n["id"]: n for n in existing_news if isinstance(n, dict) and "id" in n}
        for raw in state.get("raw_news", []):
            if raw["id"] not in news_by_id:
                news_by_id[raw["id"]] = raw
        for parsed in state.get("parsed_drives", []):
            rid = parsed["raw_item"]["id"]
            if rid in news_by_id:
                news_by_id[rid]["processed"] = True
                news_by_id[rid]["relevant"] = bool(parsed["extracted"].get("is_relevant"))
        # Keep most recent 400 news items
        all_news = sorted(
            news_by_id.values(),
            key=lambda n: n.get("fetched_at", ""),
            reverse=True,
        )[:400]
        save_json(NEWS_FILE, all_news)

    if mode in ("all", "jobs"):
        all_jobs = sorted(
            state.get("filtered_jobs", []),
            key=lambda j: j.get("first_seen_at", ""),
            reverse=True,
        )
        save_json(JOBS_FILE, all_jobs)

    append_run_log(
        {
            "ran_at": now,
            "mode": mode,
            "companies": state.get("target_companies", []),
            "raw_news": len(state.get("raw_news", [])),
            "filtered_news": len(state.get("filtered_news", [])),
            "llm_calls_used": state.get("llm_calls_used", 0),
            "new_drives": len(state.get("new_drives", [])),
            "changed_drives": len(state.get("changed_drives", [])),
            "new_jobs": len(state.get("new_jobs", [])),
            "errors": state.get("errors", []),
        }
    )
    return {}


def alert_node(state: AgentState) -> dict[str, Any]:
    mode = state.get("mode", "all")
    drives = state.get("verified_drives", load_json(DRIVES_FILE, []))
    jobs = state.get("filtered_jobs", load_json(JOBS_FILE, []))
    errors = state.get("errors", [])

    alerts = build_instant_alerts(
        state.get("new_jobs", []),
        state.get("new_drives", []),
        state.get("changed_drives", []),
    )
    alerts.extend(build_reminder_alerts(drives))
    if mode in ("all", "digest"):
        alerts.append(build_daily_summary_alert(jobs, drives, errors))

    sent_count = dispatch_alerts(alerts, dry_run=TELEGRAM_DRY_RUN)
    logger.info("Dispatched %d Telegram alerts (dry_run=%s)", sent_count, TELEGRAM_DRY_RUN)
    return {"pending_alerts": [a.model_dump() for a in alerts]}


def build_graph():
    graph = StateGraph(AgentState)
    graph.add_node("collect", collect_node)
    graph.add_node("filter", filter_node)
    graph.add_node("parse_llm", parse_llm_node)
    graph.add_node("verify", verify_node)
    graph.add_node("save", save_node)
    graph.add_node("alert", alert_node)

    graph.add_edge(START, "collect")
    graph.add_edge("collect", "filter")
    graph.add_edge("filter", "parse_llm")
    graph.add_edge("parse_llm", "verify")
    graph.add_edge("verify", "save")
    graph.add_edge("save", "alert")
    graph.add_edge("alert", END)

    return graph.compile()
