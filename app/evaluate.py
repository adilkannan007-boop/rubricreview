"""Agreement metrics comparing AI scores with human grader scores."""

from __future__ import annotations

import math
import sqlite3
from typing import Any

import pandas as pd
from sklearn.metrics import cohen_kappa_score

from app.db import get_active_rubric


def compute_evaluation(conn: sqlite3.Connection) -> dict[str, Any]:
    """Join AI feedback scores and human_scores on (essay_id, criterion_id) and compute metrics."""
    rubric = get_active_rubric(conn)
    criteria_order: list[str] = []
    criteria_names: dict[str, str] = {}
    if rubric:
        for c in rubric.get("criteria", []):
            criteria_order.append(c["id"])
            criteria_names[c["id"]] = c["name"]

    feedback_rows = conn.execute(
        """
        SELECT essay_id, criterion_id, ai_score, ai_comment, teacher_score, teacher_comment
        FROM feedback
        """
    ).fetchall()
    human_rows = conn.execute(
        "SELECT essay_id, criterion_id, score FROM human_scores"
    ).fetchall()

    # Teacher edit rate across all generated feedback items
    teacher_edit_rate: float | None = None
    if feedback_rows:
        edited = 0
        for row in feedback_rows:
            score_changed = (
                row["teacher_score"] is not None
                and int(row["teacher_score"]) != int(row["ai_score"])
            )
            comment_changed = (
                row["teacher_comment"] is not None
                and row["teacher_comment"].strip() != ""
                and row["teacher_comment"].strip() != row["ai_comment"].strip()
            )
            if score_changed or comment_changed:
                edited += 1
        teacher_edit_rate = round(edited / len(feedback_rows), 4)

    if not feedback_rows or not human_rows:
        return {
            "total_pairs": 0,
            "exact_agreement": 0.0,
            "within_one": 0.0,
            "qwk": None,
            "teacher_edit_rate": teacher_edit_rate,
            "per_criterion": [],
        }

    ai_df = pd.DataFrame(
        [
            {
                "essay_id": int(r["essay_id"]),
                "criterion_id": r["criterion_id"],
                "ai_score": int(r["ai_score"]),
            }
            for r in feedback_rows
        ]
    )
    human_df = pd.DataFrame(
        [
            {
                "essay_id": int(r["essay_id"]),
                "criterion_id": r["criterion_id"],
                "human_score": int(r["score"]),
            }
            for r in human_rows
        ]
    )

    merged = pd.merge(ai_df, human_df, on=["essay_id", "criterion_id"], how="inner")
    if merged.empty:
        return {
            "total_pairs": 0,
            "exact_agreement": 0.0,
            "within_one": 0.0,
            "qwk": None,
            "teacher_edit_rate": teacher_edit_rate,
            "per_criterion": [],
        }

    merged["diff"] = (merged["ai_score"] - merged["human_score"]).abs()
    exact_agreement = round(float((merged["diff"] == 0).mean()), 4)
    within_one = round(float((merged["diff"] <= 1).mean()), 4)

    qwk_val: float | None = None
    try:
        raw_qwk = float(
            cohen_kappa_score(
                merged["human_score"].tolist(),
                merged["ai_score"].tolist(),
                weights="quadratic",
            )
        )
        if not math.isnan(raw_qwk):
            qwk_val = round(raw_qwk, 4)
    except Exception:
        qwk_val = None

    # Order per-criterion breakdown by rubric order first, then any extra criterion IDs
    seen_criteria = list(merged["criterion_id"].unique())
    ordered_criteria = [c for c in criteria_order if c in seen_criteria] + [
        c for c in seen_criteria if c not in criteria_order
    ]

    per_criterion = []
    for crit_id in ordered_criteria:
        sub = merged[merged["criterion_id"] == crit_id]
        per_criterion.append(
            {
                "criterion_id": crit_id,
                "criterion_name": criteria_names.get(crit_id, crit_id),
                "count": int(len(sub)),
                "exact_agreement": round(float((sub["diff"] == 0).mean()), 4),
                "within_one": round(float((sub["diff"] <= 1).mean()), 4),
            }
        )

    return {
        "total_pairs": int(len(merged)),
        "exact_agreement": exact_agreement,
        "within_one": within_one,
        "qwk": qwk_val,
        "teacher_edit_rate": teacher_edit_rate,
        "per_criterion": per_criterion,
    }
