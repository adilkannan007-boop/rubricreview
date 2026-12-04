"""Pydantic models for RubricReview API requests and responses."""

from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field, field_validator


class Criterion(BaseModel):
    id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    max_score: int = Field(4, ge=1, le=100)
    levels: dict[str, str] = Field(..., min_length=1)

    @field_validator("levels")
    @classmethod
    def validate_levels(cls, v: dict[str, str]) -> dict[str, str]:
        for key, desc in v.items():
            try:
                int(key)
            except ValueError as exc:
                raise ValueError(f"Rubric level key '{key}' must be an integer string") from exc
            if not desc.strip():
                raise ValueError(f"Rubric level '{key}' description cannot be empty")
        return v


class RubricInput(BaseModel):
    name: str = Field(..., min_length=1)
    criteria: list[Criterion] = Field(..., min_length=1)


class RubricOut(BaseModel):
    id: int
    name: str
    criteria: list[Criterion]


class FeedbackOut(BaseModel):
    id: int
    essay_id: int
    criterion_id: str
    criterion_name: str
    max_score: int
    ai_score: int
    quote: str
    ai_comment: str
    teacher_score: Optional[int] = None
    teacher_comment: Optional[str] = None
    status: Literal["pending", "approved", "rejected"]
    verified: bool


class EssayReviewOut(BaseModel):
    id: int
    rubric_id: int
    student_label: str
    text: str
    feedback: list[FeedbackOut]


class FeedbackPatch(BaseModel):
    action: Literal["approve", "reject", "edit"]
    teacher_score: Optional[int] = Field(None, ge=1, le=100)
    teacher_comment: Optional[str] = None


class StudentFeedbackItem(BaseModel):
    criterion_id: str
    criterion_name: str
    max_score: int
    score: int
    quote: str
    comment: str
    verified: bool


class StudentEssayOut(BaseModel):
    essay_id: int
    student_label: str
    rubric_name: str
    text: str
    feedback: list[StudentFeedbackItem]


class ProgressOut(BaseModel):
    running: bool
    completed: int
    total: int
    current_essay_id: Optional[int] = None
    current_student_label: Optional[str] = None
    errors: list[str] = Field(default_factory=list)


class CriterionAgreement(BaseModel):
    criterion_id: str
    criterion_name: str
    count: int
    exact_agreement: float
    within_one: float


class EvaluateOut(BaseModel):
    total_pairs: int
    exact_agreement: float
    within_one: float
    qwk: Optional[float] = None
    teacher_edit_rate: Optional[float] = None
    per_criterion: list[CriterionAgreement] = Field(default_factory=list)
