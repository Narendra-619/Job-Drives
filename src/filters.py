"""Deterministic code filters run BEFORE calling the LLM to save quota and remove noise."""
from __future__ import annotations

import hashlib
import re
from typing import Any

# Words indicating unmistakably senior / experienced roles to drop BEFORE LLM
SENIOR_KEYWORDS = [
    r"\bsenior\b", r"\bsr\.?\b", r"\blead\b", r"\bstaff\b", r"\bprincipal\b",
    r"\barchitect\b", r"\bmanager\b", r"\bdirector\b", r"\bvp\b", r"\bvice president\b",
    r"\bhead of\b", r"\btech lead\b", r"\bengineering manager\b", r"\bteam lead\b",
    r"\bdistinguished\b", r"\bfellow\b", r"\bexpert\b",
    r"\b[3-9]\+?\s*(?:years?|yrs?)\b", r"\b1[0-9]\+?\s*(?:years?|yrs?)\b",
    r"\b(?:iii|iv|v)\b",
    r"\b(?:sde|swe|software engineer|engineer|developer|sre|sdet)\s*[-–]?\s*(?:3|4|5)\b",
    r"\b(?:l[5-9]|ic[4-9]|e[5-9])\b",
]
SENIOR_RE = re.compile("|".join(SENIOR_KEYWORDS), re.IGNORECASE)

# Words indicating fresher / intern / entry-level / target roles
ROLE_KEYWORDS = [
    r"\bsde\b", r"\bswe\b", r"\bsoftware engineer\b", r"\bsoftware developer\b",
    r"\bfull[\s-]?stack\b", r"\bmern\b", r"\bnode\.?js\b", r"\breact\b",
    r"\bdevops\b", r"\bcloud\b", r"\bsre\b", r"\bsite reliability\b",
    r"\bintern\b", r"\binternship\b", r"\bapprentice\b", r"\btrainee\b",
    r"\bfresher\b", r"\bgraduate engineer\b", r"\bget\b", r"\bcampus\b",
    r"\bnew grad\b", r"\buniversity grad\b", r"\bearly career\b", r"\bentry[\s-]?level\b",
    r"\bassociate software\b", r"\bsystem engineer\b", r"\bsystems engineer\b",
    r"\bdigital\b", r"\bninja\b", r"\bprime\b", r"\bnqt\b",
    r"\bbackend\b", r"\bfrontend\b", r"\bplatform engineer\b", r"\bdeveloper\b",
    r"\bengineer\b",
]
ROLE_RE = re.compile("|".join(ROLE_KEYWORDS), re.IGNORECASE)

# Stronger filter for job board listings (avoid unrelated non-tech roles)
JOB_TECH_KEYWORDS = [
    r"\bsde\b", r"\bswe\b", r"\bsoftware\b", r"\bfull[\s-]?stack\b", r"\bmern\b",
    r"\bbackend\b", r"\bback[\s-]?end\b", r"\bfrontend\b", r"\bfront[\s-]?end\b",
    r"\bdevops\b", r"\bcloud\b", r"\bsre\b", r"\bsite reliability\b",
    r"\bweb developer\b", r"\bapplication developer\b", r"\bplatform engineer\b",
    r"\bassociate engineer\b", r"\bgraduate engineer\b", r"\bsystems? engineer\b",
    r"\bintern\b", r"\binternship\b", r"\bapprentice\b", r"\btrainee\b",
    r"\bfresher\b", r"\bnew grad\b", r"\buniversity grad\b", r"\bgraduate\b",
    r"\bnode\.?js\b", r"\breact\b", r"\bpython developer\b", r"\bjava developer\b",
    r"\bproduction engineer\b", r"\bdeveloper\b",
]
JOB_TECH_RE = re.compile("|".join(JOB_TECH_KEYWORDS), re.IGNORECASE)

# Drive / hiring news relevance filter
HIRING_NEWS_RE = re.compile(
    r"\b(hiring|hire|recruit|recruitment|drive|off[\s-]?campus|on[\s-]?campus|campus|"
    r"nqt|fresher|freshers|intern|internship|register|registration|admit card|hall ticket|"
    r"exam date|test date|assessment|result|shortlist|postpone|delay|reschedule|extended|"
    r"deadline|last date|batch|2026|2027|2028|sp\b|dse\b|ninja|digital|prime|gen\s*c|ase\b|"
    r"walk[\s-]?in|career|careers|opening|openings|vacancy|vacancies|package|lpa)\b",
    re.IGNORECASE,
)

# Payment / scam warning keywords
PAYMENT_RE = re.compile(
    r"\b(registration fee|pay\s*(?:rs|inr|₹|\d)|paid\s+(?:training|course|internship|placement)|"
    r"security deposit|processing fee|exam fee|application fee|₹\s*\d+|rs\.?\s*\d+|"
    r"inr\s*\d+|charge[sd]?\s*(?:for|to)\s*(?:apply|register|join|interview)|"
    r"money\s*(?:to|for)\s*(?:job|offer|register))\b",
    re.IGNORECASE,
)

INDIA_LOC_RE = re.compile(
    r"\b(india|bengaluru|bangalore|hyderabad|pune|chennai|mumbai|delhi|noida|gurgaon|gurugram|"
    r"kolkata|ahmedabad|kochi|coimbatore|indore|jaipur|thiruvananthapuram|trivandrum|"
    r"bhubaneswar|mysuru|mysore|nagpur|chandigarh|remote\s*[-–]?\s*india)\b",
    re.IGNORECASE,
)


def stable_id(*parts: str) -> str:
    raw = "||".join((p or "").strip().lower() for p in parts)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def detect_payment_flag(text: str) -> tuple[bool, str | None]:
    match = PAYMENT_RE.search(text or "")
    if not match:
        return False, None
    start = max(0, match.start() - 40)
    end = min(len(text), match.end() + 60)
    snippet = text[start:end].replace("\n", " ").strip()
    return True, snippet


def is_news_relevant_prefilter(title: str, snippet: str = "", source_type: str = "") -> bool:
    if source_type == "official":
        return True
    combined = f"{title} {snippet}"
    return bool(HIRING_NEWS_RE.search(combined))


def is_senior_role(title: str, description: str = "") -> bool:
    if SENIOR_RE.search(title or ""):
        return True
    # Only check experience years inside short description snippets
    if description:
        exp_match = re.search(r"\b([3-9]|1[0-9])\+?\s*(?:years?|yrs?)\s+(?:of\s+)?experience\b", description, re.IGNORECASE)
        if exp_match:
            return True
    return False


def is_matching_job(title: str, location: str = "", description: str = "", require_india: bool = True) -> tuple[bool, list[str]]:
    """Return (matches, matched_keywords) for a fresher/intern tech role."""
    if is_senior_role(title, description):
        return False, []

    if require_india and location:
        # Keep India locations or unspecified/global remote
        loc_lower = location.lower()
        if not INDIA_LOC_RE.search(location) and "india" not in loc_lower:
            return False, []

    matches = [m.group(0).lower() for m in JOB_TECH_RE.finditer(title or "")]
    if not matches:
        return False, []

    # Deduplicate preserving order
    unique_matches = list(dict.fromkeys(matches))
    return True, unique_matches


def deduplicate_items(items: list[dict[str, Any]], key_fields: tuple[str, ...]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    result: list[dict[str, Any]] = []
    for item in items:
        key = "||".join(str(item.get(f, "")).strip().lower() for f in key_fields)
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result
