"""Verification, trust labeling, date grounding, deduplication/merging, and change detection."""
from __future__ import annotations

import re
from typing import Any

from src.filters import detect_payment_flag, stable_id
from src.schemas import DriveRecord, ExtractedDriveDate, TrustLabel, utc_now_iso

VAGUE_DATE_RE = re.compile(
    r"\b(within|soon|shortly|tentative|expected|likely|few days|coming weeks|next week|"
    r"next month|tbd|tba|to be announced|to be decided|approx|around|early|mid|late|"
    r"upcoming|anytime|stay tuned)\b",
    re.IGNORECASE,
)


def _date_appears_grounded(exact_date: str, source_text: str) -> bool:
    """Guardrail: reject exact YYYY-MM-DD dates if the year/day don't appear in source text."""
    if not exact_date or not re.match(r"^\d{4}-\d{2}-\d{2}$", exact_date):
        return False
    year, month, day = exact_date.split("-")
    day_int = str(int(day))
    text_lower = source_text.lower()
    # Require year or explicit day+month clue in source text
    month_names = {
        "01": ("jan", "january"), "02": ("feb", "february"), "03": ("mar", "march"),
        "04": ("apr", "april"), "05": ("may",), "06": ("jun", "june"),
        "07": ("jul", "july"), "08": ("aug", "august"), "09": ("sep", "sept", "september"),
        "10": ("oct", "october"), "11": ("nov", "november"), "12": ("dec", "december"),
    }
    has_day = bool(re.search(rf"\b0?{day_int}(?:st|nd|rd|th)?\b", text_lower))
    has_month = any(m in text_lower for m in month_names.get(month, ())) or bool(re.search(rf"[-/]{month}[-/]", text_lower))
    has_year = year in text_lower
    return (has_day and has_month) or (exact_date in text_lower) or (has_day and has_year)


def compute_trust_label(source_type: str, dates: list[ExtractedDriveDate]) -> TrustLabel:
    """
    - Official: came from an official company hiring page.
    - Expected: no exact confirmed date (or only vague wording like 'within a few days').
    - Reported: news/placement report with at least one grounded exact date.
    """
    has_exact = any(bool(d.exact_date) for d in dates)
    if source_type == "official":
        return "Official"
    if not has_exact:
        return "Expected"
    return "Reported"


def verify_and_normalize_extracted(
    extracted: dict[str, Any],
    raw_item: dict[str, Any],
) -> dict[str, Any] | None:
    if not extracted.get("is_relevant"):
        return None

    source_text = f"{raw_item.get('title', '')} {raw_item.get('snippet', '')}"
    verified_dates: list[ExtractedDriveDate] = []
    for d in extracted.get("dates", []):
        exact = d.get("exact_date")
        raw_text = (d.get("raw_text") or "").strip()
        if exact and (VAGUE_DATE_RE.search(raw_text) or not _date_appears_grounded(exact, source_text)):
            # Strip ungrounded/estimated exact date, preserve exact original wording!
            exact = None
        if exact or raw_text:
            verified_dates.append(
                ExtractedDriveDate(
                    label=d.get("label", "date"),
                    exact_date=exact,
                    raw_text=raw_text or exact or "",
                )
            )

    source_type = raw_item.get("source_type", "google_news_rss")
    label = compute_trust_label(source_type, verified_dates)

    # Combine LLM payment flag with deterministic keyword detector
    pay_flag_code, pay_note_code = detect_payment_flag(source_text)
    asks_for_payment = bool(extracted.get("asks_for_payment") or pay_flag_code)
    payment_note = extracted.get("payment_note") or pay_note_code

    company = (extracted.get("company") or raw_item.get("company_hint") or "Unknown").strip()
    drive_name = (extracted.get("drive_name") or f"{company} Fresher Drive").strip()
    # Normalize drive key for merging same drive across multiple sources
    norm_name = re.sub(r"[^a-z0-9]+", " ", drive_name.lower()).strip()
    drive_id = stable_id(company, norm_name)

    record = DriveRecord(
        id=drive_id,
        company=company,
        drive_name=drive_name,
        event_type=extracted.get("event_type", "general_update"),
        label=label,
        dates=verified_dates,
        eligible_batch=extracted.get("eligible_batch"),
        eligibility=extracted.get("eligibility"),
        apply_link=extracted.get("apply_link") or (raw_item.get("url") if source_type == "official" else None),
        sources=[
            {
                "title": raw_item.get("title", ""),
                "url": raw_item.get("url", ""),
                "source_name": raw_item.get("source_name", ""),
                "source_type": source_type,
                "fetched_at": raw_item.get("fetched_at", utc_now_iso()),
            }
        ],
        summary=extracted.get("summary", raw_item.get("title", "")),
        asks_for_payment=asks_for_payment,
        payment_note=payment_note,
    )
    return record.model_dump()


LABEL_RANK = {"Official": 3, "Reported": 2, "Expected": 1}


def _date_map(dates: list[dict[str, Any]]) -> dict[str, str]:
    out: dict[str, str] = {}
    for d in dates:
        key = (d.get("label") or "date").strip().lower()
        val = d.get("exact_date") or ""
        if val:
            out[key] = val
    return out


def merge_drives(
    existing: list[dict[str, Any]],
    incoming: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Merge incoming drive records into existing ones.
    Returns (all_drives, new_drives, changed_drives).
    """
    by_id: dict[str, dict[str, Any]] = {d["id"]: dict(d) for d in existing if "id" in d}
    new_drives: list[dict[str, Any]] = []
    changed_drives: list[dict[str, Any]] = []
    now = utc_now_iso()

    for inc in incoming:
        did = inc["id"]
        if did not in by_id:
            inc["first_seen_at"] = now
            inc["last_checked_at"] = now
            by_id[did] = inc
            new_drives.append(inc)
            continue

        cur = by_id[did]
        cur["last_checked_at"] = now

        # Merge sources uniquely by URL
        seen_urls = {s.get("url") for s in cur.get("sources", [])}
        for s in inc.get("sources", []):
            if s.get("url") and s.get("url") not in seen_urls:
                cur.setdefault("sources", []).append(s)
                seen_urls.add(s["url"])

        # Upgrade trust label if a stronger source confirms it
        if LABEL_RANK.get(inc.get("label", "Expected"), 0) > LABEL_RANK.get(cur.get("label", "Expected"), 0):
            cur["label"] = inc["label"]

        # Track added or changed exact dates
        old_dates = _date_map(cur.get("dates", []))
        new_dates_map = _date_map(inc.get("dates", []))
        changes: list[str] = []
        for label_k, new_val in new_dates_map.items():
            if label_k not in old_dates:
                changes.append(f"Added {label_k}: {new_val}")
            elif old_dates[label_k] != new_val:
                changes.append(f"Changed {label_k}: {old_dates[label_k]} -> {new_val}")

        # Merge date entries preserving both exact and vague wordings
        if inc.get("dates"):
            merged_by_label: dict[str, dict[str, Any]] = {
                (d.get("label") or "date").lower(): d for d in cur.get("dates", [])
            }
            for d in inc["dates"]:
                k = (d.get("label") or "date").lower()
                if k not in merged_by_label:
                    merged_by_label[k] = d
                elif d.get("exact_date"):
                    # Prefer newer confirmed exact date
                    merged_by_label[k] = d
            cur["dates"] = list(merged_by_label.values())

        # Fill missing metadata
        for field in ("eligible_batch", "eligibility", "apply_link"):
            if not cur.get(field) and inc.get(field):
                cur[field] = inc[field]

        if inc.get("asks_for_payment") and not cur.get("asks_for_payment"):
            cur["asks_for_payment"] = True
            cur["payment_note"] = inc.get("payment_note")

        if changes:
            cur["last_changed_at"] = now
            cur.setdefault("change_history", []).append(
                {
                    "at": now,
                    "changes": changes,
                    "source_url": (inc.get("sources") or [{}])[0].get("url", ""),
                }
            )
            changed_drives.append(cur)

    all_drives = sorted(
        by_id.values(),
        key=lambda d: (d.get("last_changed_at") or d.get("first_seen_at") or ""),
        reverse=True,
    )
    return all_drives, new_drives, changed_drives
