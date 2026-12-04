"""Single-provider LLM client with real API calls and deterministic MOCK mode."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)
_mock_warning_logged = False

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class LLMError(RuntimeError):
    """Raised when the LLM call fails or returns unusable output."""


def _load_dotenv_if_present() -> None:
    """Load key=value pairs from .env into os.environ without overwriting existing vars."""
    env_path = PROJECT_ROOT / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    """Parse a JSON object from raw LLM output, tolerating markdown code fences."""
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned).strip()

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if not match:
            raise LLMError("Model response did not contain a valid JSON object.")
        try:
            parsed = json.loads(match.group(0))
        except json.JSONDecodeError as exc:
            raise LLMError(f"Invalid JSON returned by model: {exc}") from exc

    if not isinstance(parsed, dict):
        raise LLMError("Model response JSON must be an object.")
    return parsed


def _parse_prompt_context(prompt: str) -> dict[str, Any]:
    """Extract criterion, levels, and essay text from a RubricReview prompt for MOCK mode."""
    crit_match = re.search(r"Criterion:\s*(.+?)\s*\(ID:\s*([^)]+)\)", prompt)
    criterion_name = crit_match.group(1).strip() if crit_match else "Criterion"
    criterion_id = crit_match.group(2).strip() if crit_match else "criterion"

    levels: dict[int, str] = {}
    for lvl_match in re.finditer(r"^\s*-\s*Score\s+(\d+):\s*(.+)$", prompt, flags=re.MULTILINE):
        levels[int(lvl_match.group(1))] = lvl_match.group(2).strip()

    essay_match = re.search(
        r"=== ESSAY START ===\s*(.*?)\s*=== ESSAY END ===",
        prompt,
        flags=re.DOTALL,
    )
    essay_text = essay_match.group(1).strip() if essay_match else ""
    return {
        "criterion_name": criterion_name,
        "criterion_id": criterion_id,
        "levels": levels,
        "essay_text": essay_text,
    }


def _split_sentences(essay_text: str) -> list[str]:
    if not essay_text:
        return []
    raw_sentences = re.split(r"(?<=[.!?])\s+", essay_text.strip())
    return [s.strip() for s in raw_sentences if len(s.strip()) >= 12]


def _score_essay_heuristically(essay_text: str, criterion_id: str, max_score: int) -> int:
    """Compute a deterministic, quality-sensitive score in [1, max_score] for offline demo mode."""
    if not essay_text:
        return min(3, max_score)

    lower = essay_text.lower()
    words = re.findall(r"\b\w+\b", essay_text)
    word_count = len(words)
    paragraphs = [p for p in essay_text.split("\n\n") if p.strip()]
    sentences = _split_sentences(essay_text)
    avg_sentence_len = word_count / max(len(sentences), 1)
    unique_ratio = len({w.lower() for w in words}) / max(word_count, 1)

    has_thesis_signal = any(
        k in lower
        for k in (
            "should",
            "must",
            "because",
            "although",
            "while ",
            "ultimately",
            "argue",
            "essential",
            "necessary",
        )
    )
    has_evidence_signal = any(
        k in lower
        for k in (
            "for example",
            "study",
            "research",
            "survey",
            "percent",
            "%",
            "report",
            "data",
            "evidence",
            "university",
            "journal",
            "according to",
            "202",
        )
    )
    has_transition_signal = sum(
        1
        for k in (
            "first",
            "second",
            "however",
            "moreover",
            "furthermore",
            "consequently",
            "in contrast",
            "in conclusion",
            "finally",
            "meanwhile",
            "therefore",
        )
        if k in lower
    )

    if criterion_id == "thesis":
        pts = 1
        if word_count >= 120:
            pts += 1
        if has_thesis_signal:
            pts += 1
        if ("although" in lower or "while " in lower) and ("should" in lower or "must" in lower):
            pts += 1
    elif criterion_id == "evidence":
        pts = 1
        if word_count >= 140:
            pts += 1
        if has_evidence_signal:
            pts += 1
        if sum(1 for k in ("%", "study", "report", "university", "for example", "data") if k in lower) >= 2:
            pts += 1
    elif criterion_id == "organization":
        pts = 1
        if len(paragraphs) >= 3:
            pts += 1
        if has_transition_signal >= 2:
            pts += 1
        if len(paragraphs) >= 4 and has_transition_signal >= 3:
            pts += 1
    else:
        pts = 1
        if word_count >= 120 and avg_sentence_len >= 11:
            pts += 1
        if unique_ratio >= 0.52 and avg_sentence_len >= 13:
            pts += 1
        if unique_ratio >= 0.58 and word_count >= 200:
            pts += 1

    # Small deterministic jitter when no heuristic rule clearly separates borderline essays
    if pts < 1:
        pts = 1
    return max(1, min(max_score, pts))


def _pick_mock_quote(essay_text: str, criterion_id: str) -> str:
    """Pick an exact verbatim sentence from the essay suited to the criterion."""
    sentences = _split_sentences(essay_text)
    if not sentences:
        return essay_text[:120].strip() if essay_text else "Sample passage from the essay."

    if criterion_id == "thesis":
        # Prefer first or second sentence, or one with thesis language
        for s in sentences[:4]:
            if any(k in s.lower() for k in ("should", "must", "because", "although", "argue", "essential")):
                return s
        return sentences[min(1, len(sentences) - 1)]
    if criterion_id == "evidence":
        for s in sentences:
            if any(k in s.lower() for k in ("%", "study", "report", "research", "survey", "university", "example", "data")):
                return s
        return sentences[len(sentences) // 2]
    if criterion_id == "organization":
        for s in sentences[1:]:
            if any(k in s.lower() for k in ("however", "first", "moreover", "furthermore", "in conclusion", "finally", "meanwhile")):
                return s
        return sentences[min(2, len(sentences) - 1)]
    # language or fallback: pick a well-formed middle/late sentence
    idx = int(hashlib.sha256(criterion_id.encode("utf-8")).hexdigest(), 16) % len(sentences)
    return sentences[idx]


def _mock_llm(prompt: str) -> dict[str, Any]:
    ctx = _parse_prompt_context(prompt)
    levels: dict[int, str] = ctx["levels"] or {
        4: "Exemplary performance",
        3: "Proficient performance",
        2: "Developing performance",
        1: "Beginning performance",
    }
    max_score = max(levels.keys())
    essay_text = ctx["essay_text"]
    criterion_id = ctx["criterion_id"]
    criterion_name = ctx["criterion_name"]

    score = _score_essay_heuristically(essay_text, criterion_id, max_score)
    quote = _pick_mock_quote(essay_text, criterion_id)
    level_desc = levels.get(score, "Meets criterion expectations at this level")
    comment = (
        f"For {criterion_name}, this essay earns a {score}/{max_score} because it aligns with "
        f"'{level_desc.rstrip('.')}'. The quoted passage illustrates how the writer handles this element."
    )
    return {"score": score, "quote": quote, "comment": comment}


def _call_anthropic(prompt: str, api_key: str, model: str) -> dict[str, Any]:
    url = "https://api.anthropic.com/v1/messages"
    payload = {
        "model": model,
        "max_tokens": 512,
        "temperature": 0,
        "messages": [{"role": "user", "content": prompt}],
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise LLMError(f"Anthropic API error ({exc.code}): {detail}") from exc
    except urllib.error.URLError as exc:
        raise LLMError(f"Network error calling Anthropic API: {exc.reason}") from exc

    content_blocks = body.get("content", [])
    text_parts = [b.get("text", "") for b in content_blocks if b.get("type") == "text"]
    raw_text = "\n".join(text_parts).strip()
    if not raw_text:
        raise LLMError("Anthropic API returned an empty response.")
    return _extract_json_object(raw_text)


def _call_openai(prompt: str, api_key: str, model: str) -> dict[str, Any]:
    url = "https://api.openai.com/v1/chat/completions"
    payload = {
        "model": model,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {
                "role": "system",
                "content": "You are a careful essay grader. Reply with valid JSON only.",
            },
            {"role": "user", "content": prompt},
        ],
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise LLMError(f"OpenAI API error ({exc.code}): {detail}") from exc
    except urllib.error.URLError as exc:
        raise LLMError(f"Network error calling OpenAI API: {exc.reason}") from exc

    choices = body.get("choices", [])
    if not choices:
        raise LLMError("OpenAI API returned no choices.")
    raw_text = (choices[0].get("message", {}).get("content") or "").strip()
    if not raw_text:
        raise LLMError("OpenAI API returned an empty message.")
    return _extract_json_object(raw_text)


def call_llm(prompt: str) -> dict[str, Any]:
    """Call the configured LLM provider (or MOCK mode) and return parsed JSON."""
    _load_dotenv_if_present()

    provider = os.environ.get("LLM_PROVIDER", "anthropic").strip().lower()
    mock_flag = os.environ.get("MOCK_LLM", "").strip().lower()

    if provider == "openai":
        api_key = (os.environ.get("OPENAI_API_KEY") or os.environ.get("LLM_API_KEY") or "").strip()
        model = (os.environ.get("LLM_MODEL") or "gpt-4o-mini").strip()
    elif provider == "anthropic":
        api_key = (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("LLM_API_KEY") or "").strip()
        model = (os.environ.get("LLM_MODEL") or "claude-3-5-sonnet-latest").strip()
    else:
        raise LLMError(f"Unsupported LLM_PROVIDER '{provider}'. Expected 'anthropic' or 'openai'.")

    if mock_flag in {"1", "true", "yes"}:
        return _mock_llm(prompt)

    if not api_key:
        if mock_flag in {"0", "false", "no"}:
            raise LLMError(
                f"MOCK_LLM is disabled but no API key is set for provider '{provider}'."
            )
        global _mock_warning_logged
        if not _mock_warning_logged:
            logger.warning("No LLM API key configured; falling back to MOCK_LLM mode.")
            _mock_warning_logged = True
        return _mock_llm(prompt)

    if provider == "openai":
        return _call_openai(prompt, api_key, model)
    return _call_anthropic(prompt, api_key, model)
