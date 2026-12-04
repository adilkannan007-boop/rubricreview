"""Integration tests for FastAPI endpoints, student approval gating, and evaluation."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    db_file = tmp_path / "test_rubricreview.db"
    monkeypatch.setenv("RUBRICREVIEW_DB_PATH", str(db_file))
    monkeypatch.setenv("MOCK_LLM", "1")
    with TestClient(app) as c:
        yield c


def test_seeded_data_available_on_startup(client: TestClient) -> None:
    rubric_resp = client.get("/rubric")
    assert rubric_resp.status_code == 200
    assert rubric_resp.json()["name"] == "Argumentative Essay"
    assert len(rubric_resp.json()["criteria"]) == 4

    review_resp = client.get("/review")
    assert review_resp.status_code == 200
    assert len(review_resp.json()) == 10


def test_student_view_never_exposes_pending_or_rejected_feedback(client: TestClient) -> None:
    # Grade essay 1 -> all 4 criteria start as "pending"
    grade_resp = client.post("/grade/1")
    assert grade_resp.status_code == 200
    items = grade_resp.json()["feedback"]
    assert len(items) == 4
    assert all(item["status"] == "pending" for item in items)

    # Before approval, student view MUST return empty feedback list
    student_before = client.get("/student/1")
    assert student_before.status_code == 200
    assert student_before.json()["feedback"] == []

    # Approve item 0, reject item 1, edit item 2 (becomes approved), leave item 3 pending
    r0 = client.patch(f"/feedback/{items[0]['id']}", json={"action": "approve"})
    assert r0.status_code == 200
    assert r0.json()["status"] == "approved"

    r1 = client.patch(f"/feedback/{items[1]['id']}", json={"action": "reject"})
    assert r1.status_code == 200
    assert r1.json()["status"] == "rejected"

    r2 = client.patch(
        f"/feedback/{items[2]['id']}",
        json={
            "action": "edit",
            "teacher_score": 3,
            "teacher_comment": "Teacher refined comment.",
        },
    )
    assert r2.status_code == 200
    assert r2.json()["status"] == "approved"
    assert r2.json()["teacher_score"] == 3

    student_after = client.get("/student/1")
    assert student_after.status_code == 200
    visible = student_after.json()["feedback"]
    visible_ids = {f["criterion_id"] for f in visible}
    assert visible_ids == {items[0]["criterion_id"], items[2]["criterion_id"]}
    assert items[1]["criterion_id"] not in visible_ids
    assert items[3]["criterion_id"] not in visible_ids

    edited_item = next(f for f in visible if f["criterion_id"] == items[2]["criterion_id"])
    assert edited_item["score"] == 3
    assert edited_item["comment"] == "Teacher refined comment."


def test_upload_essay_and_evaluate_metrics(client: TestClient) -> None:
    # Grade two essays and check /evaluate
    assert client.post("/grade/1").status_code == 200
    assert client.post("/grade/2").status_code == 200

    eval_resp = client.get("/evaluate")
    assert eval_resp.status_code == 200
    metrics = eval_resp.json()
    assert metrics["total_pairs"] == 8
    assert 0.0 <= metrics["exact_agreement"] <= 1.0
    assert 0.0 <= metrics["within_one"] <= 1.0
    assert len(metrics["per_criterion"]) == 4

    # Upload a new .txt essay
    upload_resp = client.post(
        "/essays",
        files=[("files", ("essay_11_test_student.txt", b"Schools should consider balanced rules because focus matters.", "text/plain"))],
    )
    assert upload_resp.status_code == 200
    assert upload_resp.json()["uploaded"] == 1


def test_error_handling_for_bad_inputs(client: TestClient) -> None:
    assert client.get("/student/9999").status_code == 404
    assert client.post("/grade/9999").status_code == 404

    bad_file = client.post(
        "/essays",
        files=[("files", ("notes.exe", b"binary", "application/octet-stream"))],
    )
    assert bad_file.status_code == 400

    bad_csv = client.post(
        "/human-scores",
        files=[("file", ("bad.csv", b"wrong,headers\n1,2\n", "text/csv"))],
    )
    assert bad_csv.status_code == 400
    assert client.delete("/essays/9999").status_code == 404


def test_delete_essay_removes_feedback_and_scores(client: TestClient) -> None:
    # Grade essay 1 so it has feedback rows, plus it has seeded human_scores
    assert client.post("/grade/1").status_code == 200
    before = client.get("/review").json()
    assert len(before) == 10

    del_resp = client.delete("/essays/1")
    assert del_resp.status_code == 200
    assert del_resp.json() == {"deleted": True, "essay_id": 1}

    after = client.get("/review").json()
    assert len(after) == 9
    assert all(e["id"] != 1 for e in after)
    assert client.get("/student/1").status_code == 404
    assert client.delete("/essays/1").status_code == 404
