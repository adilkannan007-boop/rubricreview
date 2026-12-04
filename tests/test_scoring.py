"""Unit tests for 3-run median aggregation and verification retry logic."""

from app.scoring import score_criterion, select_median_run

SAMPLE_CRITERION = {
    "id": "thesis",
    "name": "Thesis clarity",
    "max_score": 4,
    "levels": {
        "4": "Clear, arguable, specific thesis",
        "3": "Clear thesis, slightly vague scope",
        "2": "Thesis present but unclear",
        "1": "Weak or missing thesis",
    },
}

ESSAY = (
    "High schools should ban smartphones during instructional hours because notifications fracture focus. "
    "Students deserve uninterrupted time to read and discuss complex ideas."
)


def test_select_median_run_picks_median_score_and_matching_metadata() -> None:
    runs = [
        {"score": 4, "quote": "Students deserve uninterrupted time", "comment": "Strong."},
        {"score": 2, "quote": "High schools should ban smartphones", "comment": "Weak."},
        {
            "score": 3,
            "quote": "notifications fracture focus.",
            "comment": "Clear thesis with decent specificity.",
        },
    ]
    selected = select_median_run(runs, essay_text=ESSAY)
    assert selected["score"] == 3
    assert selected["quote"] == "notifications fracture focus."
    assert selected["comment"] == "Clear thesis with decent specificity."


def test_score_criterion_retries_until_quote_verifies() -> None:
    calls = {"count": 0}

    def fake_llm(_prompt: str) -> dict:
        calls["count"] += 1
        # First 3 runs (attempt 0) return a hallucinated quote; attempt 1 succeeds
        if calls["count"] <= 3:
            return {
                "score": 3,
                "quote": "This sentence is completely made up.",
                "comment": "Good thesis.",
            }
        return {
            "score": 4,
            "quote": "High schools should ban smartphones during instructional hours",
            "comment": "Clear and arguable thesis.",
        }

    result = score_criterion(ESSAY, SAMPLE_CRITERION, llm_fn=fake_llm, runs_per_attempt=3, max_retries=2)
    assert calls["count"] == 6
    assert result["ai_score"] == 4
    assert result["verified"] is True


def test_score_criterion_marks_unverified_after_max_retries() -> None:
    calls = {"count": 0}

    def always_bad_quote(_prompt: str) -> dict:
        calls["count"] += 1
        return {
            "score": 2,
            "quote": "Never appears in the essay text.",
            "comment": "Thesis is vague.",
        }

    result = score_criterion(
        ESSAY,
        SAMPLE_CRITERION,
        llm_fn=always_bad_quote,
        runs_per_attempt=3,
        max_retries=2,
    )
    # 1 initial attempt + 2 retries = 3 attempts * 3 runs = 9 calls
    assert calls["count"] == 9
    assert result["ai_score"] == 2
    assert result["verified"] is False
