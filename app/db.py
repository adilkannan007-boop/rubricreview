"""SQLite database setup, seeding, and query helpers."""

from __future__ import annotations

import csv
import json
import os
import sqlite3
from pathlib import Path
from typing import Any, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
DEFAULT_DB_PATH = PROJECT_ROOT / "rubricreview.db"


def get_db_path() -> Path:
    """Return the configured SQLite database path."""
    override = os.environ.get("RUBRICREVIEW_DB_PATH")
    if override:
        return Path(override)
    return DEFAULT_DB_PATH


def get_connection(db_path: Optional[Path | str] = None) -> sqlite3.Connection:
    """Open a SQLite connection with row access by column name."""
    path = Path(db_path) if db_path else get_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def create_tables(conn: sqlite3.Connection) -> None:
    """Create the RubricReview schema if it does not yet exist."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS rubrics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            json TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS essays (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rubric_id INTEGER NOT NULL,
            student_label TEXT NOT NULL,
            text TEXT NOT NULL,
            FOREIGN KEY (rubric_id) REFERENCES rubrics(id)
        );

        CREATE TABLE IF NOT EXISTS feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            essay_id INTEGER NOT NULL,
            criterion_id TEXT NOT NULL,
            ai_score INTEGER NOT NULL,
            quote TEXT NOT NULL,
            ai_comment TEXT NOT NULL,
            teacher_score INTEGER,
            teacher_comment TEXT,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'approved', 'rejected')),
            verified INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY (essay_id) REFERENCES essays(id)
        );

        CREATE TABLE IF NOT EXISTS human_scores (
            essay_id INTEGER NOT NULL,
            criterion_id TEXT NOT NULL,
            score INTEGER NOT NULL,
            PRIMARY KEY (essay_id, criterion_id),
            FOREIGN KEY (essay_id) REFERENCES essays(id)
        );
        """
    )
    conn.commit()


def _format_student_label(filename: str) -> str:
    stem = Path(filename).stem
    parts = stem.replace("_", " ").replace("-", " ").split()
    return " ".join(part.capitalize() if not part.isdigit() else part for part in parts)


def seed_if_empty(conn: sqlite3.Connection) -> None:
    """Seed sample rubric, 10 essays, and human_scores.csv on first run."""
    rubric_count = conn.execute("SELECT COUNT(*) FROM rubrics").fetchone()[0]
    if rubric_count == 0:
        rubric_path = DATA_DIR / "rubric.json"
        if rubric_path.exists():
            rubric_data = json.loads(rubric_path.read_text(encoding="utf-8"))
            conn.execute(
                "INSERT INTO rubrics (name, json) VALUES (?, ?)",
                (rubric_data["name"], json.dumps(rubric_data)),
            )
            conn.commit()

    rubric_row = conn.execute("SELECT id FROM rubrics ORDER BY id DESC LIMIT 1").fetchone()
    if rubric_row is None:
        return
    rubric_id = int(rubric_row["id"])

    essay_count = conn.execute("SELECT COUNT(*) FROM essays").fetchone()[0]
    if essay_count == 0:
        essays_dir = DATA_DIR / "essays"
        if essays_dir.exists():
            for file_path in sorted(essays_dir.glob("*.txt")):
                text = file_path.read_text(encoding="utf-8").strip()
                label = _format_student_label(file_path.name)
                conn.execute(
                    "INSERT INTO essays (rubric_id, student_label, text) VALUES (?, ?, ?)",
                    (rubric_id, label, text),
                )
            conn.commit()

    human_count = conn.execute("SELECT COUNT(*) FROM human_scores").fetchone()[0]
    if human_count == 0:
        human_csv = DATA_DIR / "human_scores.csv"
        if human_csv.exists():
            existing_ids = {
                int(r["id"]) for r in conn.execute("SELECT id FROM essays").fetchall()
            }
            with human_csv.open("r", encoding="utf-8", newline="") as f:
                reader = csv.DictReader(f)
                rows_to_insert: list[tuple[int, str, int]] = []
                for row in reader:
                    essay_id = int(row["essay_id"])
                    if essay_id in existing_ids:
                        rows_to_insert.append(
                            (essay_id, row["criterion_id"].strip(), int(row["score"]))
                        )
                if rows_to_insert:
                    conn.executemany(
                        "INSERT OR REPLACE INTO human_scores (essay_id, criterion_id, score) VALUES (?, ?, ?)",
                        rows_to_insert,
                    )
                    conn.commit()


def init_db(db_path: Optional[Path | str] = None, seed: bool = True) -> None:
    """Initialize schema and optionally seed sample data."""
    conn = get_connection(db_path)
    try:
        create_tables(conn)
        if seed:
            seed_if_empty(conn)
    finally:
        conn.close()


def get_active_rubric(conn: sqlite3.Connection) -> Optional[dict[str, Any]]:
    """Return the active rubric dict with its database id."""
    row = conn.execute("SELECT id, name, json FROM rubrics ORDER BY id DESC LIMIT 1").fetchone()
    if row is None:
        return None
    data = json.loads(row["json"])
    data["id"] = int(row["id"])
    return data


def save_rubric(conn: sqlite3.Connection, rubric_data: dict[str, Any]) -> dict[str, Any]:
    """Insert or replace the active rubric and reassign existing essays to it."""
    existing = conn.execute("SELECT id FROM rubrics ORDER BY id DESC LIMIT 1").fetchone()
    payload = json.dumps(rubric_data)
    if existing is None:
        cursor = conn.execute(
            "INSERT INTO rubrics (name, json) VALUES (?, ?)",
            (rubric_data["name"], payload),
        )
        rubric_id = int(cursor.lastrowid)
    else:
        rubric_id = int(existing["id"])
        conn.execute(
            "UPDATE rubrics SET name = ?, json = ? WHERE id = ?",
            (rubric_data["name"], payload, rubric_id),
        )
        # Clear prior feedback when the rubric definition is replaced so criteria stay consistent.
        conn.execute("DELETE FROM feedback")
    conn.execute("UPDATE essays SET rubric_id = ?", (rubric_id,))
    conn.commit()
    return {"id": rubric_id, **rubric_data}


def insert_essay(
    conn: sqlite3.Connection, rubric_id: int, student_label: str, text: str
) -> dict[str, Any]:
    """Insert an essay and return its stored record."""
    cursor = conn.execute(
        "INSERT INTO essays (rubric_id, student_label, text) VALUES (?, ?, ?)",
        (rubric_id, student_label, text),
    )
    conn.commit()
    return {
        "id": int(cursor.lastrowid),
        "rubric_id": rubric_id,
        "student_label": student_label,
        "text": text,
    }


def list_essays(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return all essays ordered by id."""
    rows = conn.execute(
        "SELECT id, rubric_id, student_label, text FROM essays ORDER BY id ASC"
    ).fetchall()
    return [dict(r) for r in rows]


def get_essay(conn: sqlite3.Connection, essay_id: int) -> Optional[dict[str, Any]]:
    """Return one essay by id, or None if not found."""
    row = conn.execute(
        "SELECT id, rubric_id, student_label, text FROM essays WHERE id = ?",
        (essay_id,),
    ).fetchone()
    return dict(row) if row else None


def delete_essay(conn: sqlite3.Connection, essay_id: int) -> bool:
    """Delete an essay and its associated feedback and human scores. Return True if deleted."""
    existing = conn.execute("SELECT id FROM essays WHERE id = ?", (essay_id,)).fetchone()
    if existing is None:
        return False
    conn.execute("DELETE FROM feedback WHERE essay_id = ?", (essay_id,))
    conn.execute("DELETE FROM human_scores WHERE essay_id = ?", (essay_id,))
    conn.execute("DELETE FROM essays WHERE id = ?", (essay_id,))
    conn.commit()
    return True


def save_essay_feedback(
    conn: sqlite3.Connection,
    essay_id: int,
    items: list[dict[str, Any]],
) -> None:
    """Replace feedback rows for an essay with newly generated pending rows."""
    conn.execute("DELETE FROM feedback WHERE essay_id = ?", (essay_id,))
    for item in items:
        conn.execute(
            """
            INSERT INTO feedback (
                essay_id, criterion_id, ai_score, quote, ai_comment,
                teacher_score, teacher_comment, status, verified
            ) VALUES (?, ?, ?, ?, ?, NULL, NULL, 'pending', ?)
            """,
            (
                essay_id,
                item["criterion_id"],
                int(item["ai_score"]),
                item["quote"],
                item["ai_comment"],
                1 if item["verified"] else 0,
            ),
        )
    conn.commit()


def get_review_essays(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return all essays with nested feedback enriched with rubric criterion metadata."""
    rubric = get_active_rubric(conn)
    criteria_map: dict[str, dict[str, Any]] = {}
    if rubric:
        for crit in rubric.get("criteria", []):
            criteria_map[crit["id"]] = crit

    essays = list_essays(conn)
    feedback_rows = conn.execute(
        """
        SELECT id, essay_id, criterion_id, ai_score, quote, ai_comment,
               teacher_score, teacher_comment, status, verified
        FROM feedback
        ORDER BY id ASC
        """
    ).fetchall()

    by_essay: dict[int, list[dict[str, Any]]] = {}
    for row in feedback_rows:
        crit = criteria_map.get(row["criterion_id"], {})
        item = {
            "id": int(row["id"]),
            "essay_id": int(row["essay_id"]),
            "criterion_id": row["criterion_id"],
            "criterion_name": crit.get("name", row["criterion_id"]),
            "max_score": int(crit.get("max_score", 4)),
            "ai_score": int(row["ai_score"]),
            "quote": row["quote"],
            "ai_comment": row["ai_comment"],
            "teacher_score": row["teacher_score"],
            "teacher_comment": row["teacher_comment"],
            "status": row["status"],
            "verified": bool(row["verified"]),
        }
        by_essay.setdefault(int(row["essay_id"]), []).append(item)

    result = []
    for essay in essays:
        result.append(
            {
                **essay,
                "feedback": by_essay.get(int(essay["id"]), []),
            }
        )
    return result


def patch_feedback_item(
    conn: sqlite3.Connection,
    feedback_id: int,
    action: str,
    teacher_score: Optional[int] = None,
    teacher_comment: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """Apply approve, reject, or edit action to a feedback row."""
    row = conn.execute("SELECT * FROM feedback WHERE id = ?", (feedback_id,)).fetchone()
    if row is None:
        return None

    if action == "approve":
        conn.execute(
            "UPDATE feedback SET status = 'approved' WHERE id = ?",
            (feedback_id,),
        )
    elif action == "reject":
        conn.execute(
            "UPDATE feedback SET status = 'rejected' WHERE id = ?",
            (feedback_id,),
        )
    elif action == "edit":
        new_score = teacher_score if teacher_score is not None else row["teacher_score"]
        if new_score is None:
            new_score = row["ai_score"]
        new_comment = (
            teacher_comment.strip()
            if teacher_comment is not None
            else row["teacher_comment"]
        )
        if new_comment is None or new_comment == "":
            new_comment = row["ai_comment"]
        conn.execute(
            """
            UPDATE feedback
            SET teacher_score = ?, teacher_comment = ?, status = 'approved'
            WHERE id = ?
            """,
            (int(new_score), new_comment, feedback_id),
        )
    else:
        raise ValueError(f"Unsupported action: {action}")

    conn.commit()
    updated = conn.execute("SELECT * FROM feedback WHERE id = ?", (feedback_id,)).fetchone()
    rubric = get_active_rubric(conn)
    crit = {}
    if rubric:
        for c in rubric.get("criteria", []):
            if c["id"] == updated["criterion_id"]:
                crit = c
                break
    return {
        "id": int(updated["id"]),
        "essay_id": int(updated["essay_id"]),
        "criterion_id": updated["criterion_id"],
        "criterion_name": crit.get("name", updated["criterion_id"]),
        "max_score": int(crit.get("max_score", 4)),
        "ai_score": int(updated["ai_score"]),
        "quote": updated["quote"],
        "ai_comment": updated["ai_comment"],
        "teacher_score": updated["teacher_score"],
        "teacher_comment": updated["teacher_comment"],
        "status": updated["status"],
        "verified": bool(updated["verified"]),
    }


def get_student_view(conn: sqlite3.Connection, essay_id: int) -> Optional[dict[str, Any]]:
    """Return an essay and ONLY feedback items whose status is 'approved'."""
    essay = get_essay(conn, essay_id)
    if essay is None:
        return None

    rubric = get_active_rubric(conn)
    rubric_name = rubric["name"] if rubric else "Rubric"
    criteria_map = {
        c["id"]: c for c in (rubric.get("criteria", []) if rubric else [])
    }

    rows = conn.execute(
        """
        SELECT criterion_id, ai_score, quote, ai_comment,
               teacher_score, teacher_comment, verified
        FROM feedback
        WHERE essay_id = ? AND status = 'approved'
        ORDER BY id ASC
        """,
        (essay_id,),
    ).fetchall()

    approved_items = []
    for row in rows:
        crit = criteria_map.get(row["criterion_id"], {})
        final_score = (
            int(row["teacher_score"])
            if row["teacher_score"] is not None
            else int(row["ai_score"])
        )
        final_comment = (
            row["teacher_comment"]
            if row["teacher_comment"] is not None and row["teacher_comment"].strip()
            else row["ai_comment"]
        )
        approved_items.append(
            {
                "criterion_id": row["criterion_id"],
                "criterion_name": crit.get("name", row["criterion_id"]),
                "max_score": int(crit.get("max_score", 4)),
                "score": final_score,
                "quote": row["quote"],
                "comment": final_comment,
                "verified": bool(row["verified"]),
            }
        )

    return {
        "essay_id": int(essay["id"]),
        "student_label": essay["student_label"],
        "rubric_name": rubric_name,
        "text": essay["text"],
        "feedback": approved_items,
    }


def replace_human_scores(
    conn: sqlite3.Connection, rows: list[tuple[int, str, int]]
) -> int:
    """Replace all stored human_scores rows with uploaded CSV data."""
    conn.execute("DELETE FROM human_scores")
    conn.executemany(
        "INSERT INTO human_scores (essay_id, criterion_id, score) VALUES (?, ?, ?)",
        rows,
    )
    conn.commit()
    return len(rows)
