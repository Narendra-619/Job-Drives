"""Gemini free-tier structured extraction using google-genai + Pydantic."""
from __future__ import annotations

import logging
import time
from typing import Optional

from google import genai
from google.genai import types

from src.config import GEMINI_API_KEY, GEMINI_MAX_CALLS_PER_RUN, GEMINI_MODEL, TARGET_BATCH
from src.schemas import ExtractedDriveEvent, JobBatchClassification, JobExperienceVerdict

logger = logging.getLogger(__name__)


SYSTEM_PROMPT = f"""You are a precise recruitment-drive tracker for a final-year CS student in India (target graduation batch: {TARGET_BATCH}).

Extract structured facts ONLY from the provided source text.
STRICT RULES:
1. NEVER invent, guess, or estimate a date. If the source says "within a few days", "soon", "tentatively in Feb", or gives no date: set `exact_date` to null and keep the EXACT original wording in `raw_text`.
2. Only set `exact_date` (YYYY-MM-DD) when a concrete calendar day, month, and year are explicitly stated in the text (or the published date unambiguously anchors a full date explicitly stated).
3. If the article mentions any fee, payment, deposit, paid training, or paid registration, set `asks_for_payment` to true and quote the exact wording in `payment_note`.
4. Mark `is_relevant` false if it is NOT about fresher/campus/off-campus/intern hiring, NQT, test dates, admit cards, results, or drive updates in India (for example: quarterly earnings, stock news, layoffs, general corporate PR, senior hiring).
5. Preserve exact official URLs found in the text; do NOT fabricate URLs.
"""


JOB_CLASSIFY_PROMPT = f"""You are screening job postings for a final-year CS student in India (graduation batch {TARGET_BATCH}) looking for:
- FRESHER / entry-level / new grad roles (0-1 years experience)
- INTERNSHIPS / co-ops / apprenticeships / trainee roles
- Target tech domains: SDE, Software Engineer, Full Stack, MERN, Backend, Frontend, DevOps, Cloud, SRE.

CRITICAL RULE:
- For each job, return `experience_level`:
  - `"intern"`: internship, co-op, apprenticeship, trainee
  - `"fresher"`: 0-1 years, new grad, campus, graduate, entry-level
  - `"experienced"`: ONLY when the text clearly requires 2+ years of full-time experience or senior/II+ ownership
  - `"unclear"`: whenever the experience requirement is NOT stated or ambiguous — DO NOT guess `"experienced"`!
- Set `is_target_tech_role` to false for non-tech/sales/HR/finance/legal/design/support-only roles.
- Return exact `job_id` values matching the input.
"""


class GeminiExtractor:
    def __init__(
        self,
        api_key: str = GEMINI_API_KEY,
        model: str = GEMINI_MODEL,
        max_calls: int = GEMINI_MAX_CALLS_PER_RUN,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.max_calls = max_calls
        self.calls_used = 0
        self._client: Optional[genai.Client] = None
        if self.api_key:
            self._client = genai.Client(api_key=self.api_key)

    @property
    def is_configured(self) -> bool:
        return bool(self._client)

    def can_call(self) -> bool:
        return self.is_configured and self.calls_used < self.max_calls

    def extract_drive_event(self, item: dict) -> Optional[ExtractedDriveEvent]:
        if not self.can_call():
            return None

        user_prompt = (
            f"Company hint: {item.get('company_hint', '')}\n"
            f"Source name: {item.get('source_name', '')}\n"
            f"Source type: {item.get('source_type', '')}\n"
            f"Published at: {item.get('published_at') or 'unknown'}\n"
            f"Title: {item.get('title', '')}\n"
            f"URL: {item.get('url', '')}\n"
            f"Content/Snippet:\n{item.get('snippet', '')[:4000]}\n"
        )

        last_err: Optional[Exception] = None
        for attempt in range(2):
            try:
                self.calls_used += 1
                response = self._client.models.generate_content(
                    model=self.model,
                    contents=user_prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=SYSTEM_PROMPT,
                        temperature=0.0,
                        response_mime_type="application/json",
                        response_schema=ExtractedDriveEvent,
                    ),
                )
                text = (response.text or "").strip()
                if not text:
                    raise ValueError("Empty response from Gemini")
                return ExtractedDriveEvent.model_validate_json(text)
            except Exception as exc:
                last_err = exc
                err_str = str(exc)
                # Respect rate limits with a short backoff
                if "429" in err_str or "RESOURCE_EXHAUSTED" in err_str:
                    wait_s = 12 * (attempt + 1)
                    logger.warning("Gemini rate limit hit, waiting %ss (attempt %d)", wait_s, attempt + 1)
                    time.sleep(wait_s)
                    continue
                logger.warning("Gemini extraction failed (attempt %d): %s", attempt + 1, exc)
                break

        if last_err:
            logger.error("Giving up on item '%s': %s", item.get("title", "")[:60], last_err)
        return None

    def classify_jobs_batch(self, jobs: list[dict]) -> dict[str, JobExperienceVerdict]:
        """Classify up to ~12 jobs in ONE Gemini call to conserve free-tier quota."""
        if not jobs or not self.can_call():
            return {}

        blocks = []
        for j in jobs:
            snippet = (j.get("description_snippet") or "").replace("\n", " ").strip()[:650]
            blocks.append(
                f"job_id: {j['id']}\n"
                f"company: {j.get('company', '')}\n"
                f"title: {j.get('title', '')}\n"
                f"location: {j.get('location', '')}\n"
                f"department: {j.get('department') or 'n/a'}\n"
                f"description: {snippet or '(not provided)'}\n"
            )
        user_prompt = "Classify these jobs:\n\n" + "\n---\n".join(blocks)

        for attempt in range(2):
            try:
                self.calls_used += 1
                response = self._client.models.generate_content(
                    model=self.model,
                    contents=user_prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=JOB_CLASSIFY_PROMPT,
                        temperature=0.0,
                        response_mime_type="application/json",
                        response_schema=JobBatchClassification,
                    ),
                )
                text = (response.text or "").strip()
                if not text:
                    raise ValueError("Empty response from Gemini")
                parsed = JobBatchClassification.model_validate_json(text)
                return {v.job_id: v for v in parsed.verdicts}
            except Exception as exc:
                err_str = str(exc)
                if "429" in err_str or "RESOURCE_EXHAUSTED" in err_str:
                    wait_s = 12 * (attempt + 1)
                    logger.warning("Gemini rate limit on job batch, waiting %ss", wait_s)
                    time.sleep(wait_s)
                    continue
                logger.warning("Gemini job batch classification failed: %s", exc)
                break
        return {}
