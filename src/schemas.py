"""Pydantic schemas for structured LLM output, storage, and LangGraph state."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal, Optional, TypedDict
from pydantic import BaseModel, Field, HttpUrl


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


TrustLabel = Literal["Official", "Reported", "Expected"]

EventType = Literal[
    "announcement",
    "registration_open",
    "registration_close",
    "test_date",
    "admit_card",
    "result",
    "date_change",
    "delay",
    "general_update",
]


class ExtractedDriveDate(BaseModel):
    """A single date mentioned in a source item, never invented or estimated."""
    label: str = Field(description="What the date refers to, e.g. 'registration_close', 'test_date', 'application_start'")
    exact_date: Optional[str] = Field(
        default=None,
        description="ISO date YYYY-MM-DD ONLY if explicitly stated in the source text. Otherwise null.",
    )
    raw_text: str = Field(
        description="Exact original wording from the source text, especially when vague like 'within a few days' or 'tentatively in February'."
    )


class ExtractedDriveEvent(BaseModel):
    """Structured output schema returned by Gemini for a single drive/news item."""
    is_relevant: bool = Field(
        description="True only if this item is genuinely about fresher/campus/off-campus/intern hiring, drives, NQT, tests, admit cards, or results in India."
    )
    company: str = Field(description="Canonical company name, e.g. 'TCS', 'Infosys', 'Wipro', 'Cognizant', 'Accenture'.")
    drive_name: str = Field(description="Drive or program name, e.g. 'TCS NQT 2027', 'Infosys SP & DSE Off-Campus Drive', or 'General Fresher Hiring'.")
    event_type: EventType = Field(description="Category of update.")
    dates: list[ExtractedDriveDate] = Field(default_factory=list, description="Only dates explicitly mentioned in the text. Leave empty if none.")
    eligible_batch: Optional[str] = Field(default=None, description="e.g. '2027', '2026, 2027', '2025-2027', or null if not stated.")
    eligibility: Optional[str] = Field(default=None, description="Brief eligibility notes explicitly stated (degree, branch, CGPA, backlog criteria), or null.")
    apply_link: Optional[str] = Field(default=None, description="Direct official apply URL if present in the source text, else null.")
    summary: str = Field(description="One concise sentence summarizing the update strictly from the source text.")
    asks_for_payment: bool = Field(
        default=False,
        description="True if the text mentions any registration fee, paid training, deposit, or payment request."
    )
    payment_note: Optional[str] = Field(
        default=None,
        description="Quote/summary of payment wording if asks_for_payment is True."
    )


class DriveRecord(BaseModel):
    """Stored & merged recruitment drive record in data/drives.json."""
    id: str
    company: str
    drive_name: str
    event_type: EventType
    label: TrustLabel
    dates: list[ExtractedDriveDate] = Field(default_factory=list)
    eligible_batch: Optional[str] = None
    eligibility: Optional[str] = None
    apply_link: Optional[str] = None
    sources: list[dict[str, str]] = Field(default_factory=list)  # [{title, url, source_name, source_type, fetched_at}]
    summary: str = ""
    asks_for_payment: bool = False
    payment_note: Optional[str] = None
    status: Literal["open", "closed", "unknown"] = "open"
    first_seen_at: str = Field(default_factory=utc_now_iso)
    last_checked_at: str = Field(default_factory=utc_now_iso)
    last_changed_at: Optional[str] = None
    change_history: list[dict[str, Any]] = Field(default_factory=list)


class RawNewsItem(BaseModel):
    """Raw item fetched from official page, Google News RSS, or placement news RSS."""
    id: str
    company_hint: str
    title: str
    url: str
    source_name: str
    source_type: Literal["official", "google_news_rss", "placement_rss", "placement_page"]
    published_at: Optional[str] = None
    snippet: str = ""
    fetched_at: str = Field(default_factory=utc_now_iso)
    processed: bool = False
    relevant: Optional[bool] = None
    asks_for_payment: bool = False
    drive_id: Optional[str] = None


ExperienceLevel = Literal["fresher", "intern", "experienced", "unclear"]


class JobExperienceVerdict(BaseModel):
    """LLM judgment for a single job's experience requirement."""
    job_id: str = Field(description="Exact job_id from the input list.")
    experience_level: ExperienceLevel = Field(
        description=(
            "'intern' for internships/apprenticeships/trainees; "
            "'fresher' for 0-1 years, new grad, campus, entry-level, or graduate roles; "
            "'experienced' ONLY if clearly requires 2+ years of full-time experience or senior ownership; "
            "'unclear' if experience requirement is not stated or cannot be determined."
        )
    )
    is_internship: bool = Field(default=False, description="True if this is an internship/co-op/apprenticeship role.")
    experience_note: str = Field(
        default="Not stated",
        description="Short quote or fact about experience requirement (e.g. '0-1 yrs', 'Final year intern', '3+ yrs required', or 'Not stated')."
    )
    is_target_tech_role: bool = Field(
        default=True,
        description="True if relevant to CS/SDE/Software/Full Stack/MERN/Backend/Frontend/DevOps/Cloud/SRE/QA-automation engineering."
    )


class JobBatchClassification(BaseModel):
    verdicts: list[JobExperienceVerdict] = Field(default_factory=list)


class JobPosting(BaseModel):
    """Normalized fresher/intern job posting from public ATS APIs."""
    id: str
    company: str
    title: str
    location: str = ""
    url: str
    ats_platform: str
    department: Optional[str] = None
    posted_at: Optional[str] = None
    work_type: Optional[str] = None
    matched_keywords: list[str] = Field(default_factory=list)
    description_snippet: str = ""
    experience_level: ExperienceLevel = "unclear"
    experience_note: str = "Not checked yet"
    is_internship: bool = False
    llm_checked: bool = False
    first_seen_at: str = Field(default_factory=utc_now_iso)
    last_seen_at: str = Field(default_factory=utc_now_iso)
    is_active: bool = True


class AlertEvent(BaseModel):
    """Alert queued to be sent via Telegram."""
    key: str  # unique deduplication key
    category: Literal["new_job", "new_drive", "date_change", "reminder_7d", "reminder_3d", "reminder_1d", "daily_summary"]
    title: str
    body: str
    url: Optional[str] = None
    created_at: str = Field(default_factory=utc_now_iso)


class AgentState(TypedDict, total=False):
    """LangGraph workflow state."""
    mode: str
    target_companies: list[str]
    raw_news: list[dict[str, Any]]
    filtered_news: list[dict[str, Any]]
    raw_jobs: list[dict[str, Any]]
    filtered_jobs: list[dict[str, Any]]
    parsed_drives: list[dict[str, Any]]
    verified_drives: list[dict[str, Any]]
    new_jobs: list[dict[str, Any]]
    new_drives: list[dict[str, Any]]
    changed_drives: list[dict[str, Any]]
    pending_alerts: list[dict[str, Any]]
    llm_calls_used: int
    errors: list[str]
