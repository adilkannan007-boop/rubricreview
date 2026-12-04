"""Scoring pipeline: prompt construction, 3-run median aggregation, and quote verification."""

from __future__ import annotations

import statistics
from typing import Any, Callable

from app.llm import LLMError, call_llm
from app.verifier import verify_quote


def build_criterion_prompt(
    essay_text: str,
    criterion: dict[str, Any],
    strict_retry_note: bool = False,
) -> str:
    """Build a criterion-isolated grading prompt with rubric levels and exact-quote instructions."""
    levels_lines = []
    for level_key in sorted(criterion["levels"].keys(), key=lambda k: int(k), reverse=True):
        levels_lines.append(f"  - Score {level_key}: {criterion['levels'][level_key]}")
    levels_block = "\n".join(levels_lines)

    retry_instruction = ""
    if strict_retry_note:
        retry_instruction = (
            "\nCRITICAL RETRY NOTE: Your previous quote did NOT appear verbatim in the essay. "
            "Copy a single contiguous span directly from the essay without changing a single word or punctuation mark."
        )

    return (
        f"You are grading an essay on ONE rubric criterion only.\n"
        f"Criterion: {criterion['name']} (ID: {criterion['id']})\n"
        f"Score range: 1 to {criterion.get('max_score', 4)}\n"
        f"Rubric levels:\n{levels_block}\n\n"
        f"Instructions:\n"
        f"1. Score ONLY against this criterion using the rubric levels above.\n"
        f"2. Return JSON ONLY with exact keys: {{\"score\": int, \"quote\": str, \"comment\": str}}.\n"
        f"3. Choose a quote copied EXACTLY, word for word, from the essay that best justifies your score.\n"
        f"4. Keep the comment to 1 or 2 sentences and tie it explicitly to the rubric level."
        f"{retry_instruction}\n\n"
        f"=== ESSAY START ===\n"
        f"{essay_text}\n"
        f"=== ESSAY END ==="
    )


def _normalize_llm_result(raw: dict[str, Any], max_score: int) -> dict[str, Any]:
    """Validate and coerce an LLM response dict into {score, quote, comment}."""
    if not isinstance(raw, dict):
        raise LLMError("LLM output must be a JSON object.")

    try:
        score = int(raw["score"])
    except (KeyError, TypeError, ValueError) as exc:
        raise LLMError(f"LLM output missing valid integer 'score': {raw}") from exc

    score = max(1, min(max_score, score))
    quote = str(raw.get("quote") or "").strip()
    comment = str(raw.get("comment") or "").strip()
    if not comment:
        raise LLMError("LLM output missing non-empty 'comment'.")

    return {"score": score, "quote": quote, "comment": comment}


def select_median_run(
    runs: list[dict[str, Any]],
    essay_text: str | None = None,
) -> dict[str, Any]:
    """Return the median score and the quote/comment from the run closest to the median."""
    if not runs:
        raise ValueError("Cannot select median from empty run list.")

    scores = [int(r["score"]) for r in runs]
    median_val = statistics.median(scores)
    median_score = int(round(median_val))

    def sort_key(idx_run: tuple[int, dict[str, Any]]) -> tuple[float, int, int]:
        idx, run = idx_run
        distance = abs(int(run["score"]) - median_val)
        # Prefer runs with a verified quote when two runs are equidistant from the median.
        quote_penalty = 0
        if essay_text is not None and not verify_quote(essay_text, str(run.get("quote", ""))):
            quote_penalty = 1
        return (distance, quote_penalty, idx)

    _, chosen = min(enumerate(runs), key=sort_key)
    return {
        "score": median_score,
        "quote": chosen["quote"],
        "comment": chosen["comment"],
    }


def score_criterion(
    essay_text: str,
    criterion: dict[str, Any],
    llm_fn: Callable[[str], dict[str, Any]] = call_llm,
    runs_per_attempt: int = 3,
    max_retries: int = 2,
) -> dict[str, Any]:
    """Score one criterion via 3 LLM runs (median) and verify quote with up to 2 retries."""
    max_score = int(criterion.get("max_score", 4))
    last_selected: dict[str, Any] | None = None

    for attempt in range(max_retries + 1):
        prompt = build_criterion_prompt(
            essay_text,
            criterion,
            strict_retry_note=(attempt > 0),
        )
        runs: list[dict[str, Any]] = []
        last_error: Exception | None = None

        for _ in range(runs_per_attempt):
            try:
                raw = llm_fn(prompt)
                runs.append(_normalize_llm_result(raw, max_score))
            except Exception as exc:
                last_error = exc

        if not runs:
            raise LLMError(
                f"Failed to score criterion '{criterion['id']}': {last_error}"
            ) from last_error

        selected = select_median_run(runs, essay_text=essay_text)
        last_selected = selected

        if verify_quote(essay_text, selected["quote"]):
            return {
                "criterion_id": criterion["id"],
                "ai_score": selected["score"],
                "quote": selected["quote"],
                "ai_comment": selected["comment"],
                "verified": True,
            }

    assert last_selected is not None
    return {
        "criterion_id": criterion["id"],
        "ai_score": last_selected["score"],
        "quote": last_selected["quote"],
        "ai_comment": last_selected["comment"],
        "verified": False,
    }


def score_essay(
    essay_text: str,
    rubric: dict[str, Any],
    llm_fn: Callable[[str], dict[str, Any]] = call_llm,
) -> list[dict[str, Any]]:
    """Score all criteria in a rubric for a single essay."""
    results = []
    for criterion in rubric["criteria"]:
        results.append(score_criterion(essay_text, criterion, llm_fn=llm_fn))
    return results
