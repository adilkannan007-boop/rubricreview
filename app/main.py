"""FastAPI application and REST API endpoints for RubricReview."""

from __future__ import annotations

import csv
import io
import json
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import ValidationError

from app.db import (
    delete_essay,
    get_active_rubric,
    get_connection,
    get_essay,
    get_review_essays,
    get_student_view,
    init_db,
    insert_essay,
    list_essays,
    patch_feedback_item,
    replace_human_scores,
    save_essay_feedback,
    save_rubric,
)
from app.evaluate import compute_evaluation
from app.ingest import IngestError, extract_text
from app.llm import LLMError
from app.models import (
    EssayReviewOut,
    EvaluateOut,
    FeedbackOut,
    FeedbackPatch,
    ProgressOut,
    RubricInput,
    RubricOut,
    StudentEssayOut,
)
from app.scoring import score_essay

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

_progress_lock = threading.Lock()
_progress_state: dict[str, Any] = {
    "running": False,
    "completed": 0,
    "total": 0,
    "current_essay_id": None,
    "current_student_label": None,
    "errors": [],
}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db(seed=True)
    yield


app = FastAPI(title="RubricReview", version="1.0.0", lifespan=lifespan)


@app.exception_handler(Exception)
async def unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
    """Return clean JSON errors without exposing stack traces."""
    return JSONResponse(
        status_code=500,
        content={"detail": f"Unexpected server error: {exc}"},
    )


@app.get("/")
def serve_index() -> FileResponse:
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Frontend index.html not found.")
    return FileResponse(index_path)


@app.get("/rubric", response_model=RubricOut)
def get_rubric() -> dict[str, Any]:
    conn = get_connection()
    try:
        rubric = get_active_rubric(conn)
        if rubric is None:
            raise HTTPException(status_code=404, detail="No rubric has been uploaded yet.")
        return rubric
    finally:
        conn.close()


@app.post("/rubric", response_model=RubricOut)
async def upload_rubric(request: Request) -> dict[str, Any]:
    content_type = request.headers.get("content-type", "")
    raw_data: Any
    if "multipart/form-data" in content_type:
        form = await request.form()
        file = form.get("file")
        if file is None or not hasattr(file, "read"):
            raise HTTPException(status_code=400, detail="Missing 'file' field in upload.")
        raw_bytes = await file.read()
        try:
            raw_data = json.loads(raw_bytes.decode("utf-8"))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid rubric JSON file: {exc}") from exc
    else:
        try:
            raw_data = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid JSON payload: {exc}") from exc

    try:
        validated = RubricInput.model_validate(raw_data)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()) from exc

    conn = get_connection()
    try:
        return save_rubric(conn, validated.model_dump())
    finally:
        conn.close()


def _label_from_filename(filename: str) -> str:
    stem = Path(filename or "essay").stem
    parts = stem.replace("_", " ").replace("-", " ").split()
    if not parts:
        return "Uploaded Essay"
    return " ".join(p.capitalize() if not p.isdigit() else p for p in parts)


@app.post("/essays")
async def upload_essays(files: list[UploadFile] = File(...)) -> dict[str, Any]:
    if not files:
        raise HTTPException(status_code=400, detail="Please attach at least one essay file.")

    conn = get_connection()
    try:
        rubric = get_active_rubric(conn)
        if rubric is None:
            raise HTTPException(
                status_code=400,
                detail="No rubric exists yet. Upload a rubric before uploading essays.",
            )

        created = []
        for upload in files:
            content = await upload.read()
            try:
                text = extract_text(upload.filename or "essay.txt", content)
            except IngestError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            label = _label_from_filename(upload.filename or "essay.txt")
            created.append(insert_essay(conn, rubric["id"], label, text))
        return {"uploaded": len(created), "essays": created}
    finally:
        conn.close()


@app.delete("/essays/{essay_id}")
def remove_essay(essay_id: int) -> dict[str, Any]:
    with _progress_lock:
        if _progress_state["running"]:
            raise HTTPException(
                status_code=409,
                detail="Cannot delete an essay while batch grading is in progress.",
            )

    conn = get_connection()
    try:
        deleted = delete_essay(conn, essay_id)
        if not deleted:
            raise HTTPException(status_code=404, detail=f"Essay {essay_id} not found.")
        return {"deleted": True, "essay_id": essay_id}
    finally:
        conn.close()


@app.post("/grade/{essay_id}", response_model=EssayReviewOut)
def grade_single_essay(essay_id: int) -> dict[str, Any]:
    conn = get_connection()
    try:
        essay = get_essay(conn, essay_id)
        if essay is None:
            raise HTTPException(status_code=404, detail=f"Essay {essay_id} not found.")
        rubric = get_active_rubric(conn)
        if rubric is None:
            raise HTTPException(status_code=400, detail="No active rubric configured.")

        try:
            items = score_essay(essay["text"], rubric)
        except LLMError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        save_essay_feedback(conn, essay_id, items)
        all_reviews = get_review_essays(conn)
        for review in all_reviews:
            if review["id"] == essay_id:
                return review
        raise HTTPException(status_code=404, detail=f"Essay {essay_id} not found after grading.")
    finally:
        conn.close()


def _run_grade_all_worker(essay_ids: list[int], rubric: dict[str, Any]) -> None:
    conn = get_connection()
    try:
        for idx, essay_id in enumerate(essay_ids):
            essay = get_essay(conn, essay_id)
            if essay is None:
                continue
            with _progress_lock:
                _progress_state["current_essay_id"] = essay_id
                _progress_state["current_student_label"] = essay["student_label"]

            try:
                items = score_essay(essay["text"], rubric)
                save_essay_feedback(conn, essay_id, items)
            except Exception as exc:
                with _progress_lock:
                    _progress_state["errors"].append(
                        f"{essay['student_label']} (ID {essay_id}): {exc}"
                    )

            with _progress_lock:
                _progress_state["completed"] = idx + 1
    finally:
        conn.close()
        with _progress_lock:
            _progress_state["running"] = False
            _progress_state["current_essay_id"] = None
            _progress_state["current_student_label"] = None


@app.post("/grade-all", response_model=ProgressOut)
def grade_all_essays() -> dict[str, Any]:
    with _progress_lock:
        if _progress_state["running"]:
            return dict(_progress_state)

    conn = get_connection()
    try:
        rubric = get_active_rubric(conn)
        if rubric is None:
            raise HTTPException(status_code=400, detail="No active rubric configured.")
        essays = list_essays(conn)
        if not essays:
            raise HTTPException(status_code=400, detail="No essays found to grade.")
        essay_ids = [int(e["id"]) for e in essays]
        first = essays[0]
    finally:
        conn.close()

    with _progress_lock:
        _progress_state.update(
            {
                "running": True,
                "completed": 0,
                "total": len(essay_ids),
                "current_essay_id": int(first["id"]),
                "current_student_label": first["student_label"],
                "errors": [],
            }
        )
        snapshot = dict(_progress_state)

    worker = threading.Thread(
        target=_run_grade_all_worker,
        args=(essay_ids, rubric),
        daemon=True,
    )
    worker.start()
    return snapshot


@app.get("/progress", response_model=ProgressOut)
async def get_grading_progress() -> dict[str, Any]:
    with _progress_lock:
        return dict(_progress_state)


@app.get("/review", response_model=list[EssayReviewOut])
def review_essays() -> list[dict[str, Any]]:
    conn = get_connection()
    try:
        return get_review_essays(conn)
    finally:
        conn.close()


@app.patch("/feedback/{feedback_id}", response_model=FeedbackOut)
def update_feedback(feedback_id: int, body: FeedbackPatch) -> dict[str, Any]:
    conn = get_connection()
    try:
        if body.action == "edit" and body.teacher_score is not None:
            row = conn.execute(
                "SELECT criterion_id FROM feedback WHERE id = ?", (feedback_id,)
            ).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail=f"Feedback {feedback_id} not found.")
            rubric = get_active_rubric(conn)
            max_score = 4
            if rubric:
                for crit in rubric.get("criteria", []):
                    if crit["id"] == row["criterion_id"]:
                        max_score = int(crit.get("max_score", 4))
                        break
            if body.teacher_score < 1 or body.teacher_score > max_score:
                raise HTTPException(
                    status_code=400,
                    detail=f"Score must be between 1 and {max_score} for this criterion.",
                )

        updated = patch_feedback_item(
            conn,
            feedback_id=feedback_id,
            action=body.action,
            teacher_score=body.teacher_score,
            teacher_comment=body.teacher_comment,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail=f"Feedback {feedback_id} not found.")
        return updated
    finally:
        conn.close()


@app.get("/student/{essay_id}", response_model=StudentEssayOut)
def student_feedback(essay_id: int) -> dict[str, Any]:
    conn = get_connection()
    try:
        data = get_student_view(conn, essay_id)
        if data is None:
            raise HTTPException(status_code=404, detail=f"Essay {essay_id} not found.")
        return data
    finally:
        conn.close()


@app.post("/human-scores")
async def upload_human_scores(file: UploadFile = File(...)) -> dict[str, Any]:
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded CSV file is empty.")

    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="CSV file must be UTF-8 encoded.") from exc

    reader = csv.DictReader(io.StringIO(text))
    required_cols = {"essay_id", "criterion_id", "score"}
    if not reader.fieldnames or not required_cols.issubset({f.strip() for f in reader.fieldnames}):
        raise HTTPException(
            status_code=400,
            detail="CSV must contain columns: essay_id, criterion_id, score.",
        )

    conn = get_connection()
    try:
        valid_essay_ids = {int(e["id"]) for e in list_essays(conn)}
        parsed_rows: list[tuple[int, str, int]] = []
        for idx, row in enumerate(reader, start=2):
            try:
                essay_id = int(str(row["essay_id"]).strip())
                criterion_id = str(row["criterion_id"]).strip()
                score = int(str(row["score"]).strip())
            except (TypeError, ValueError) as exc:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid row at line {idx}: {exc}",
                ) from exc
            if not criterion_id:
                raise HTTPException(status_code=400, detail=f"Empty criterion_id at line {idx}.")
            if essay_id not in valid_essay_ids:
                raise HTTPException(
                    status_code=400,
                    detail=f"Unknown essay_id {essay_id} at line {idx}.",
                )
            parsed_rows.append((essay_id, criterion_id, score))

        if not parsed_rows:
            raise HTTPException(status_code=400, detail="CSV contained no score rows.")

        count = replace_human_scores(conn, parsed_rows)
        return {"loaded": count}
    finally:
        conn.close()


@app.get("/evaluate", response_model=EvaluateOut)
def evaluate_agreement() -> dict[str, Any]:
    conn = get_connection()
    try:
        return compute_evaluation(conn)
    finally:
        conn.close()
