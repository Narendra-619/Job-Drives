"""Telegram notifications: instant alerts, 7/3/1-day reminders, daily summary, deduplication."""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from typing import Any

import requests

from src.config import (
    DASHBOARD_URL,
    REQUEST_TIMEOUT,
    TELEGRAM_BOT_TOKEN,
    TELEGRAM_CHAT_ID,
    TELEGRAM_DRY_RUN,
)
from src.schemas import AlertEvent, utc_now_iso
from src.storage import ALERTS_SENT_FILE, load_json, save_json

logger = logging.getLogger(__name__)


def _load_sent_keys() -> dict[str, dict[str, Any]]:
    data = load_json(ALERTS_SENT_FILE, {})
    return data if isinstance(data, dict) else {}


def _save_sent_keys(sent: dict[str, dict[str, Any]]) -> None:
    save_json(ALERTS_SENT_FILE, sent)


def send_telegram_message(text: str, dry_run: bool = TELEGRAM_DRY_RUN) -> bool:
    if dry_run or not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("\n--- [TELEGRAM DRY-RUN] ---")
        print(text)
        print("--- [END DRY-RUN] ---\n")
        return True

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text[:4090],
        "disable_web_page_preview": True,
    }
    try:
        resp = requests.post(url, json=payload, timeout=REQUEST_TIMEOUT)
        if resp.status_code == 200:
            return True
        logger.error("Telegram API error HTTP %s: %s", resp.status_code, resp.text[:300])
        return False
    except Exception as exc:
        logger.error("Telegram send failed: %s", exc)
        return False


def _format_alert(alert: AlertEvent) -> str:
    badge_map = {
        "new_job": "NEW JOB",
        "new_drive": "NEW DRIVE",
        "date_change": "DATE CHANGED",
        "reminder_7d": "REMINDER (7 DAYS)",
        "reminder_3d": "REMINDER (3 DAYS)",
        "reminder_1d": "REMINDER (1 DAY)",
        "daily_summary": "DAILY SUMMARY",
    }
    badge = badge_map.get(alert.category, "ALERT")
    lines = [f"[{badge}] {alert.title}", "", alert.body.strip()]
    if alert.url:
        lines.extend(["", f"Link: {alert.url}"])
    return "\n".join(lines)


def dispatch_alerts(alerts: list[AlertEvent], dry_run: bool = TELEGRAM_DRY_RUN) -> int:
    """Send unseen alerts and persist their deduplication keys so none is sent twice."""
    sent = _load_sent_keys()
    count = 0
    for alert in alerts:
        if alert.key in sent:
            continue
        ok = send_telegram_message(_format_alert(alert), dry_run=dry_run)
        if ok:
            sent[alert.key] = {
                "category": alert.category,
                "title": alert.title,
                "sent_at": utc_now_iso(),
                "dry_run": dry_run,
            }
            count += 1
    _save_sent_keys(sent)
    return count


def build_instant_alerts(
    new_jobs: list[dict[str, Any]],
    new_drives: list[dict[str, Any]],
    changed_drives: list[dict[str, Any]],
) -> list[AlertEvent]:
    alerts: list[AlertEvent] = []

    for job in new_jobs:
        exp_lvl = (job.get("experience_level") or "unclear").capitalize()
        exp_note = job.get("experience_note") or "Not stated"
        cat_label = "Internship" if job.get("is_internship") else exp_lvl
        alerts.append(
            AlertEvent(
                key=f"job:{job['id']}",
                category="new_job",
                title=f"[{cat_label}] {job['company']} - {job['title']}",
                body=(
                    f"Experience: {exp_lvl} ({exp_note})\n"
                    f"Location: {job.get('location') or 'Not specified'}\n"
                    f"Platform: {job.get('ats_platform')}\n"
                    f"Matched: {', '.join(job.get('matched_keywords', []))}"
                ),
                url=job.get("url"),
            )
        )

    for drv in new_drives:
        dates_str = _format_dates(drv.get("dates", []))
        pay_warn = "\nWARNING: Payment/fee wording detected!" if drv.get("asks_for_payment") else ""
        alerts.append(
            AlertEvent(
                key=f"drive:new:{drv['id']}",
                category="new_drive",
                title=f"[{drv.get('label', 'Reported')}] {drv['company']} - {drv['drive_name']}",
                body=(
                    f"Event: {drv.get('event_type')}\n"
                    f"Batch: {drv.get('eligible_batch') or 'Not stated'}\n"
                    f"Dates: {dates_str}\n"
                    f"Summary: {drv.get('summary', '')}{pay_warn}"
                ),
                url=drv.get("apply_link") or ((drv.get("sources") or [{}])[0].get("url")),
            )
        )

    for drv in changed_drives:
        latest = (drv.get("change_history") or [{}])[-1]
        changes = latest.get("changes", [])
        change_sig = "|".join(sorted(changes))
        alerts.append(
            AlertEvent(
                key=f"drive:chg:{drv['id']}:{change_sig}",
                category="date_change",
                title=f"[{drv.get('label', 'Reported')}] {drv['company']} - {drv['drive_name']}",
                body="Updates:\n- " + "\n- ".join(changes),
                url=drv.get("apply_link") or latest.get("source_url"),
            )
        )

    return alerts


def build_reminder_alerts(drives: list[dict[str, Any]], today: date | None = None) -> list[AlertEvent]:
    """Generate 7, 3, and 1 day reminders for confirmed exact dates only."""
    if today is None:
        today = datetime.now(timezone.utc).date()
    alerts: list[AlertEvent] = []
    targets = {7: "reminder_7d", 3: "reminder_3d", 1: "reminder_1d"}

    for drv in drives:
        if drv.get("status") == "closed":
            continue
        for d in drv.get("dates", []):
            exact = d.get("exact_date")
            if not exact:
                continue
            try:
                target_date = date.fromisoformat(exact)
            except ValueError:
                continue
            days_left = (target_date - today).days
            if days_left in targets:
                cat = targets[days_left]
                lbl = d.get("label", "deadline")
                alerts.append(
                    AlertEvent(
                        key=f"rem:{drv['id']}:{lbl}:{exact}:{days_left}d",
                        category=cat,  # type: ignore[arg-type]
                        title=f"{drv['company']} - {drv['drive_name']} ({lbl})",
                        body=f"Date: {exact} ({days_left} day{'s' if days_left != 1 else ''} left)\nStatus label: {drv.get('label')}",
                        url=drv.get("apply_link") or ((drv.get("sources") or [{}])[0].get("url")),
                    )
                )
    return alerts


def build_daily_summary_alert(
    jobs: list[dict[str, Any]],
    drives: list[dict[str, Any]],
    errors: list[str],
    today: date | None = None,
) -> AlertEvent:
    if today is None:
        today = datetime.now(timezone.utc).date()
    active_jobs = [j for j in jobs if j.get("is_active", True)]
    upcoming: list[tuple[date, str]] = []
    for drv in drives:
        for d in drv.get("dates", []):
            exact = d.get("exact_date")
            if not exact:
                continue
            try:
                dt = date.fromisoformat(exact)
            except ValueError:
                continue
            if dt >= today:
                upcoming.append((dt, f"{dt.isoformat()} — {drv['company']} {drv['drive_name']} ({d.get('label')})"))
    upcoming.sort(key=lambda x: x[0])

    lines = [
        f"Active fresher/intern jobs: {len(active_jobs)}",
        f"Tracked drives: {len(drives)}",
    ]
    if upcoming:
        lines.append("\nUpcoming dates:")
        for _, line in upcoming[:6]:
            lines.append(f"- {line}")
    if errors:
        lines.append(f"\nWarnings/errors in last run: {len(errors)}")
    if DASHBOARD_URL:
        lines.append(f"\nDashboard: {DASHBOARD_URL}")

    return AlertEvent(
        key=f"summary:{today.isoformat()}",
        category="daily_summary",
        title=f"Daily Job & Drive Summary ({today.isoformat()})",
        body="\n".join(lines),
        url=DASHBOARD_URL or None,
    )


def _format_dates(dates: list[dict[str, Any]]) -> str:
    if not dates:
        return "Not announced"
    parts = []
    for d in dates:
        lbl = d.get("label", "date")
        if d.get("exact_date"):
            parts.append(f"{lbl}: {d['exact_date']}")
        else:
            parts.append(f"{lbl}: {d.get('raw_text', 'TBA')}")
    return "; ".join(parts)
