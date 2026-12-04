# RubricReview

**Rubric-grounded, evidence-backed, teacher-approved essay feedback.**

RubricReview scores student essays criterion by criterion against a teacher's rubric, verifies in code that every supporting quote appears verbatim in the essay, requires explicit teacher approval or inline edits before students see any feedback, and measures AI-to-human grader agreement.

## Core Principles

1. **Rubric-grounded**: Scores are generated one criterion at a time against the teacher's rubric JSON.
2. **Evidence-backed**: Every score includes a supporting quote checked verbatim against the essay (`app/verifier.py`). If 3-run verification fails after 2 retries, the item is flagged for teacher review (`verified = false`).
3. **Teacher-approved**: New feedback starts as `pending`. `GET /student/{essay_id}` strictly returns `approved` items only.
4. **Measurable**: Compares AI scores against `human_scores.csv` using exact agreement, within-one agreement, Quadratic Weighted Kappa (QWK), teacher edit rate, and per-criterion breakdowns.

## Project Structure

```text
rubricreview/
  app/
    __init__.py
    main.py        # FastAPI app, lifespan seeding, and REST routes
    db.py          # SQLite schema, seeding, and query helpers
    models.py      # Pydantic request/response schemas
    llm.py         # Single call_llm(prompt) -> dict with real & MOCK modes
    scoring.py     # Criterion prompts, 3-run median scoring, quote retry loop
    verifier.py    # Verbatim quote verification (whitespace & curly-quote normalized)
    ingest.py      # .txt, .pdf (pdfplumber), and .docx (python-docx) ingestion
    evaluate.py    # Agreement metrics via pandas & scikit-learn
  static/
    index.html     # Teacher Review, Student View, and Metrics & Evaluation UI
  data/
    rubric.json    # Sample 4-criterion Argumentative Essay rubric
    essays/        # 10 fictional sample essays on school smartphone policies
    human_scores.csv
  tests/
    test_verifier.py
    test_scoring.py
    test_api.py
  requirements.txt
  .env.example
  README.md
```

## Setup & Run Commands

### 1. Create a virtual environment and install dependencies

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 2. Configure environment variables (optional)

By default, if no API key is configured, RubricReview runs in **offline MOCK mode** (`MOCK_LLM=1`) so you can demo immediately without an API key.

To use a live LLM (Anthropic or OpenAI):

```powershell
copy .env.example .env
```

Edit `.env`:

```env
MOCK_LLM=0
LLM_PROVIDER=anthropic
ANTHROPIC_API_KEY=your-key-here
```

(Or set `LLM_PROVIDER=openai` and `OPENAI_API_KEY=your-key-here`.)

### 3. Start the app

```powershell
uvicorn app.main:app --reload
```

Open **http://localhost:8000** in your browser. On first startup, the SQLite database (`rubricreview.db`) is automatically created and seeded with the sample rubric, 10 essays, and `human_scores.csv`.

### 4. Run the test suite

```powershell
pytest -v
```

## 2-Minute Demo Script

1. **Open Teacher Review (`http://localhost:8000`)**
   - Point out the pre-loaded **Argumentative Essay** rubric and the **10 student essays** in the left sidebar.
   - Click **Essay 01 Amara Okafor** to show the ungraded essay text.
2. **Grade All Essays**
   - Click **Grade all essays** in the top toolbar.
   - Watch the live non-blocking progress bar (*"Grading essay 3 of 10..."*) update in real time.
3. **Inspect Evidence-Backed Feedback**
   - Once complete, show the highlighted verbatim quotes inside the essay text and the criterion cards on the right (all marked **pending** with **Quote verified** badges).
   - Click **Approve** on *Thesis clarity*, then click **Edit** on *Evidence and reasoning* to adjust the score or comment inline and click **Save & Approve**. Leave another item **pending** or click **Reject**.
4. **Verify Teacher Gate in Student View**
   - Switch to the **Student View** tab and select **Essay 01 Amara Okafor**.
   - Confirm that **only** the approved/edited criteria appear—pending and rejected items are completely hidden. Select an unreviewed essay (e.g. *Essay 02*) to show the clear *"No feedback has been approved for this essay yet"* message.
5. **Measure Agreement in Metrics & Evaluation**
   - Switch to the **Metrics & Evaluation** tab.
   - Walk through **Exact Agreement**, **Within-One Agreement**, **Quadratic Weighted Kappa (QWK)**, **Teacher Edit Rate**, and the per-criterion bar chart comparing AI scores against `human_scores.csv`.
